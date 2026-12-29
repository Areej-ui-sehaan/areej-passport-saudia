"""PR-28 exit: copies, acceptance, deactivation and post-exit verification
(PRD 10 / 23, A09).

Closing the billed account must not close the record.  An exit delivery

* packages the committed evidence (a retained copy the archive can still be
  verified from),
* delivers the copy **and a verifier reference** to both approved
  destinations,
* records acceptance per destination, the residual retention obligations and
  the successor organisation, and
* records account deactivation without deleting case history.

Verification after exit uses the retained copy and a trust policy supplied
through an independent channel — never the departing vendor's account, and
never a root that only the archive provides (ADR 33).
"""
from __future__ import annotations

import json

from . import auth, export_package, retention, verify as verifier
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_dt, now_iso, parse_instant

DESTINATION_ROLES = {"UTILITY_CUSTODIAN", "CONTRACTOR_RECORDS", "SUCCESSOR"}
BLOCKING_STATES = retention.BLOCKING_STATES


def _delivery_or_404(store: Store, delivery_id) -> dict:
    row = store.q1("SELECT * FROM exit_deliveries WHERE id=?", (delivery_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _destinations(store: Store, delivery_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM exit_delivery_destinations WHERE delivery_id=? "
        "ORDER BY destination_role, destination_org_id", (delivery_id,))]


def _public(store: Store, row: dict) -> dict:
    out = dict(row)
    out["residual_obligations"] = json.loads(out.pop("residual_obligations_json") or "[]")
    out["holds_at_closure"] = json.loads(out.pop("holds_at_closure_json") or "[]")
    out["destinations"] = _destinations(store, row["id"])
    out["verifier_support"] = _support_state(out.get("verifier_support_until"))
    if out.get("plan_id"):
        plan = store.q1("SELECT * FROM exit_plans WHERE id=?", (out["plan_id"],))
        out["exit_plan"] = dict(plan) if plan else None
    return out


def _support_state(support_until):
    """Whether the delivered verifier is still inside its support window."""
    if not support_until:
        return "UNRECORDED"
    try:
        return "VALID" if parse_instant(support_until, "verifier_support_until") \
            >= now_dt() else "LAPSED"
    except ApiError:
        return "UNRECORDED"


def _instant(value, field):
    """Accept an ISO date or an instant with a UTC offset."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip()
    if len(text) == 10:
        return f"{text}T00:00:00Z"
    return parse_instant(text, field).isoformat().replace("+00:00", "Z")


def active_exit_plan(store: Store, project_id):
    row = store.q1("SELECT * FROM exit_plans WHERE project_id=? AND "
                   "status='active' ORDER BY created_at DESC, id DESC LIMIT 1",
                   (project_id,))
    return dict(row) if row else None


def define_exit_plan(store: Store, actor: Actor, *, project_id,
                     successor_org_id=None, transfer_responsibility="",
                     cost_responsibility="", funding_ref="",
                     retrieval_ref="") -> dict:
    """PRD 23: "Define transfer, cost and successor responsibility before
    accepting the first live case."  The pilot contract must also "fund
    verification and retrieval after project closure"."""
    auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "exit_deliver", project_id=project_id)
    transfer = str(transfer_responsibility or "").strip()
    cost = str(cost_responsibility or "").strip()
    funding = str(funding_ref or "").strip()
    retrieval = str(retrieval_ref or "").strip() or funding
    if not transfer:
        raise missing_basis("transfer_responsibility (who hands over what)")
    if not cost:
        raise missing_basis("cost_responsibility (who bears the exit cost)")
    if not funding:
        raise missing_basis(
            "funding_ref (the commitment that funds post-closure verification "
            "and retrieval)")
    successor = str(successor_org_id or "").strip() or None
    if successor:
        if not store.q1("SELECT id FROM organisations WHERE id=?", (successor,)):
            raise validation("successor_org_id does not resolve to an organisation.",
                             code="ORG_UNKNOWN", successor_org_id=successor)
        if _destination_allowed(store, project_id) and \
                successor not in _destination_allowed(store, project_id):
            raise validation(
                "The successor must be an approved party of the project.",
                code="SUCCESSOR_NOT_APPROVED", successor_org_id=successor)
    previous = active_exit_plan(store, project_id)
    plan_id = new_id("EXP")
    now = now_iso()
    with store.tx() as conn:
        if previous:
            conn.execute("UPDATE exit_plans SET status='superseded' WHERE id=?",
                         (previous["id"],))
        conn.execute(
            "INSERT INTO exit_plans(id,project_id,successor_org_id,"
            "transfer_responsibility,cost_responsibility,funding_ref,"
            "retrieval_ref,status,supersedes_id,approved_by_person,"
            "approved_by_org,created_at) VALUES(?,?,?,?,?,?,?, 'active',?,?,?,?)",
            (plan_id, project_id, successor, transfer, cost, funding, retrieval,
             previous["id"] if previous else None, actor.person_id,
             actor.acting_org_id, now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="EXIT_PLAN_DEFINED", entity_type="exit_plan",
                           entity_id=plan_id,
                           payload={"successor_org_id": successor,
                                    "transfer_responsibility": transfer,
                                    "cost_responsibility": cost,
                                    "funding_ref": funding,
                                    "supersedes_id": previous["id"]
                                    if previous else None})
    return dict(store.q1("SELECT * FROM exit_plans WHERE id=?", (plan_id,)))


def get_exit_plan(store: Store, actor: Actor, project_id) -> dict:
    auth.accessible_project_or_404(store, actor, project_id)
    plan = active_exit_plan(store, project_id)
    if not plan:
        raise ApiError(422, "EXIT_PLAN_REQUIRED",
                       "No exit plan is recorded for this project; transfer, cost "
                       "and successor responsibility must be defined before the "
                       "first live case.",
                       next_actions=["DEFINE_EXIT_PLAN"])
    plan["supersedes"] = plan["supersedes_id"]
    return plan


def retention_horizon(store: Store, actor: Actor, project_id) -> dict:
    """The longest binding retention obligation the copy must outlive.

    PRD 16/23: the verifier stays available "through the longest binding
    retention period", so the delivery has to know when that period ends.
    """
    latest = None
    dated = 0
    for batch in store.q("SELECT id FROM batches WHERE project_id=? ORDER BY id",
                         (project_id,)):
        try:
            state = retention.obligations(store, actor, batch_id=batch["id"])
        except ApiError:
            continue
        for row in state["obligations"]:
            if not row["due_at"]:
                continue
            dated += 1
            if latest is None or row["due_at"] > latest:
                latest = row["due_at"]
    return {"at": latest, "dated_obligations": dated,
            "basis": "LONGEST_DATED_OBLIGATION" if latest else "NO_DATED_OBLIGATION",
            "note": ("A verifier that stops being supported before this instant "
                     "cannot carry the copy through the binding period.")}


def _destination_allowed(store: Store, project_id) -> set:
    from . import projects
    return {p["organisation_id"] for p in projects.party_map(store, project_id)
            if p.get("organisation_id")}


def _residual_obligations(store: Store, actor: Actor, project_id) -> list:
    out = []
    for batch in store.q("SELECT id FROM batches WHERE project_id=? ORDER BY id",
                         (project_id,)):
        try:
            state = retention.obligations(store, actor, batch_id=batch["id"])
        except ApiError:
            continue
        for row in state["obligations"]:
            if row["status"] in BLOCKING_STATES:
                out.append({"batch_id": batch["id"],
                            "record_class": row["record_class"],
                            "party_org_id": row["party_org_id"],
                            "status": row["status"],
                            "due_at": row["due_at"],
                            "basis_ref": row["basis_ref"]})
    return out


def create_exit_delivery(store: Store, actor: Actor, *, project_id, destinations,
                         verifier_ref="", successor_org_id=None,
                         as_of_seq=None, verifier_support_until=None,
                         verifier_release_id=None) -> dict:
    project = auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "exit_deliver", project_id=project_id)
    allowed = _destination_allowed(store, project_id)
    if not isinstance(destinations, list) or len(destinations) < 2:
        raise validation("Both approved destinations are required for an exit "
                         "delivery.", code="DESTINATIONS_REQUIRED")
    cleaned, seen = [], set()
    for item in destinations:
        if not isinstance(item, dict):
            raise validation("Each destination must name an organisation and role.")
        org_id = str(item.get("organisation_id") or "").strip()
        role = str(item.get("role") or "").upper()
        if role not in DESTINATION_ROLES:
            raise validation("destination role is not recognised.",
                             allowed=sorted(DESTINATION_ROLES))
        if not org_id or not store.q1("SELECT id FROM organisations WHERE id=?",
                                      (org_id,)):
            raise validation("destination organisation does not resolve.",
                             code="ORG_UNKNOWN", organisation_id=org_id)
        if allowed and org_id not in allowed:
            raise validation("A destination must be an approved project party.",
                             code="DESTINATION_NOT_APPROVED", organisation_id=org_id)
        if (org_id, role) in seen:
            raise validation("Duplicate destination.", organisation_id=org_id, role=role)
        seen.add((org_id, role))
        cleaned.append({"organisation_id": org_id, "role": role})
    orgs = {d["organisation_id"] for d in cleaned}
    roles = {d["role"] for d in cleaned}
    if len(orgs) < 2:
        raise validation("Copies go to two distinct approved organisations.",
                         code="DESTINATIONS_NOT_DISTINCT")
    if "UTILITY_CUSTODIAN" not in roles:
        raise validation("One destination must be the utility custodian.",
                         code="UTILITY_CUSTODIAN_REQUIRED")
    if not (roles & {"CONTRACTOR_RECORDS", "SUCCESSOR"}):
        raise validation("One destination must hold the contractor or successor copy.",
                         code="CONTRACTOR_DESTINATION_REQUIRED")
    verifier_ref = str(verifier_ref or "").strip()
    # PRD 23: the responsibilities exist *before* the first live case, not at
    # the point of departure.
    plan = active_exit_plan(store, project_id)
    if not plan:
        raise ApiError(422, "EXIT_PLAN_REQUIRED",
                       "An exit delivery needs a recorded exit plan (successor, "
                       "transfer and cost responsibility, post-closure funding).",
                       next_actions=["DEFINE_EXIT_PLAN"])
    successor_org_id = str(successor_org_id or "").strip() or plan["successor_org_id"]
    if successor_org_id and not store.q1("SELECT id FROM organisations WHERE id=?",
                                         (successor_org_id,)):
        raise validation("successor_org_id does not resolve to an organisation.",
                         code="ORG_UNKNOWN", successor_org_id=successor_org_id)
    if plan["successor_org_id"] and successor_org_id != plan["successor_org_id"]:
        raise validation(
            "The delivery names a different successor than the exit plan.",
            code="SUCCESSOR_MISMATCH",
            planned_successor_org_id=plan["successor_org_id"],
            successor_org_id=successor_org_id)
    support_until = _instant(verifier_support_until, "verifier_support_until")
    if not support_until:
        raise missing_basis(
            "verifier_support_until (how long the delivered verifier stays "
            "supported)")
    horizon = retention_horizon(store, actor, project_id)
    if horizon["at"] and parse_instant(support_until, "verifier_support_until") < \
            parse_instant(horizon["at"], "retention_horizon_at"):
        # PRD 16: "Keep the verifier ... available through the longest binding
        # retention period."
        raise ApiError(
            422, "VERIFIER_OUTLIVED_BY_RETENTION",
            "The delivered verifier stops being supported before the longest "
            "binding retention period ends.",
            next_actions=["PIN_VERIFIER_RELEASE_FOR_RETENTION_WINDOW"],
            verifier_support_until=support_until,
            retention_horizon_at=horizon["at"])
    release_id = str(verifier_release_id or "").strip() or None
    if release_id:
        release = store.q1("SELECT * FROM verifier_releases WHERE id=?", (release_id,))
        if not release:
            raise validation("verifier_release_id does not resolve.",
                             code="VERIFIER_RELEASE_UNKNOWN",
                             verifier_release_id=release_id)
        if release["status"] != "supported":
            raise validation(
                "A retired verifier release cannot be delivered as the exit "
                "verifier.", code="VERIFIER_RELEASE_RETIRED",
                verifier_release_id=release_id, retired_at=release["retired_at"])
        if not verifier_ref:
            verifier_ref = release["release_ref"]
    if not verifier_ref:
        verifier_ref = verifier.VERIFIER_VERSION
    custodian_org = next(d["organisation_id"] for d in cleaned
                         if d["role"] == "UTILITY_CUSTODIAN")
    residual = _residual_obligations(store, actor, project_id)

    package = export_package.build_package(
        store, actor, project_id=project_id, as_of_seq=as_of_seq, profile="FULL")
    delivery_id = new_id("EXD")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO exit_deliveries(id,project_id,package_id,verifier_version,"
            "verifier_ref,successor_org_id,residual_obligations_json,status,"
            "plan_id,retention_horizon_at,verifier_support_until,custodian_org_id,"
            "verifier_release_id,created_by_person,created_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?, 'pending',?,?,?,?,?,?,?,?)",
            (delivery_id, project_id, package["package_id"],
             verifier.VERIFIER_VERSION, verifier_ref, successor_org_id or None,
             json.dumps(residual, sort_keys=True), plan["id"], horizon["at"],
             support_until, custodian_org, release_id, actor.person_id,
             actor.acting_org_id, now))
        for dest in cleaned:
            conn.execute(
                "INSERT INTO exit_delivery_destinations(id,delivery_id,"
                "destination_org_id,destination_role,package_id,package_content_digest,"
                "status,delivered_at,created_at) VALUES(?,?,?,?,?,?, 'delivered', ?,?)",
                (new_id("EXDD"), delivery_id, dest["organisation_id"], dest["role"],
                 package["package_id"], package["content_digest"], now, now))
        conn.execute("UPDATE exit_deliveries SET status='delivered' WHERE id=?",
                     (delivery_id,))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="EXIT_DELIVERY_CREATED", entity_type="exit_delivery",
                           entity_id=delivery_id,
                           payload={"package_id": package["package_id"],
                                    "content_digest": package["content_digest"],
                                    "destinations": [f"{d['destination_role']}:"
                                                     f"{d['destination_org_id']}"
                                                     for d in _destinations(store,
                                                                            delivery_id)],
                                    "residual_obligations": len(residual),
                                    "successor_org_id": successor_org_id,
                                    "plan_id": plan["id"],
                                    "retention_horizon_at": horizon["at"],
                                    "verifier_support_until": support_until,
                                    "custodian_org_id": custodian_org,
                                    "verifier_release_id": release_id})
    out = _public(store, _delivery_or_404(store, delivery_id))
    out["package_content_digest"] = package["content_digest"]
    out["exit_plan"] = plan
    out["retention_horizon"] = horizon
    out["verified_instructions"] = ("Use the packaged verifier reference with the "
                                    "trust policy supplied through an independent "
                                    "administrative channel.")
    return out


