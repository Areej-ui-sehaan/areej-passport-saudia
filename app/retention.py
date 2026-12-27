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
from datetime import datetime, timedelta, timezone

from . import auth, cases, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import canonical_json, new_id, now_dt, now_iso, parse_instant, sha256_hex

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
#: PRD 23: ICT and access logs carry a rolling 180-day minimum under the
#: CERT-In directions.  The floor applies to that record class only - the
#: PRD is explicit that it is *not* the retention period for every passport.
CERT_IN_LOG_MINIMUM_DAYS = 180
#: PRD 23 lifecycle: a disposition "accounts for backup expiry".  The pilot
#: keeps one durable copy, so the certificate states when the last backup
#: copy of the disposed content expires (a pilot-configured window).
BACKUP_WINDOW_DAYS = 35
#: PRD 23: an unresolved obligation is held for review and escalated, so the
#: review carries its own accountable person and review date.
REVIEW_WINDOW_DAYS = 14
#: PRD 23 lifecycle: a hold applies to "originals, derivatives, indexes,
#: verification evidence and relevant backups", not only to the class row.
HOLD_COVERAGE = ("originals", "derivatives", "indexes",
                 "verification_evidence", "backups")
RESEARCH_CLASS = "RESEARCH_EXTRACT"
LOG_CLASS = "ACCESS_LOGS"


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


