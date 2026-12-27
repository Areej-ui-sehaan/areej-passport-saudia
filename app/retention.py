"""PR-26 retention, preservation holds and authorised disposition
(PRD 10 / 23, acceptance A09).

Obligations resolve **by record class and party**: a schedule names the
record class, the party it protects, the trigger, the minimum period, any
extension and the disclosure status.  A disposition request (contract
cancellation, deletion, retirement) is evaluated against those derived
obligations *and* against live holds; while anything remains, the outcome is
``RETAINED`` and the records stay retrievable.  Commercial cancellation is
independent of disposition authority (PRD 23).

Preservation holds are owned by the organisation that placed them: a second
owner cannot lift them (ADR 31).  Authorised disposition writes an
append-only journal row; it never rewrites or silently deletes history in
this pilot, so an independent reviewer can still see what was disposed of
and on what basis.
"""
from __future__ import annotations

import json
from datetime import timedelta

from . import auth, cases, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_dt, now_iso, parse_instant

RECORD_CLASSES = {
    "CASE_RECORD", "SIGNER_IDENTITY", "EVIDENCE_ORIGINALS",
    "RECEIPTS_AND_DISPUTES", "ACCESS_LOGS", "RESEARCH_EXTRACT",
}
TRIGGER_KINDS = {"CASE_CLOSED", "CONTRACT_END", "RECORDED"}
DISCLOSURE_STATUSES = {"restricted", "shared", "releasable"}
REQUEST_KINDS = {"CONTRACT_CANCELLATION", "DELETION", "RETIREMENT"}
#: States that block disposition.  ``OVERDUE`` is deliberately absent: an
#: obligation that has run its period and is merely awaiting an authorised
#: disposition no longer forbids one (PRD 23, "after all obligations expire").
BLOCKING_STATES = {"PENDING_TRIGGER", "ACTIVE", "HELD"}