def get_exit_delivery(store: Store, actor: Actor, delivery_id) -> dict:
    delivery = _delivery_or_404(store, delivery_id)
    auth.accessible_project_or_404(store, actor, delivery["project_id"])
    return _public(store, delivery)


def list_exit_deliveries(store: Store, actor: Actor, project_id) -> list:
    auth.accessible_project_or_404(store, actor, project_id)
    rows = store.q("SELECT * FROM exit_deliveries WHERE project_id=? "
                   "ORDER BY created_at, id", (project_id,))
    return [_public(store, dict(r)) for r in rows]


def record_acceptance(store: Store, actor: Actor, delivery_id, *,
                      acceptance_ref="", destination_role=None) -> dict:
    delivery = _delivery_or_404(store, delivery_id)
    auth.accessible_project_or_404(store, actor, delivery["project_id"])
    acceptance_ref = str(acceptance_ref or "").strip()
    if not acceptance_ref:
        raise missing_basis("acceptance_ref (receipt for the delivered copy)")
    role = (destination_role or "").upper() or None
    rows = _destinations(store, delivery_id)
    mine = [r for r in rows if r["destination_org_id"] == actor.acting_org_id
            and (role is None or r["destination_role"] == role)]
    if not mine:
        # A custodian acceptance must come from the destination organisation,
        # never from the vendor or the departing party on its behalf.
        raise ApiError(403, "NOT_A_DESTINATION",
                       "Only the destination organisation can accept its copy.",
                       next_actions=["ACCEPT_FROM_DESTINATION_ACCOUNT"])
    now = now_iso()
    fresh = 0
    with store.tx() as conn:
        for row in mine:
            if row["status"] == "accepted":
                continue
            conn.execute(
                "UPDATE exit_delivery_destinations SET status='accepted', "
                "accepted_by_person=?, accepted_at=?, acceptance_ref=? WHERE id=?",
                (actor.person_id, now, acceptance_ref, row["id"]))
            fresh += 1
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM exit_delivery_destinations WHERE delivery_id=? "
            "AND status!='accepted'", (delivery_id,)).fetchone()["n"]
        if delivery["deactivated_at"]:
            # A receipt that arrives after closure is a retry, not a reopening.
            # The account closed on a recorded fact; a repeated provider call
            # cannot put it back to "accepted" (PRD §16, A09/A13 negatives).
            status = "account_closed"
        else:
            status = "accepted" if remaining == 0 else "delivered"
        conn.execute("UPDATE exit_deliveries SET status=? WHERE id=?",
                     (status, delivery_id))
        if fresh:
            store.append_event(conn, organisation_id=actor.acting_org_id,
                               project_id=delivery["project_id"],
                               actor_person_id=actor.person_id,
                               action="EXIT_DELIVERY_ACCEPTED",
                               entity_type="exit_delivery", entity_id=delivery_id,
                               payload={"acceptance_ref": acceptance_ref,
                                        "destination_org_id": actor.acting_org_id,
                                        "remaining": remaining})
    return _public(store, _delivery_or_404(store, delivery_id))