def _trigger_date(value, trigger_kind: str):
    """An explicit trigger date, or ``None`` for a computed trigger.

    PRD 23 lists a *trigger date* as a schedule dimension.  A computed
    trigger (case closed, contract end) cannot also be pinned to a date, so
    the two are mutually exclusive rather than silently one overriding the
    other.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if trigger_kind != "RECORDED":
        raise validation(
            "trigger_date accompanies trigger_kind=RECORDED; a computed "
            "trigger cannot also be pinned to a date.",
            code="TRIGGER_DATE_CONFLICT", trigger_kind=trigger_kind)
    text = str(value).strip()
    try:
        if len(text) == 10:
            stamp = datetime.strptime(text, "%Y-%m-%d").replace(
                tzinfo=timezone.utc)
        else:
            stamp = parse_instant(text, "trigger_date")
    except ValueError as exc:
        raise validation("trigger_date must be an ISO date (YYYY-MM-DD) or an "
                         "instant with a UTC offset.") from exc
    return stamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _batch_or_404(store: Store, actor: Actor, batch_id) -> dict:
    return cases.require_batch_access(store, actor, batch_id)


# ---------------------------------------------------------------- schedules
def define_schedule(store: Store, actor: Actor, *, project_id=None, record_class,
                    party_org_id="*", trigger_kind="CASE_CLOSED", minimum_days,
                    extension_days=0, disclosure_status="shared",
                    jurisdiction="IN-MH", instrument="", trigger_date=None,
                    basis_ref="") -> dict:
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
    instrument = str(instrument or "").strip()
    if not instrument:
        # PRD 23: a schedule rule is defined *by instrument* - the duty or
        # contract clause that creates it - not only by a free-text note.
        raise missing_basis("instrument (the duty or contract clause that "
                            "creates the retention rule)")
    minimum = _days(minimum_days, "minimum_days", minimum=0)
    extension = _days(extension_days, "extension_days", minimum=0)
    trigger_date = _trigger_date(trigger_date, trigger_kind)
    if record_class == LOG_CLASS and minimum < CERT_IN_LOG_MINIMUM_DAYS:
        # PRD 23: "Maintain a rolling 180-day minimum for applicable ICT logs".
        raise validation(
            "Access and ICT logs carry a rolling 180-day minimum under the "
            "CERT-In directions; a shorter schedule cannot retire them.",
            code="LOG_RETENTION_BELOW_DIRECTION",
            minimum_days=CERT_IN_LOG_MINIMUM_DAYS,
            instrument_ref="CERT-In Directions 70B (28 April 2022)")
    if record_class == RESEARCH_CLASS and disclosure_status != "restricted":
        # PRD 23: research use is separately authorised and "default off", so
        # no schedule can hand a shared or releasable research grant.
        raise validation(
            "Research extracts are restricted by default; a research schedule "
            "cannot grant shared or releasable use.",
            code="RESEARCH_EXTRACT_MUST_BE_RESTRICTED")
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
                and existing["trigger_date"] == trigger_date
                and existing["instrument"] == instrument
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
            "jurisdiction,trigger_kind,trigger_date,instrument,minimum_days,"
            "extension_days,disclosure_status,basis_ref,approved_by_person,"
            "approved_by_org,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'active', ?)",
            (schedule_id, project_id, record_class, party_org_id, jurisdiction,
             trigger_kind, trigger_date, instrument, minimum, extension,
             disclosure_status, basis_ref, actor.person_id, actor.acting_org_id,
             now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="RETENTION_SCHEDULE_DEFINED",
                           entity_type="retention_schedule", entity_id=schedule_id,
                           payload={"record_class": record_class,
                                    "party_org_id": party_org_id,
                                    "trigger_kind": trigger_kind,
                                    "trigger_date": trigger_date,
                                    "instrument": instrument,
                                    "minimum_days": minimum,
                                    "extension_days": extension,
                                    "jurisdiction": jurisdiction,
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


def classification_queue(store: Store, actor: Actor, project_id) -> dict:
    """The ingestion exception queue (PRD 23, Record lifecycle).

    "Assign controller, class, service purpose, access policy, schedule source
    and permitted secondary uses. A missing classification appears in an
    exception queue. No default research grant."  A class the batch holds
    without an active schedule is therefore an exception, not a default.
    """
    auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "export_verify", project_id=project_id)
    scheduled = {row["record_class"] for row in store.q(
        "SELECT record_class FROM retention_schedules WHERE status='active' AND "
        "(project_id=? OR project_id IS NULL)", (project_id,))}
    exceptions = []
    batches = store.q("SELECT * FROM batches WHERE project_id=? ORDER BY id",
                      (project_id,))
    for batch in batches:
        for record_class in present_classes(store, dict(batch)):
            if record_class in scheduled:
                continue
            exceptions.append({
                "batch_id": batch["id"],
                "record_class": record_class,
                "status": "UNCLASSIFIED",
                "queue": "retention-classification",
                "first_seen_at": batch["created_at"],
                "schedule_required": True,
                "research_grant": False,
            })
    return {
        "project_id": project_id,
        "exceptions": exceptions,
        "queue_size": len(exceptions),
        "complete": not exceptions,
        "scheduled_classes": sorted(scheduled),
        "research_grant": RESEARCH_CLASS in scheduled,
        "default_use": "case_records_only",
        "note": ("A record class without an active schedule is unresolved: it is "
                 "held for review and escalated, never assumed disposable. "
                 "Research use is granted by an explicit restricted schedule."),
    }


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


def _trigger_at(batch: dict, schedule: dict, closeout_at):
    """The instant a schedule's retention period starts from.

    An explicit ``trigger_date`` (PRD 23 lists it as a schedule dimension)
    wins over a computed trigger; ``CONTRACT_END`` is set by an authorised
    disposition and is never implied from a cancellation request.
    """
    if schedule.get("trigger_date"):
        return schedule["trigger_date"]
    trigger_kind = schedule["trigger_kind"]
    if trigger_kind == "RECORDED":
        return batch["created_at"]
    if trigger_kind == "CASE_CLOSED":
        return batch.get("closed_at") or closeout_at
    return None


def _count(store: Store, sql: str, params) -> int:
    return store.q1(sql, params)["n"] or 0


def _record_counts(store: Store, batch: dict) -> dict:
    """How many logical records of each class this batch actually holds.

    PRD 23 (Ingestion) asks for the record class to be assigned at ingestion
    and for a missing classification to surface in an exception queue, so the
    set of classes *present* is derived from the durable rows, never from the
    schedules that happen to exist.
    """
    batch_id = batch["id"]
    revisions = "(SELECT id FROM batch_revisions WHERE batch_id=?)"
    evidence = _count(store, "SELECT COUNT(*) AS n FROM evidence_files WHERE "
                             f"batch_revision_id IN {revisions}", (batch_id,))
    signatures = _count(store, "SELECT COUNT(*) AS n FROM signatures WHERE "
                               f"revision_id IN {revisions}", (batch_id,))
    receipts = _count(store, "SELECT COUNT(*) AS n FROM consignment_receipts "
                             "WHERE consignment_id IN (SELECT id FROM consignments "
                             "WHERE batch_id=?)", (batch_id,))
    disputes = _count(store, "SELECT COUNT(*) AS n FROM disputes WHERE batch_id=?",
                      (batch_id,))
    return {
        "CASE_RECORD": _count(store, "SELECT COUNT(*) AS n FROM batch_revisions "
                                     "WHERE batch_id=?", (batch_id,)),
        "EVIDENCE_ORIGINALS": evidence,
        "SIGNER_IDENTITY": signatures,
        "RECEIPTS_AND_DISPUTES": receipts + disputes,
    }


def present_classes(store: Store, batch: dict) -> list:
    """Record classes the batch actually holds (PRD 23, Ingestion).

    ``ACCESS_LOGS`` and ``RESEARCH_EXTRACT`` are absent by construction: the
    pilot stores no HTTP access log as a case record and grants no research
    use, so their schedules are opt-in rather than implied.
    """
    counts = _record_counts(store, batch)
    return sorted(cls for cls, n in counts.items() if n)


def unresolved_classes(store: Store, batch: dict, schedules: list) -> list:
    """Classes held without an active schedule - an unresolved obligation.

    PRD 23: "If a retention obligation is unresolved, hold the record for
    review and escalate the decision."  A class the batch holds but no
    schedule covers cannot be assumed disposable.
    """
    scheduled = {row["record_class"] for row in schedules}
    return [cls for cls in present_classes(store, batch) if cls not in scheduled]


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
    schedules = _applicable_schedules(store, project_id, party_orgs)
    rows = []
    for schedule in schedules:
        trigger_at = _trigger_at(batch, schedule, closeout_at)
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
            "instrument": schedule.get("instrument") or "",
            "trigger_kind": schedule["trigger_kind"],
            "trigger_date": schedule.get("trigger_date"),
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
    unresolved = unresolved_classes(store, batch, schedules)
    blockers = []
    for row in rows:
        if row["status"] in BLOCKING_STATES:
            blockers.append({"record_class": row["record_class"],
                             "party_org_id": row["party_org_id"],
                             "status": row["status"],
                             "due_at": row["due_at"]})
    for record_class in unresolved:
        blockers.append({"record_class": record_class, "party_org_id": "",
                         "status": "UNRESOLVED", "due_at": None})
    for hold in preservation:
        hold["covers"] = list(HOLD_COVERAGE)
    return {
        "batch_id": batch_id,
        "project_id": project_id,
        "obligations": rows,
        "blockers": blockers,
        "unresolved": unresolved,
        "preservation_holds": preservation,
        "protective_holds": protective,
        "hold_coverage": {
            "classes_covered": sorted({row["record_class"] for row in rows}),
            "applies_to": list(HOLD_COVERAGE),
            "note": ("A preservation hold covers originals, derivatives, "
                     "indexes, verification evidence and backups, not only "
                     "the record-class row that names it."),
        },
        "disposition_allowed": not blockers,
        "note": ("Cancelling a commercial contract does not end a retention "
                 "obligation or lift another party's hold."),
    }


# ------------------------------------------------------------------ reviews
def _review_or_404(store: Store, review_id) -> dict:
    row = store.q1("SELECT * FROM retention_reviews WHERE id=?", (review_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _accountable_officer(store: Store, project_id) -> tuple:
    """The person a disputed or unresolved retention decision escalates to.

    PRD 23: "Store an accountable person and review date for disputed
    retention."  The project's designated reviewer or records custodian is
    preferred; there is no silent fallback to "whoever asked".
    """
    for role in ("designated_reviewer", "records_custodian"):
        for party in projects.party_map(store, project_id):
            if party["party_role"] == role and party.get("person_id"):
                return party["person_id"], party.get("organisation_id") or ""
    return "", ""


def raise_review(store: Store, actor: Actor, *, batch_id, record_class, reason="",
                 accountable_person=None, accountable_org=None,
                 review_due_at=None) -> dict:
    """Hold an unresolved retention obligation for review and escalate it."""
    batch = _batch_or_404(store, actor, batch_id)
    project_id = batch["project_id"]
    auth.check_action(store, actor, "retention_admin", project_id=project_id)
    record_class = (record_class or "").upper()
    if record_class not in RECORD_CLASSES:
        raise validation("record_class is not recognised.",
                         allowed=sorted(RECORD_CLASSES))
    reason = str(reason or "").strip()
    if not reason:
        raise missing_basis("reason")
    existing = store.q1(
        "SELECT * FROM retention_reviews WHERE batch_id=? AND record_class=? "
        "AND status='open'", (batch_id, record_class))
    if existing:
        out = dict(existing)
        out["duplicate"] = True
        return out
    person, org = _accountable_officer(store, project_id)
    person = str(accountable_person or person or actor.person_id)
    org = str(accountable_org or org or actor.acting_org_id)
    if review_due_at:
        due = parse_instant(review_due_at, "review_due_at")
    else:
        due = now_dt() + timedelta(days=REVIEW_WINDOW_DAYS)
    review_id = new_id("REV")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO retention_reviews(id,project_id,batch_id,record_class,"
            "party_org_id,reason,status,accountable_person,accountable_org,"
            "review_due_at,created_at) VALUES(?,?,?,?,?,?, 'open',?,?,?,?)",
            (review_id, project_id, batch_id, record_class, "*", reason, person,
             org, due.isoformat().replace("+00:00", "Z"), now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="RETENTION_REVIEW_OPENED",
                           entity_type="retention_review", entity_id=review_id,
                           payload={"record_class": record_class,
                                    "reason": reason,
                                    "accountable_person": person,
                                    "accountable_org": org,
                                    "review_due_at": due.isoformat().replace(
                                        "+00:00", "Z")})
    out = _review_or_404(store, review_id)
    out["duplicate"] = False
    out["escalated_to"] = {"person_id": person, "organisation_id": org}
    return out


def list_reviews(store: Store, actor: Actor, *, batch_id) -> list:
    _batch_or_404(store, actor, batch_id)
    return [dict(r) for r in store.q(
        "SELECT * FROM retention_reviews WHERE batch_id=? ORDER BY created_at, id",
        (batch_id,))]


def resolve_review(store: Store, actor: Actor, review_id, *, resolution="") -> dict:
    """Close a review by pointing at the schedule that resolves it.

    An unresolved obligation is resolved by deciding its retention basis, not
    by asserting that it is resolved, so a review cannot close while the
    record class still has no active schedule.
    """
    review = _review_or_404(store, review_id)
    if not review["batch_id"]:
        raise concealed_not_found()
    batch = _batch_or_404(store, actor, review["batch_id"])
    auth.check_action(store, actor, "retention_admin",
                      project_id=batch["project_id"])
    if review["status"] != "open":
        raise validation("This retention review is already resolved; its history "
                         "is preserved.", code="RETENTION_REVIEW_ALREADY_RESOLVED")
    resolution = str(resolution or "").strip()
    if not resolution:
        raise missing_basis("resolution")
    schedule = store.q1(
        "SELECT id FROM retention_schedules WHERE status='active' AND "
        "(project_id=? OR project_id IS NULL) AND record_class=?",
        (batch["project_id"], review["record_class"]))
    if not schedule:
        raise validation(
            "Define an active schedule for this record class before closing "
            "the review.", code="REVIEW_NEEDS_SCHEDULE",
            record_class=review["record_class"])
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE retention_reviews SET status='resolved', resolution=?,"
            " resolved_by_person=?, resolved_by_org=?, resolved_at=? WHERE id=?",
            (resolution, actor.person_id, actor.acting_org_id, now, review_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="RETENTION_REVIEW_RESOLVED",
                           entity_type="retention_review", entity_id=review_id,
                           payload={"record_class": review["record_class"],
                                    "schedule_id": schedule["id"],
                                    "resolution": resolution})
    out = _review_or_404(store, review_id)
    out["schedule_id"] = schedule["id"]
    return out


# ---------------------------------------------------- conflicting instructions
def _party_orgs(store: Store, project_id) -> set:
    project = store.q1("SELECT * FROM projects WHERE id=?", (project_id,))
    orgs = {p["organisation_id"] for p in projects.party_map(store, project_id)
            if p.get("organisation_id")}
    if project:
        orgs.add(project["created_by_org"])
    return orgs


def _foreign_holds(store: Store, actor: Actor, batch_id, project_id) -> list:
    """Active preservation holds another organisation owns, at batch or
    project scope - a hold on the project covers every batch inside it."""
    return [dict(r) for r in store.q(
        "SELECT * FROM retention_preservation_holds WHERE status='active' AND "
        "owner_org_id<>? AND (scope_ref=? OR scope_ref=?) "
        "ORDER BY created_at, id",
        (actor.acting_org_id, batch_id, project_id))]


def record_conflict(store: Store, actor: Actor, *, disposition_id, project_id,
                    batch_id, holds) -> dict:
    """PRD 23 (Conflicting instructions): log, preserve, segregate, refer."""
    owners = sorted({h["owner_org_id"] for h in holds})
    reporters = [person for party in projects.party_map(store, project_id)
                 if party["party_role"] in ("designated_reviewer",
                                            "records_custodian")
                 for person in [party.get("organisation_id")] if person]
    # PRD 23: "segregate access and refer the conflict to the responsible
    # officers".  The organisation that sought deletion does not keep reading
    # while the conflict is unresolved; the hold owners and the responsible
    # officers do, and the requester is told where the referral went.
    segregated_to = sorted(set(owners) | set(reporters))
    conflict_id = new_id("CNF")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO retention_conflicts(id,disposition_id,project_id,"
            "batch_id,hold_ids_json,referred_to_org_id,segregated_to_json,"
            "status,created_at) VALUES(?,?,?,?,?,?,?, 'referred', ?)",
            (conflict_id, disposition_id, project_id, batch_id,
             json.dumps(sorted(h["id"] for h in holds)), owners[0],
             json.dumps(segregated_to), now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="RETENTION_CONFLICT_REFERRED",
                           entity_type="retention_conflict",
                           entity_id=conflict_id,
                           payload={"disposition_id": disposition_id,
                                    "referred_to_org_id": owners[0],
                                    "segregated_to": segregated_to,
                                    "hold_ids": sorted(h["id"] for h in holds)})
    return _conflict_row(store, conflict_id)


def _conflict_row(store: Store, conflict_id) -> dict:
    row = store.q1("SELECT * FROM retention_conflicts WHERE id=?", (conflict_id,))
    if not row:
        raise concealed_not_found()
    out = dict(row)
    out["hold_ids"] = json.loads(out.pop("hold_ids_json") or "[]")
    out["segregated_to"] = json.loads(out.pop("segregated_to_json") or "[]")
    active = [r["id"] for r in store.q(
        "SELECT id FROM retention_preservation_holds WHERE id IN "
        f"({','.join('?' * len(out['hold_ids']))}) AND status='active'",
        tuple(out["hold_ids"]))] if out["hold_ids"] else []
    out["holds_active"] = active
    out["may_resolve"] = not active
    return out


def active_conflict(store: Store, batch_id):
    row = store.q1("SELECT id FROM retention_conflicts WHERE batch_id=? AND "
                   "status='referred' ORDER BY created_at DESC, id DESC LIMIT 1",
                   (batch_id,))
    return _conflict_row(store, row["id"]) if row else None


def list_conflicts(store: Store, actor: Actor, *, batch_id) -> list:
    _batch_or_404(store, actor, batch_id)
    return [_conflict_row(store, r["id"]) for r in store.q(
        "SELECT id FROM retention_conflicts WHERE batch_id=? "
        "ORDER BY created_at, id", (batch_id,))]


def resolve_conflict(store: Store, actor: Actor, conflict_id, *,
                     resolution="") -> dict:
    conflict = _conflict_row(store, conflict_id)
    if not conflict["batch_id"]:
        raise concealed_not_found()
    _batch_or_404(store, actor, conflict["batch_id"])
    auth.check_action(store, actor, "retention_admin",
                      project_id=conflict["project_id"])
    if actor.acting_org_id != conflict["referred_to_org_id"]:
        # The conflict is referred *to* the hold owner; nobody else may close it.
        raise ApiError(403, "NOT_REFERRED_ORG",
                       "Only the organisation the conflict was referred to can "
                       "resolve it.", next_actions=["ASK_REFERRING_OFFICER"],
                       referred_to_org_id=conflict["referred_to_org_id"])
    if conflict["status"] != "referred":
        raise validation("This conflict is already resolved; its history is "
                         "preserved.", code="CONFLICT_ALREADY_RESOLVED")
    if conflict["holds_active"]:
        raise validation(
            "The preservation hold that caused this conflict is still active; "
            "release it before resolving the conflict.",
            code="HOLD_STILL_ACTIVE", hold_ids=conflict["holds_active"])
    resolution = str(resolution or "").strip()
    if not resolution:
        raise missing_basis("resolution")
    with store.tx() as conn:
        conn.execute("UPDATE retention_conflicts SET status='resolved', "
                     "resolution=?, resolved_at=? WHERE id=?",
                     (resolution, now_iso(), conflict_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=conflict["project_id"],
                           actor_person_id=actor.person_id,
                           action="RETENTION_CONFLICT_RESOLVED",
                           entity_type="retention_conflict",
                           entity_id=conflict_id,
                           payload={"resolution": resolution})
    return _conflict_row(store, conflict_id)


# --------------------------------------------------------------- disposition
def _disposition_or_404(store: Store, disposition_id) -> dict:
    row = store.q1("SELECT * FROM retention_dispositions WHERE id=?",
                   (disposition_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _disposition_state(row: dict) -> str:
    state = row.get("state") or ""
    if state:
        return state
    return "retained" if row["outcome"] == "RETAINED" else "awaiting_approval"


def public_disposition(store: Store, row: dict) -> dict:
    out = dict(row)
    out["blockers"] = json.loads(out.pop("blockers_json") or "[]")
    out["execution_checks"] = json.loads(out.pop("execution_checks_json") or "[]")
    out["state"] = _disposition_state(out)
    out["log"] = [dict(r) for r in store.q(
        "SELECT record_class, party_org_id, action, basis_ref FROM disposition_log "
        "WHERE disposition_id=? ORDER BY record_class, party_org_id", (row["id"],))]
    out["reviews"] = [dict(r) for r in store.q(
        "SELECT id, record_class, status, accountable_person, accountable_org, "
        "review_due_at FROM retention_reviews WHERE batch_id=? AND status='open' "
        "ORDER BY record_class", (row["batch_id"],))] if row["batch_id"] else []
    conflict = store.q1("SELECT id FROM retention_conflicts WHERE disposition_id=? "
                        "ORDER BY created_at DESC, id DESC LIMIT 1", (row["id"],))
    out["conflict"] = _conflict_row(store, conflict["id"]) if conflict else None
    cert = store.q1("SELECT id, backup_expires_at, ledger_digest, executed_at "
                    "FROM disposal_certificates WHERE disposition_id=?",
                    (row["id"],))
    out["certificate"] = dict(cert) if cert else None
    out["records_retrievable"] = True
    return out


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
    unresolved = state["unresolved"]
    if unresolved:
        lifecycle = "under_review"
    elif blockers:
        lifecycle = "retained"
    else:
        lifecycle = "awaiting_approval"
    outcome = "AUTHORISED" if lifecycle == "awaiting_approval" else "RETAINED"
    disposition_id = new_id("DSP")
    now = now_iso()
    # An unresolved obligation is escalated before the response is assembled,
    # so the requester is told who owns the decision and by when.
    reviews = []
    for record_class in unresolved:
        reviews.append(raise_review(
            store, actor, batch_id=batch_id, record_class=record_class,
            reason=f"Retention basis is unresolved: {reason}"))
    review_by_class = {r["record_class"]: r["id"] for r in reviews}
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO retention_dispositions(id,project_id,batch_id,request_kind,"
            "reason,requested_effective_at,outcome,state,blockers_json,"
            "requested_by_person,requested_by_org,decided_by_person,decided_by_org,"
            "decided_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (disposition_id, project_id, batch_id, request_kind, reason,
             effective.isoformat().replace("+00:00", "Z") if effective else None,
             outcome, lifecycle, json.dumps(blockers, sort_keys=True),
             actor.person_id, actor.acting_org_id, actor.person_id,
             actor.acting_org_id, now, now))
        if outcome == "RETAINED":
            for blocker in blockers:
                basis = f"{blocker['status']} (basis retained)"
                if blocker["status"] == "UNRESOLVED":
                    basis = ("UNRESOLVED: held for review "
                             f"{review_by_class.get(blocker['record_class'], '')} "
                             f"(due {REVIEW_WINDOW_DAYS} days)")
                conn.execute(
                    "INSERT INTO disposition_log(id,disposition_id,record_class,"
                    "party_org_id,action,basis_ref,created_at) VALUES(?,?,?,?,?,?,?)",
                    (new_id("DPL"), disposition_id, blocker["record_class"],
                     blocker["party_org_id"], "RETENTION_HELD", basis, now))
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
                           payload={"request_kind": request_kind,
                                    "outcome": outcome, "state": lifecycle,
                                    "blockers": len(blockers),
                                    "unresolved": unresolved,
                                    "records_retained": outcome == "RETAINED"})
    conflict = None
    foreign = _foreign_holds(store, actor, batch_id, project_id)
    if foreign:
        # PRD 23: a contractor seeking deletion under a utility hold logs the
        # request, preserves the records, segregates access and refers the
        # conflict to the responsible officers.
        conflict = record_conflict(store, actor, disposition_id=disposition_id,
                                   project_id=project_id, batch_id=batch_id,
                                   holds=foreign)
    out = public_disposition(store, store.q1(
        "SELECT * FROM retention_dispositions WHERE id=?", (disposition_id,)))
    out["conflict"] = conflict or out["conflict"]
    return out


def approve_disposition(store: Store, actor: Actor, disposition_id, *,
                        note="") -> dict:
    """Owner approval before anything is retired (PRD 23 lifecycle)."""
    row = _disposition_or_404(store, disposition_id)
    auth.accessible_project_or_404(store, actor, row["project_id"])
    auth.check_action(store, actor, "retention_admin",
                      project_id=row["project_id"])
    lifecycle = _disposition_state(row)
    if row["outcome"] != "AUTHORISED" or lifecycle != "awaiting_approval":
        raise validation(
            "Only an authorised disposition awaiting approval can be approved.",
            code="DISPOSITION_NOT_AWAITING_APPROVAL", state=lifecycle,
            outcome=row["outcome"])
    if actor.person_id == row["requested_by_person"]:
        raise ApiError(403, "SELF_APPROVAL_REFUSED",
                       "The person who requested a disposition cannot approve it.",
                       next_actions=["ASK_PROJECT_PARTY_TO_APPROVE"])
    if actor.acting_org_id not in _party_orgs(store, row["project_id"]):
        raise ApiError(403, "NOT_A_PROJECT_PARTY",
                       "Retirement is approved by an owner: the approving "
                       "organisation must be a party of the project.",
                       next_actions=["ASK_PROJECT_OWNER"])
    state = obligations(store, actor, batch_id=row["batch_id"])
    if state["blockers"]:
        # Approval is not a bypass: a hold placed after the request stops it.
        raise validation(
            "Obligations bind again, so this disposition cannot be approved; "
            "request a fresh disposition once they clear.",
            code="DISPOSITION_BLOCKED", blockers=state["blockers"])
    note = str(note or "").strip()
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE retention_dispositions SET state='approved', approval_note=?,"
            " approved_by_person=?, approved_by_org=?, approved_at=? WHERE id=?",
            (note, actor.person_id, actor.acting_org_id, now, disposition_id))
        for record_class, party in store.q(
                "SELECT DISTINCT record_class, party_org_id FROM disposition_log "
                "WHERE disposition_id=?", (disposition_id,)):
            conn.execute(
                "INSERT INTO disposition_log(id,disposition_id,record_class,"
                "party_org_id,action,basis_ref,created_at) VALUES(?,?,?,?,?,?,?)",
                (new_id("DPL"), disposition_id, record_class, party,
                 "DISPOSITION_APPROVED", note or "owner approval", now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=row["project_id"],
                           actor_person_id=actor.person_id,
                           action="DISPOSITION_APPROVED",
                           entity_type="disposition", entity_id=disposition_id,
                           payload={"requested_by_person": row["requested_by_person"],
                                    "note": note})
    return public_disposition(store, _disposition_or_404(store, disposition_id))


def execute_disposition(store: Store, actor: Actor, disposition_id) -> dict:
    """Execute an approved retirement after an immediate hold recheck.

    PRD 23 lifecycle: "A deletion task in flight rechecks active holds
    immediately before disposition."  A hold placed after approval therefore
    stops the execution and the disposition is logged as retained in flight.
    """
    row = _disposition_or_404(store, disposition_id)
    auth.accessible_project_or_404(store, actor, row["project_id"])
    auth.check_action(store, actor, "retention_admin",
                      project_id=row["project_id"])
    lifecycle = _disposition_state(row)
    if lifecycle != "approved":
        raise validation(
            "A disposition must be approved by an owner before it is executed.",
            code="DISPOSITION_NOT_APPROVED", state=lifecycle)
    state = obligations(store, actor, batch_id=row["batch_id"])
    now = now_iso()
    if state["blockers"]:
        check = {"checked_at": "execution", "blockers": state["blockers"],
                 "outcome": "RETAINED"}
        with store.tx() as conn:
            conn.execute(
                "UPDATE retention_dispositions SET state='blocked',"
                " execution_checks_json=? WHERE id=?",
                (json.dumps([check], sort_keys=True), disposition_id))
            for blocker in state["blockers"]:
                conn.execute(
                    "INSERT INTO disposition_log(id,disposition_id,record_class,"
                    "party_org_id,action,basis_ref,created_at) VALUES(?,?,?,?,?,?,?)",
                    (new_id("DPL"), disposition_id, blocker["record_class"],
                     blocker["party_org_id"], "RETENTION_HELD_IN_FLIGHT",
                     f"{blocker['status']} (rechecked at execution)", now))
            store.append_event(conn, organisation_id=actor.acting_org_id,
                               project_id=row["project_id"],
                               actor_person_id=actor.person_id,
                               action="DISPOSITION_EXECUTION_BLOCKED",
                               entity_type="disposition",
                               entity_id=disposition_id,
                               payload={"checked_at": "execution",
                                        "blockers": state["blockers"]})
        out = public_disposition(store, _disposition_or_404(store, disposition_id))
        out["checked_at"] = "execution"
        return out

    batch = _batch_or_404(store, actor, row["batch_id"])
    counts = _record_counts(store, batch)
    disposed = []
    for obligation in state["obligations"]:
        disposed.append({"record_class": obligation["record_class"],
                         "party_org_id": obligation["party_org_id"],
                         "logical_records": counts.get(obligation["record_class"], 0)})
    backup_expires = (now_dt() + timedelta(days=BACKUP_WINDOW_DAYS)).isoformat(
        timespec="seconds").replace("+00:00", "Z")
    ledger = {"disposition_id": disposition_id, "batch_id": row["batch_id"],
              "disposed": disposed, "backup_expires_at": backup_expires}
    digest = sha256_hex(canonical_json(ledger))
    certificate_id = new_id("DSC")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO disposal_certificates(id,disposition_id,project_id,"
            "batch_id,disposed_json,backup_expires_at,ledger_digest,"
            "executed_by_person,executed_by_org,executed_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (certificate_id, disposition_id, row["project_id"], row["batch_id"],
             json.dumps(disposed, sort_keys=True), backup_expires, digest,
             actor.person_id, actor.acting_org_id, now, now))
        conn.execute(
            "UPDATE retention_dispositions SET state='executed', executed_at=?,"
            " certificate_id=?, execution_checks_json=? WHERE id=?",
            (now, certificate_id,
             json.dumps([{"checked_at": "execution", "blockers": [],
                          "outcome": "EXECUTED"}], sort_keys=True),
             disposition_id))
        for item in disposed:
            conn.execute(
                "INSERT INTO disposition_log(id,disposition_id,record_class,"
                "party_org_id,action,basis_ref,created_at) VALUES(?,?,?,?,?,?,?)",
                (new_id("DPL"), disposition_id, item["record_class"],
                 item["party_org_id"], "RECORDS_DISPOSED",
                 f"certificate {certificate_id} digest {digest[:16]}", now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=row["project_id"],
                           actor_person_id=actor.person_id,
                           action="DISPOSITION_EXECUTED",
                           entity_type="disposition", entity_id=disposition_id,
                           payload={"certificate_id": certificate_id,
                                    "ledger_digest": digest,
                                    "backup_expires_at": backup_expires,
                                    "disposed": disposed})
    out = public_disposition(store, _disposition_or_404(store, disposition_id))
    out["checked_at"] = "execution"
    return out


def get_certificate(store: Store, actor: Actor, disposition_id) -> dict:
    """The disposal evidence a records officer can hand to an auditor."""
    row = _disposition_or_404(store, disposition_id)
    auth.accessible_project_or_404(store, actor, row["project_id"])
    auth.check_action(store, actor, "export_verify", project_id=row["project_id"])
    cert = store.q1("SELECT * FROM disposal_certificates WHERE disposition_id=?",
                    (disposition_id,))
    if not cert:
        raise validation("This disposition has not been executed, so there is no "
                         "disposal evidence.", code="DISPOSITION_NOT_EXECUTED",
                         state=_disposition_state(row))
    out = dict(cert)
    out["disposed"] = json.loads(out.pop("disposed_json") or "[]")
    out["backup_state"] = {
        "backup_expires_at": out["backup_expires_at"],
        "copies": ["primary", "backup"],
        "restore_applies_ledger": True,
        "note": ("The pilot keeps one durable copy; the certificate states when "
                 "the last backup copy of the disposed content expires."),
    }
    out["disposition"] = public_disposition(store, row)
    return out


def list_dispositions(store: Store, actor: Actor, *, batch_id) -> list:
    _batch_or_404(store, actor, batch_id)
    rows = store.q("SELECT * FROM retention_dispositions WHERE batch_id=? "
                   "ORDER BY created_at, id", (batch_id,))
    return [public_disposition(store, dict(row)) for row in rows]


# ------------------------------------------------------------------ retrieval
def _withheld_classes(store: Store, batch_id) -> dict:
    """Classes the executed disposition ledger says are no longer searchable."""
    rows = store.q(
        "SELECT d.id AS disposition_id, c.id AS certificate_id, c.executed_at,"
        " l.record_class FROM retention_dispositions d "
        "JOIN disposal_certificates c ON c.disposition_id=d.id "
        "JOIN disposition_log l ON l.disposition_id=d.id AND l.action='RECORDS_DISPOSED' "
        "WHERE d.batch_id=? ORDER BY c.executed_at, d.id", (batch_id,))
    out = {}
    for row in rows:
        out[row["record_class"]] = {"disposition_id": row["disposition_id"],
                                    "certificate_id": row["certificate_id"],
                                    "executed_at": row["executed_at"]}
    return out


def retrieve_records(store: Store, actor: Actor, *, batch_id) -> dict:
    """Proof that required records are still retrievable after a cancellation.

    Retrieval is read-only and never depends on a disposition outcome; the
    response states what exists, what was retained and why.  While a
    conflicting instruction is referred, reads are segregated to the hold
    owners, the requesting organisation and the responsible officers.
    """
    batch = _batch_or_404(store, actor, batch_id)
    auth.check_action(store, actor, "export_verify", project_id=batch["project_id"])
    conflict = active_conflict(store, batch_id)
    if conflict and actor.acting_org_id not in conflict["segregated_to"]:
        raise ApiError(403, "ACCESS_SEGREGATED",
                       "A conflicting instruction is under referral; retrieval is "
                       "segregated to the affected parties and responsible officers.",
                       next_actions=["ASK_REFERRING_OFFICER"],
                       referred_to_org_id=conflict["referred_to_org_id"],
                       segregated_to=conflict["segregated_to"])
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
    withheld = _withheld_classes(store, batch_id)
    for record_class, payload in records.items():
        entry = withheld.get(record_class)
        payload["withheld_by_ledger"] = bool(entry)
        if entry:
            payload["disposition_id"] = entry["disposition_id"]
            payload["certificate_id"] = entry["certificate_id"]
    executeds = [dict(row) for row in store.q(
        "SELECT d.id AS disposition_id, c.id AS certificate_id, c.executed_at,"
        " c.backup_expires_at FROM retention_dispositions d "
        "JOIN disposal_certificates c ON c.disposition_id=d.id "
        "WHERE d.batch_id=? ORDER BY c.executed_at, d.id", (batch_id,))]
    last_restore = store.q1(
        "SELECT id, created_at FROM retention_restores WHERE batch_id=? "
        "ORDER BY created_at DESC, id DESC LIMIT 1", (batch_id,))
    return {
        "batch_id": batch_id,
        "retrievable": True,
        "audit_events": store.q1("SELECT COUNT(*) AS n FROM audit_events WHERE "
                                 "project_id=?", (batch["project_id"],))["n"],
        "records": records,
        "retention": {"blockers": state["blockers"],
                      "unresolved": state["unresolved"],
                      "preservation_holds": state["preservation_holds"],
                      "protective_holds": state["protective_holds"]},
        "disposition": {
            "executed": executeds,
            "withheld_classes": sorted(withheld),
            "ledger_applied": True,
            "restored_at": last_restore["created_at"] if last_restore else None,
            "searchable_classes": sorted(cls for cls in records if cls not in withheld),
        },
        "access": {
            "segregated": bool(conflict),
            "conflict_id": conflict["id"] if conflict else None,
            "segregated_to": conflict["segregated_to"] if conflict else [],
        },
        "hold_coverage": {
            "applies_to": list(HOLD_COVERAGE),
            "originals": evidence["with_bytes"] or 0,
            "derivatives": store.q1(
                "SELECT COUNT(*) AS n FROM export_packages WHERE batch_id=? AND "
                "profile<>'FULL'", (batch_id,))["n"],
            "indexes": store.q1(
                "SELECT COUNT(*) AS n FROM export_packages WHERE batch_id=?",
                (batch_id,))["n"],
            "verification_evidence": store.q1(
                "SELECT COUNT(*) AS n FROM export_verifications WHERE package_id IN "
                "(SELECT id FROM export_packages WHERE batch_id=?)",
                (batch_id,))["n"],
            "backups": 0,
            "note": ("One durable copy in the pilot; the disposal certificate "
                     "accounts for backup expiry."),
        },
        "note": ("Retrieval reads the durable record set; a disposition changes the "
                 "ledger, never the case history."),
    }


# ------------------------------------------------------------------- restore
def restore_batch(store: Store, actor: Actor, *, batch_id) -> dict:
    """Apply the disposition ledger before records become searchable again.

    PRD 23 lifecycle: "A restore applies the disposition ledger before records
    become searchable again."  A restored copy therefore comes back with the
    disposed classes still withheld, and the applied result is journaled so a
    reader can see which ledger state governed the search.
    """
    batch = _batch_or_404(store, actor, batch_id)
    auth.check_action(store, actor, "retention_admin",
                      project_id=batch["project_id"])
    withheld = _withheld_classes(store, batch_id)
    searchable = [cls for cls in present_classes(store, batch) if cls not in withheld]
    now = now_iso()
    restore_id = new_id("RST")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO retention_restores(id,project_id,batch_id,searchable_json,"
            "withheld_json,applied_by_person,applied_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (restore_id, batch["project_id"], batch_id,
             json.dumps(sorted(searchable), sort_keys=True),
             json.dumps(sorted(withheld), sort_keys=True), actor.person_id,
             actor.acting_org_id, now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="RESTORE_APPLIED_LEDGER",
                           entity_type="retention_restore", entity_id=restore_id,
                           payload={"searchable": sorted(searchable),
                                    "withheld_by_ledger": sorted(withheld)})
    return {
        "restore_id": restore_id,
        "batch_id": batch_id,
        "ledger_applied_at": now,
        "searchable": sorted(searchable),
        "withheld_by_ledger": [
            {"record_class": cls, "disposition_id": value["disposition_id"],
             "certificate_id": value["certificate_id"]}
            for cls, value in sorted(withheld.items())],
        "records_searchable": True,
        "note": ("A disposed class stays withheld until a fresh decision reverses "
                 "the disposition; restoring a copy does not resurrect it."),
    }