# ------------------------------------------------------------------ helpers
def _schedule_or_404(store: Store, schedule_id) -> dict:
    row = store.q1("SELECT * FROM retention_schedules WHERE id=?", (schedule_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _hold_or_404(store: Store, hold_id) -> dict:
    row = store.q1("SELECT * FROM retention_preservation_holds WHERE id=?", (hold_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _days(value, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        raise validation(f"{field} must be a whole number of days.",
                         missing_field=field)
    if isinstance(value, float):
        if value != int(value):
            raise validation(f"{field} must be a whole number of days.")
        number = int(value)
    elif isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        raise validation(f"{field} must be a whole number of days.")
    if number < minimum:
        raise validation(f"{field} must be at least {minimum}.", missing_field=field)
    if number > 365 * 100:
        raise validation(f"{field} is outside the supported range.")
    return number


def _batch_or_404(store: Store, actor: Actor, batch_id) -> dict:
    return cases.require_batch_access(store, actor, batch_id)


# ---------------------------------------------------------------- schedules
def define_schedule(store: Store, actor: Actor, *, project_id=None, record_class,
                    party_org_id="*", trigger_kind="CASE_CLOSED", minimum_days,
                    extension_days=0, disclosure_status="shared",
                    jurisdiction="IN-MH", basis_ref="") -> dict:
    """Define a schedule rule.  Owner: records officer (``retention_admin``)."""
    record_class = (record_class or "").upper()
    if record_class not in RECORD_CLASSES:
        raise validation("record_class is not recognised.",
                         allowed=sorted(RECORD_CLASSES))
    if project_id:
        auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "retention_admin", project_id=project_id)
    trigger_kind = (trigger_kind or "CASE_CLOSED").upper()
    if trigger_kind not in TRIGGER_KINDS:
        raise validation("trigger_kind is not recognised.", allowed=sorted(TRIGGER_KINDS))
    disclosure_status = (disclosure_status or "shared").lower()
    if disclosure_status not in DISCLOSURE_STATUSES:
        raise validation("disclosure_status is not recognised.",
                         allowed=sorted(DISCLOSURE_STATUSES))
    minimum = _days(minimum_days, "minimum_days", minimum=0)
    extension = _days(extension_days, "extension_days", minimum=0)
    party_org_id = str(party_org_id or "*").strip() or "*"
    if party_org_id != "*" and not store.q1("SELECT id FROM organisations WHERE id=?",
                                            (party_org_id,)):
        raise validation("party_org_id does not resolve to an organisation.",
                         code="ORG_UNKNOWN", party_org_id=party_org_id)
    basis_ref = str(basis_ref or "").strip()
    if not basis_ref:
        # A retention rule without a documented basis is not enforceable.
        raise missing_basis("basis_ref (applicable duty or contract clause)")
    existing = store.q1(
        "SELECT * FROM retention_schedules WHERE project_id IS ? AND record_class=? "
        "AND party_org_id=?", (project_id, record_class, party_org_id))
    if existing:
        same = (existing["trigger_kind"] == trigger_kind
                and existing["minimum_days"] == minimum
                and existing["extension_days"] == extension
                and existing["disclosure_status"] == disclosure_status
                and existing["jurisdiction"] == jurisdiction
                and existing["basis_ref"] == basis_ref)
        if same:
            out = dict(existing)
            out["duplicate"] = True
            return out
        raise validation(
            "A different schedule already governs this record class and party; "
            "supersede it explicitly rather than silently replacing it.",
            code="SCHEDULE_CONFLICT", schedule_id=existing["id"])
    schedule_id = new_id("RTS")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO retention_schedules(id,project_id,record_class,party_org_id,"
            "jurisdiction,trigger_kind,minimum_days,extension_days,disclosure_status,"
            "basis_ref,approved_by_person,approved_by_org,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'active', ?)",
            (schedule_id, project_id, record_class, party_org_id, jurisdiction,
             trigger_kind, minimum, extension, disclosure_status, basis_ref,
             actor.person_id, actor.acting_org_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="RETENTION_SCHEDULE_DEFINED",
                           entity_type="retention_schedule", entity_id=schedule_id,
                           payload={"record_class": record_class,
                                    "party_org_id": party_org_id,
                                    "trigger_kind": trigger_kind,
                                    "minimum_days": minimum,
                                    "extension_days": extension,
                                    "basis_ref": basis_ref})
    out = _schedule_or_404(store, schedule_id)
    out["duplicate"] = False
    return out


def list_schedules(store: Store, actor: Actor, project_id=None) -> list:
    if project_id:
        auth.accessible_project_or_404(store, actor, project_id)
        rows = store.q("SELECT * FROM retention_schedules WHERE project_id=? "
                       "ORDER BY record_class, party_org_id", (project_id,))
    else:
        rows = store.q("SELECT * FROM retention_schedules WHERE project_id IS NULL "
                       "ORDER BY record_class, party_org_id")
    return [dict(r) for r in rows]


# ------------------------------------------------------- preservation holds
def place_preservation_hold(store: Store, actor: Actor, *, project_id, scope_ref,
                            record_class, reason="", basis_ref="") -> dict:
    project = auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "retention_admin", project_id=project_id)
    record_class = (record_class or "").upper()
    if record_class not in RECORD_CLASSES:
        raise validation("record_class is not recognised.",
                         allowed=sorted(RECORD_CLASSES))
    scope_ref = str(scope_ref or "").strip()
    if not scope_ref:
        raise missing_basis("scope_ref")
    batch = store.q1("SELECT * FROM batches WHERE id=?", (scope_ref,))
    if batch and batch["project_id"] != project["id"]:
        # A batch from another project is concealed, never confirmed.
        raise concealed_not_found()
    if not batch and scope_ref != project["id"]:
        raise concealed_not_found()
    reason = str(reason or "").strip()
    if not reason:
        raise missing_basis("reason")
    existing = store.q1(
        "SELECT * FROM retention_preservation_holds WHERE project_id=? AND scope_ref=? "
        "AND record_class=? AND owner_org_id=? AND status='active'",
        (project_id, scope_ref, record_class, actor.acting_org_id))
    if existing:
        out = dict(existing)
        out["duplicate"] = True
        return out
    hold_id = new_id("PRH")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO retention_preservation_holds(id,project_id,scope_ref,"
            "record_class,owner_org_id,owner_person_id,reason,basis_ref,status,"
            "created_at) VALUES(?,?,?,?,?,?,?,?, 'active', ?)",
            (hold_id, project_id, scope_ref, record_class, actor.acting_org_id,
             actor.person_id, reason, str(basis_ref or ""), now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="RETENTION_HOLD_PLACED", entity_type="retention_hold",
                           entity_id=hold_id,
                           payload={"record_class": record_class,
                                    "scope_ref": scope_ref,
                                    "owner_org_id": actor.acting_org_id})
    out = _hold_or_404(store, hold_id)
    out["duplicate"] = False
    return out


def release_preservation_hold(store: Store, actor: Actor, hold_id, *, reason="") -> dict:
    hold = _hold_or_404(store, hold_id)
    project = store.q1("SELECT * FROM projects WHERE id=?", (hold["project_id"],))
    if not project:
        raise concealed_not_found()
    auth.accessible_project_or_404(store, actor, hold["project_id"])
    auth.check_action(store, actor, "retention_admin", project_id=hold["project_id"])
    if hold["owner_org_id"] != actor.acting_org_id:
        # ADR 31: ownership, not seniority, decides who may lift a hold.
        raise ApiError(403, "FOREIGN_RETENTION_HOLD",
                       "Only the organisation that placed this retention hold can "
                       "release it.", next_actions=["ASK_HOLD_OWNER_ORGANISATION"])
    if hold["status"] != "active":
        raise validation("This retention hold was already released; its history is "
                         "preserved.", code="RETENTION_HOLD_ALREADY_RELEASED")
    reason = str(reason or "").strip()
    if not reason:
        raise missing_basis("reason")
    with store.tx() as conn:
        conn.execute(
            "UPDATE retention_preservation_holds SET status='released', "
            "released_by_person=?, released_by_org=?, released_at=?, release_reason=? "
            "WHERE id=?", (actor.person_id, actor.acting_org_id, now_iso(), reason,
                           hold_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=hold["project_id"], actor_person_id=actor.person_id,
                           action="RETENTION_HOLD_RELEASED",
                           entity_type="retention_hold", entity_id=hold_id,
                           payload={"reason": reason,
                                    "owner_org_id": hold["owner_org_id"]})
    return _hold_or_404(store, hold_id)


def list_preservation_holds(store: Store, actor: Actor, project_id) -> list:
    auth.accessible_project_or_404(store, actor, project_id)
    rows = store.q("SELECT * FROM retention_preservation_holds WHERE project_id=? "
                   "ORDER BY created_at, id", (project_id,))
    return [dict(r) for r in rows]


# --------------------------------------------------------------- obligations
def _applicable_schedules(store: Store, project_id, party_orgs: set) -> list:
    rows = store.q("SELECT * FROM retention_schedules WHERE status='active' AND "
                   "(project_id=? OR project_id IS NULL) ORDER BY record_class, "
                   "party_org_id", (project_id,))
    out = []
    for row in rows:
        party = row["party_org_id"]
        if party != "*" and party_orgs and party not in party_orgs:
            continue
        if party != "*" and not party_orgs:
            continue
        out.append(dict(row))
    return out


def _trigger_at(batch: dict, trigger_kind: str, closeout_at):
    if trigger_kind == "RECORDED":
        return batch["created_at"]
    if trigger_kind == "CASE_CLOSED":
        return batch.get("closed_at") or closeout_at
    return None  # CONTRACT_END is set by an authorised disposition, never implied


def obligations(store: Store, actor: Actor, *, batch_id) -> dict:
    batch = _batch_or_404(store, actor, batch_id)
    project_id = batch["project_id"]
    parties = projects.party_map(store, project_id)
    party_orgs = {p["organisation_id"] for p in parties if p.get("organisation_id")}
    closeout = store.q1("SELECT created_at FROM closeout_runs WHERE batch_id=? "
                        "ORDER BY created_at DESC, id DESC LIMIT 1", (batch_id,))
    closeout_at = closeout["created_at"] if closeout else None
    preservation = [dict(r) for r in store.q(
        "SELECT * FROM retention_preservation_holds WHERE project_id=? AND status='active' "
        "AND (scope_ref=? OR scope_ref=?) ORDER BY created_at, id",
        (project_id, batch_id, project_id))]
    protective = [dict(r) for r in store.q(
        "SELECT id, scope_type, scope_id, status, concern_text FROM holds "
        "WHERE batch_id=? AND status IN ('protective','confirmed') ORDER BY id",
        (batch_id,))]
    now = now_dt()
    rows = []
    for schedule in _applicable_schedules(store, project_id, party_orgs):
        trigger_at = _trigger_at(batch, schedule["trigger_kind"], closeout_at)
        due_at = None
        if trigger_at:
            due_at = (parse_instant(trigger_at, "trigger_at")
                      + timedelta(days=schedule["minimum_days"]
                                  + schedule["extension_days"]))
        held_by = [h["id"] for h in preservation
                   if h["record_class"] in (schedule["record_class"], "CASE_RECORD")]
        protective_holds = [h["id"] for h in protective
                            if schedule["record_class"] in
                            ("CASE_RECORD", "EVIDENCE_ORIGINALS", "SIGNER_IDENTITY")]
        if held_by or protective_holds:
            status = "HELD"
        elif trigger_at is None:
            status = "PENDING_TRIGGER"
        elif due_at and now >= due_at:
            status = "OVERDUE"
        else:
            status = "ACTIVE"
        rows.append({
            "record_class": schedule["record_class"],
            "party_org_id": schedule["party_org_id"],
            "schedule_id": schedule["id"],
            "trigger_kind": schedule["trigger_kind"],
            "trigger_at": trigger_at,
            "minimum_days": schedule["minimum_days"],
            "extension_days": schedule["extension_days"],
            "due_at": due_at.isoformat().replace("+00:00", "Z") if due_at else None,
            "disclosure_status": schedule["disclosure_status"],
            "basis_ref": schedule["basis_ref"],
            "status": status,
            "held_by_preservation_holds": held_by,
            "protective_hold_ids": protective_holds,
        })
    blockers = []
    for row in rows:
        if row["status"] in BLOCKING_STATES:
            blockers.append({"record_class": row["record_class"],
                             "party_org_id": row["party_org_id"],
                             "status": row["status"],
                             "due_at": row["due_at"]})
    return {
        "batch_id": batch_id,
        "project_id": project_id,
        "obligations": rows,
        "blockers": blockers,
        "preservation_holds": preservation,
        "protective_holds": protective,
        "disposition_allowed": not blockers,
        "note": ("Cancelling a commercial contract does not end a retention "
                 "obligation or lift another party's hold."),
    }


# --------------------------------------------------------------- disposition
def request_disposition(store: Store, actor: Actor, *, batch_id,
                        request_kind="CONTRACT_CANCELLATION", reason="",
                        requested_effective_at=None) -> dict:
    batch = _batch_or_404(store, actor, batch_id)
    project_id = batch["project_id"]
    auth.check_action(store, actor, "retention_admin", project_id=project_id)
    request_kind = (request_kind or "CONTRACT_CANCELLATION").upper()
    if request_kind not in REQUEST_KINDS:
        raise validation("request_kind is not recognised.", allowed=sorted(REQUEST_KINDS))
    reason = str(reason or "").strip()
    if not reason:
        raise missing_basis("reason")
    effective = (parse_instant(requested_effective_at, "requested_effective_at")
                 if requested_effective_at else None)
    state = obligations(store, actor, batch_id=batch_id)
    blockers = state["blockers"]
    outcome = "RETAINED" if blockers else "AUTHORISED"
    disposition_id = new_id("DSP")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO retention_dispositions(id,project_id,batch_id,request_kind,"
            "reason,requested_effective_at,outcome,blockers_json,requested_by_person,"
            "requested_by_org,decided_by_person,decided_by_org,decided_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (disposition_id, project_id, batch_id, request_kind, reason,
             effective.isoformat().replace("+00:00", "Z") if effective else None,
             outcome, json.dumps(blockers, sort_keys=True), actor.person_id,
             actor.acting_org_id, actor.person_id, actor.acting_org_id, now, now))
        if outcome == "RETAINED":
            for blocker in blockers:
                conn.execute(
                    "INSERT INTO disposition_log(id,disposition_id,record_class,"
                    "party_org_id,action,basis_ref,created_at) VALUES(?,?,?,?,?,?,?)",
                    (new_id("DPL"), disposition_id, blocker["record_class"],
                     blocker["party_org_id"], "RETENTION_HELD",
                     f"{blocker['status']} (basis retained)", now))
        else:
            classes = {(row["record_class"], row["party_org_id"])
                       for row in state["obligations"]} or {("CASE_RECORD", "*")}
            for record_class, party_org_id in sorted(classes):
                conn.execute(
                    "INSERT INTO disposition_log(id,disposition_id,record_class,"
                    "party_org_id,action,basis_ref,created_at) VALUES(?,?,?,?,?,?,?)",
                    (new_id("DPL"), disposition_id, record_class, party_org_id,
                     "DISPOSITION_AUTHORISED", reason, now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="DISPOSITION_REQUESTED", entity_type="disposition",
                           entity_id=disposition_id,
                           payload={"request_kind": request_kind, "outcome": outcome,
                                    "blockers": len(blockers),
                                    "records_retained": outcome == "RETAINED"})
    out = dict(store.q1("SELECT * FROM retention_dispositions WHERE id=?",
                        (disposition_id,)))
    out["blockers"] = json.loads(out.pop("blockers_json") or "[]")
    out["log"] = [dict(r) for r in store.q(
        "SELECT record_class, party_org_id, action, basis_ref FROM disposition_log "
        "WHERE disposition_id=? ORDER BY record_class, party_org_id", (disposition_id,))]
    out["records_retrievable"] = True
    return out


def list_dispositions(store: Store, actor: Actor, *, batch_id) -> list:
    _batch_or_404(store, actor, batch_id)
    rows = store.q("SELECT * FROM retention_dispositions WHERE batch_id=? "
                   "ORDER BY created_at, id", (batch_id,))
    out = []
    for row in rows:
        item = dict(row)
        item["blockers"] = json.loads(item.pop("blockers_json") or "[]")
        out.append(item)
    return out


# ------------------------------------------------------------------ retrieval
def retrieve_records(store: Store, actor: Actor, *, batch_id) -> dict:
    """Proof that required records are still retrievable after a cancellation.

    Retrieval is read-only and never depends on a disposition outcome; the
    response states what exists, what was retained and why.
    """
    batch = _batch_or_404(store, actor, batch_id)
    auth.check_action(store, actor, "export_verify", project_id=batch["project_id"])
    state = obligations(store, actor, batch_id=batch_id)

    def count(table, where="batch_id=?", params=None):
        return store.q1(f"SELECT COUNT(*) AS n FROM {table} WHERE {where}",
                        params or (batch_id,))["n"]

    revisions = count("batch_revisions")
    evidence = store.q1(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN content_blob IS NOT NULL THEN 1 ELSE 0 END) "
        "AS with_bytes FROM evidence_files WHERE batch_revision_id IN "
        "(SELECT id FROM batch_revisions WHERE batch_id=?)", (batch_id,))
    records = {
        "CASE_RECORD": {
            "revisions": revisions,
            "decisions": store.q1(
                "SELECT COUNT(*) AS n FROM decisions WHERE revision_id IN "
                "(SELECT id FROM batch_revisions WHERE batch_id=?)", (batch_id,))["n"],
            "submissions": store.q1(
                "SELECT COUNT(*) AS n FROM submissions WHERE revision_id IN "
                "(SELECT id FROM batch_revisions WHERE batch_id=?)", (batch_id,))["n"],
            "holds": store.q1("SELECT COUNT(*) AS n FROM holds WHERE batch_id=?",
                              (batch_id,))["n"],
            "disputes": count("disputes"),
            "closeouts": count("closeout_runs"),
            "executions": count("execution_reports"),
        },
        "SIGNER_IDENTITY": {
            "signatures": store.q1(
                "SELECT COUNT(*) AS n FROM signatures WHERE revision_id IN "
                "(SELECT id FROM batch_revisions WHERE batch_id=?)", (batch_id,))["n"],
            "grants": store.q1("SELECT COUNT(*) AS n FROM grants WHERE project_id=?",
                               (batch["project_id"],))["n"],
        },
        "EVIDENCE_ORIGINALS": {
            "evidence_files": evidence["n"] or 0,
            "original_bytes_retained": evidence["with_bytes"] or 0,
            "originals_digest_only": (evidence["n"] or 0) - (evidence["with_bytes"] or 0),
        },
        "RECEIPTS_AND_DISPUTES": {
            "consignment_receipts": store.q1(
                "SELECT COUNT(*) AS n FROM consignment_receipts WHERE consignment_id IN "
                "(SELECT id FROM consignments WHERE batch_id=?)", (batch_id,))["n"],
            "dispute_evidence": store.q1(
                "SELECT COUNT(*) AS n FROM dispute_evidence WHERE dispute_id IN "
                "(SELECT id FROM disputes WHERE batch_id=?)", (batch_id,))["n"],
        },
    }
    return {
        "batch_id": batch_id,
        "retrievable": True,
        "audit_events": store.q1("SELECT COUNT(*) AS n FROM audit_events WHERE "
                                 "project_id=?", (batch["project_id"],))["n"],
        "records": records,
        "retention": {"blockers": state["blockers"],
                      "preservation_holds": state["preservation_holds"],
                      "protective_holds": state["protective_holds"]},
        "note": ("Retrieval reads the durable record set; a disposition changes the "
                 "ledger, never the case history."),
    }
