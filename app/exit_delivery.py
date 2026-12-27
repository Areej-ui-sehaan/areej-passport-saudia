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
from .util import new_id, now_iso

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
    out["destinations"] = _destinations(store, row["id"])
    return out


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
                         as_of_seq=None) -> dict:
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
    verifier_ref = str(verifier_ref or "").strip() or verifier.VERIFIER_VERSION
    if successor_org_id and not store.q1("SELECT id FROM organisations WHERE id=?",
                                         (successor_org_id,)):
        raise validation("successor_org_id does not resolve to an organisation.",
                         code="ORG_UNKNOWN", successor_org_id=successor_org_id)
    residual = _residual_obligations(store, actor, project_id)

    package = export_package.build_package(
        store, actor, project_id=project_id, as_of_seq=as_of_seq, profile="FULL")
    delivery_id = new_id("EXD")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO exit_deliveries(id,project_id,package_id,verifier_version,"
            "verifier_ref,successor_org_id,residual_obligations_json,status,"
            "created_by_person,created_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?, 'pending', ?,?,?)",
            (delivery_id, project_id, package["package_id"],
             verifier.VERIFIER_VERSION, verifier_ref, successor_org_id or None,
             json.dumps(residual, sort_keys=True), actor.person_id,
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
                                    "successor_org_id": successor_org_id})
    out = _public(store, _delivery_or_404(store, delivery_id))
    out["package_content_digest"] = package["content_digest"]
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
    with store.tx() as conn:
        for row in mine:
            if row["status"] == "accepted":
                continue
            conn.execute(
                "UPDATE exit_delivery_destinations SET status='accepted', "
                "accepted_by_person=?, accepted_at=?, acceptance_ref=? WHERE id=?",
                (actor.person_id, now, acceptance_ref, row["id"]))
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM exit_delivery_destinations WHERE delivery_id=? "
            "AND status!='accepted'", (delivery_id,)).fetchone()["n"]
        status = "accepted" if remaining == 0 else "delivered"
        conn.execute("UPDATE exit_deliveries SET status=? WHERE id=?",
                     (status, delivery_id))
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
                     "deactivation_ref=?, deactivated_at=? WHERE id=?",
                     (deactivation_ref, now, delivery_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=delivery["project_id"],
                           actor_person_id=actor.person_id,
                           action="BILLED_ACCOUNT_CLOSED",
                           entity_type="exit_delivery", entity_id=delivery_id,
                           payload={"deactivation_ref": deactivation_ref,
                                    "paying_org": paying_org,
                                    "records_retained": True})
    return _public(store, _delivery_or_404(store, delivery_id))


def verify_retained(store: Store, actor: Actor, delivery_id, *, trust_policy,
                    witnessed_checkpoint=None, current_seq=None) -> dict:
    """Verify the retained copy offline; no vendor account is required."""
    delivery = _delivery_or_404(store, delivery_id)
    auth.accessible_project_or_404(store, actor, delivery["project_id"])
    destinations = _destinations(store, delivery_id)
    if delivery["status"] == "account_closed" and actor.acting_org_id not in {
            d["destination_org_id"] for d in destinations}:
        raise ApiError(403, "NOT_A_CUSTODIAN",
                       "After account closure only an approved destination can "
                       "verify the retained package.",
                       next_actions=["USE_CUSTODIAN_ACCOUNT"])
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
    return result


def latest_verifications(store: Store, actor: Actor, package_id) -> list:
    export_package.get_package(store, actor, package_id)
    rows = store.q("SELECT id, outcome, files_verdict, signer_verdict, time_verdict, "
                   "history_verdict, freshness_verdict, scope_verdict, "
                   "verifier_version, verified_by_person, verified_by_org, created_at "
                   "FROM export_verifications WHERE package_id=? ORDER BY created_at, id",
                   (package_id,))
    return [dict(r) for r in rows]