def deactivate_account(store: Store, actor: Actor, delivery_id, *,
                       deactivation_ref="") -> dict:
    delivery = _delivery_or_404(store, delivery_id)
    auth.accessible_project_or_404(store, actor, delivery["project_id"])
    auth.check_action(store, actor, "exit_deliver",
                      project_id=delivery["project_id"])
    deactivation_ref = str(deactivation_ref or "").strip()
    if not deactivation_ref:
        raise missing_basis("deactivation_ref (billing closure record)")
    pending = [d for d in _destinations(store, delivery_id) if d["status"] != "accepted"]
    if pending:
        raise validation(
            "Both destinations must accept their copy before the billed account is "
            "closed.", code="DELIVERY_NOT_ACCEPTED",
            pending_destinations=[f"{d['destination_role']}:{d['destination_org_id']}"
                                  for d in pending])
    # The custodian's accepted copy is the copy that outlives the account, so
    # closure checks it is there and is the same copy that was delivered.
    custodian = next((d for d in _destinations(store, delivery_id)
                      if d["destination_role"] == "UTILITY_CUSTODIAN"), None)
    if not custodian:
        raise validation("An exit delivery needs a designated utility custodian.",
                         code="CUSTODIAN_COPY_REQUIRED")
    retained = store.q1("SELECT content_digest FROM export_packages WHERE id=?",
                        (delivery["package_id"],))
    if custodian["package_content_digest"] != (retained["content_digest"]
                                               if retained else None):
        raise validation(
            "The custodian's copy is not the retained package; closure would "
            "leave proof that cannot be verified.",
            code="CUSTODIAN_COPY_MISMATCH",
            custodian_org_id=custodian["destination_org_id"])
    # PRD 23: "Do not erase proof covered by a valid preservation obligation
    # solely because a contact changes employer."  Closure snapshots the holds
    # in force so a later reader can see what was still binding.
    holds = [{"kind": "preservation", "id": row["id"],
              "record_class": row["record_class"],
              "scope_ref": row["scope_ref"], "owner_org_id": row["owner_org_id"]}
             for row in store.q(
                 "SELECT * FROM retention_preservation_holds WHERE project_id=? "
                 "AND status='active' ORDER BY created_at, id",
                 (delivery["project_id"],))]
    holds += [{"kind": "protective", "id": row["id"],
               "status": row["status"], "scope_type": row["scope_type"],
               "scope_id": row["scope_id"],
               "concern_text": row["concern_text"]}
              for row in store.q(
                  "SELECT * FROM holds WHERE project_id=? AND "
                  "status IN ('protective','confirmed') ORDER BY created_at, id",
                  (delivery["project_id"],))]
    project = store.q1("SELECT * FROM projects WHERE id=?",
                       (delivery["project_id"],))
    paying_org = project["created_by_org"]
    now = now_iso()
    with store.tx() as conn:
        # Account closure ends future actions, never history: sessions and
        # grants for the billed organisation are revoked; case rows and the
        # delivered package remain.
        conn.execute("UPDATE sessions SET revoked_at=? WHERE acting_organisation_id=? "
                     "AND revoked_at IS NULL", (now, paying_org))
        conn.execute("UPDATE grants SET revoked_at=? WHERE organisation_id=? AND "
                     "revoked_at IS NULL", (now, paying_org))
        conn.execute("UPDATE exit_deliveries SET status='account_closed', "
                     "deactivation_ref=?, deactivated_at=?, "
                     "holds_at_closure_json=?, custodian_org_id=COALESCE("
                     "custodian_org_id, ?) WHERE id=?",
                     (deactivation_ref, now,
                      json.dumps(holds, sort_keys=True),
                      custodian["destination_org_id"], delivery_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=delivery["project_id"],
                           actor_person_id=actor.person_id,
                           action="BILLED_ACCOUNT_CLOSED",
                           entity_type="exit_delivery", entity_id=delivery_id,
                           payload={"deactivation_ref": deactivation_ref,
                                    "paying_org": paying_org,
                                    "custodian_org_id": custodian["destination_org_id"],
                                    "records_retained": True,
                                    "proof_under_holds": len(holds),
                                    "retention_horizon_at":
                                        delivery["retention_horizon_at"],
                                    "verifier_support_until":
                                        delivery["verifier_support_until"]})
    return _public(store, _delivery_or_404(store, delivery_id))


def verify_retained(store: Store, actor: Actor, delivery_id, *, trust_policy,
                    witnessed_checkpoint=None, current_seq=None) -> dict:
    """Verify the retained copy offline; no vendor account is required."""
    delivery = _delivery_or_404(store, delivery_id)
    auth.accessible_project_or_404(store, actor, delivery["project_id"])
    destinations = _destinations(store, delivery_id)
    custodian_org = delivery["custodian_org_id"] or next(
        (d["destination_org_id"] for d in destinations
         if d["destination_role"] == "UTILITY_CUSTODIAN"), None)
    if delivery["status"] == "account_closed" and actor.acting_org_id != custodian_org:
        # PRD 10: "After the billed account closes, a designated utility
        # custodian independently verifies the retained package."
        raise ApiError(403, "NOT_A_CUSTODIAN",
                       "After account closure only the designated utility "
                       "custodian can verify the retained package.",
                       next_actions=["USE_CUSTODIAN_ACCOUNT"],
                       custodian_org_id=custodian_org)
    auth.check_action(store, actor, "export_verify",
                      project_id=delivery["project_id"])
    files = export_package.load_files(store, delivery["package_id"])
    result = verifier.verify_files(files, trust_policy=trust_policy,
                                   witnessed_checkpoint=witnessed_checkpoint,
                                   current_seq=current_seq)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO export_verifications(id,package_id,outcome,files_verdict,"
            "signer_verdict,time_verdict,history_verdict,freshness_verdict,"
            "scope_verdict,witnessed_seq,detail_json,verifier_version,"
            "verified_by_person,verified_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id("VRF"), delivery["package_id"], result["outcome"],
             result["verdicts"]["files"], result["verdicts"]["signer_identity"],
             result["verdicts"]["time_evidence"],
             result["verdicts"]["history_completeness"],
             result["verdicts"]["freshness"], result["verdicts"]["scope"],
             result.get("witnessed_seq"), json.dumps(result, sort_keys=True),
             result["verifier_version"], actor.person_id, actor.acting_org_id,
             now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=delivery["project_id"],
                           actor_person_id=actor.person_id,
                           action="RETAINED_PACKAGE_VERIFIED",
                           entity_type="exit_delivery", entity_id=delivery_id,
                           payload={"outcome": result["outcome"],
                                    "verifier_version": result["verifier_version"],
                                    "package_id": delivery["package_id"]})
    result["delivery_id"] = delivery_id
    result["package_id"] = delivery["package_id"]
    result["account_closed"] = delivery["status"] == "account_closed"
    result["destination_verified_from"] = actor.acting_org_id
    result["custodian_org_id"] = custodian_org
    result["retention_horizon_at"] = delivery["retention_horizon_at"]
    result["verifier_support_until"] = delivery["verifier_support_until"]
    result["verifier_support"] = _support_state(delivery["verifier_support_until"])
    plan = (store.q1("SELECT * FROM exit_plans WHERE id=?", (delivery["plan_id"],))
            if delivery["plan_id"] else None)
    result["exit_plan"] = dict(plan) if plan else None
    result["independence"] = {
        "vendor_account_closed": delivery["status"] == "account_closed",
        "trust_policy_source": "external_administrative_channel",
        "designated_custodian": actor.acting_org_id == custodian_org,
        "verified_from_org": actor.acting_org_id,
        "post_closure_funding_ref": (plan["funding_ref"] if plan else ""),
        "post_closure_retrieval_ref": (plan["retrieval_ref"] if plan else ""),
    }
    return result


def latest_verifications(store: Store, actor: Actor, package_id) -> list:
    export_package.get_package(store, actor, package_id)
    rows = store.q("SELECT id, outcome, files_verdict, signer_verdict, time_verdict, "
                   "history_verdict, freshness_verdict, scope_verdict, "
                   "verifier_version, verified_by_person, verified_by_org, created_at "
                   "FROM export_verifications WHERE package_id=? ORDER BY created_at, id",
                   (package_id,))
    return [dict(r) for r in rows]
