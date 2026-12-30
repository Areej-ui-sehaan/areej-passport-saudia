"""PR-19 escalation notices (extracted from holds.py per ADR 24).

§08 urgent notices: the site-approved direct contact is shown immediately
(status carries it); dispatch, delivery, acknowledgement, backup
assignment and formal-notice reconciliation are independent transitions.
E-mail delivery is never acknowledgement and a support ticket is never
official notice.  Acknowledgement is terminal for attempts, backup
assignment and re-acknowledgement — the row never regresses — and a
failed primary delivery assigns only a *real* named backup: no phantom
placeholder is fabricated when none is staffed.
"""
from __future__ import annotations

from datetime import timedelta

from . import auth, cases, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_dt, now_iso, parse_instant, iso_z

DIRECT_CHANNELS = {"phone", "call", "in_person", "portal", "formal_notice",
                   "direct"}
ACK_METHODS = DIRECT_CHANNELS
ATTEMPT_CHANNELS = DIRECT_CHANNELS | {"email"}
TERMINAL_HOLD_STATUSES = {"released", "cleared_mistaken"}


# ------------------------------------------------------------------- helpers
def _channel(value, fallback="phone") -> str:
    chan = (value or fallback or "phone").strip().lower()
    if chan not in ATTEMPT_CHANNELS:
        raise validation("channel is not recognised.", code="CHANNEL_UNKNOWN",
                         allowed=sorted(ATTEMPT_CHANNELS))
    return chan


def _require_not_acknowledged(notice: dict):
    if notice["acknowledgement_status"] == "acknowledged":
        raise validation("This notice was already acknowledged; its record "
                         "is final and attempts/backup changes are closed.",
                         code="NOTICE_ALREADY_ACKNOWLEDGED",
                         notice_id=notice["id"])


def _hold_row(store: Store, hold_id) -> dict:
    row = store.q1("SELECT * FROM holds WHERE id=?", (hold_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _require_hold_access(store: Store, actor: Actor, hold: dict) -> dict:
    if hold.get("batch_id"):
        cases.require_batch_access(store, actor, hold["batch_id"])
    elif hold.get("project_id"):
        projects.accessible_project_or_404(store, actor, hold["project_id"])
    return hold


def _notice_or_404(store: Store, notice_id) -> dict:
    row = store.q1("SELECT * FROM escalation_notices WHERE id=?", (notice_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _require_notice_access(store: Store, actor: Actor, notice: dict) -> dict:
    if notice.get("batch_id"):
        cases.require_batch_access(store, actor, notice["batch_id"])
    elif notice.get("project_id"):
        projects.accessible_project_or_404(store, actor, notice["project_id"])
    return notice


def public_notice(store: Store, row) -> dict:
    out = dict(row)
    out["required_recipient"] = bool(out["required_recipient"])
    out["attempts"] = [dict(r) for r in store.q(
        "SELECT * FROM escalation_attempts WHERE notice_id=? ORDER BY attempt_no",
        (out["id"],))]
    return out


def notices_for_hold(store: Store, hold_id) -> list:
    return [public_notice(store, r) for r in store.q(
        "SELECT * FROM escalation_notices WHERE hold_id=? "
        "ORDER BY created_at, rowid", (hold_id,))]


def insert_notice(conn, actor: Actor, *, hold_id, batch_id, project_id,
                  notice_type="direct_contact", recipient_ref="",
                  recipient_person_id=None, recipient_org_id=None,
                  channel="phone", required=True, backup_ref="",
                  backup_person_id=None, backup_org_id=None,
                  service_basis_ref="", now=None):
    """Queue the direct-channel follow-up inside the caller's transaction."""
    now = now or now_iso()
    notice_id = new_id("ESC")
    conn.execute(
        "INSERT INTO escalation_notices(id,hold_id,batch_id,project_id,notice_type,"
        "recipient_ref,recipient_person_id,recipient_org_id,channel,required_recipient,"
        "status,dispatch_status,delivery_status,acknowledgement_status,"
        "reconciliation_status,backup_ref,backup_person_id,backup_org_id,"
        "created_by_person,created_by_org,created_at,updated_at,service_basis_ref) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,'queued','queued','pending','pending','pending',"
        "?,?,?,?,?,?,?,?)",
        (notice_id, hold_id, batch_id, project_id, notice_type, recipient_ref or "",
         recipient_person_id, recipient_org_id, channel or "phone",
         1 if required else 0, backup_ref or "", backup_person_id, backup_org_id,
         actor.person_id, actor.acting_org_id, now, now, service_basis_ref or ""))
    return notice_id


# ------------------------------------------------------------------- notices
def create_escalation_notice(store: Store, actor: Actor, hold_id, *,
                             recipient_ref="", recipient_person_id=None,
                             recipient_org_id=None, channel="phone", required=True,
                             backup_ref="", backup_person_id=None,
                             backup_org_id=None, notice_type="direct_contact",
                             service_basis_ref="") -> dict:
    hold = _require_hold_access(store, actor, _hold_row(store, hold_id))
    if hold["status"] in TERMINAL_HOLD_STATUSES:
        raise validation("This hold was already released; its history is "
                         "preserved and no new notices are spawned.",
                         code="HOLD_ALREADY_RELEASED", hold_id=hold_id)
    auth.check_action(store, actor, "escalation_record", project_id=hold["project_id"])
    auth.resolve_party_refs(store, recipient_person_id, recipient_org_id,
                            person_field="recipient_person_id",
                            org_field="recipient_org_id")
    auth.resolve_party_refs(store, backup_person_id, backup_org_id,
                            person_field="backup_person_id",
                            org_field="backup_org_id")
    chan = _channel(channel)
    recipient = recipient_ref or hold.get("contact_ref") or ""
    if not recipient and not recipient_person_id:
        raise missing_basis("recipient_ref or recipient_person_id")
    # PR-61: a formal notice is served on the party the record names as the notice
    # recipient, or on another party with a basis that the notice keeps.
    service = None
    if chan == "formal_notice":
        from . import parties as _parties
        service = _parties.assert_serviceable(
            store, actor, hold["project_id"],
            recipient_org_id=recipient_org_id,
            recipient_person_id=recipient_person_id,
            service_basis_ref=service_basis_ref, formal=True)
    with store.tx() as conn:
        notice_id = insert_notice(
            conn, actor, hold_id=hold_id, batch_id=hold.get("batch_id"),
            project_id=hold["project_id"], notice_type=notice_type,
            recipient_ref=recipient, recipient_person_id=recipient_person_id,
            recipient_org_id=recipient_org_id, channel=chan, required=required,
            backup_ref=backup_ref, backup_person_id=backup_person_id,
            backup_org_id=backup_org_id,
            service_basis_ref=(service or {}).get("service_basis_ref", ""))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=hold["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_NOTICE_CREATED", entity_type="escalation_notice",
                           entity_id=notice_id,
                           payload={"hold_id": hold_id,
                                    "service_state": (service or {}).get("state"),
                                    "service_basis_ref": (service or {}).get(
                                        "service_basis_ref") or None})
    return get_escalation_notice(store, actor, notice_id)


def get_escalation_notice(store: Store, actor: Actor, notice_id) -> dict:
    notice = _require_notice_access(store, actor, _notice_or_404(store, notice_id))
    return public_notice(store, notice)


def list_escalation_notices(store: Store, actor: Actor, hold_id) -> list:
    _require_hold_access(store, actor, _hold_row(store, hold_id))
    return notices_for_hold(store, hold_id)


# ------------------------------------------------------------------- attempts
def record_escalation_attempt(store: Store, actor: Actor, notice_id, *, channel=None,
                              outcome, attempted_at=None, response_ref="",
                              failure_reason="", note="",
                              backup_ref="", backup_person_id=None, backup_org_id=None) -> dict:
    """One attempt.  ``delivered`` never implies acknowledged; a failed
    primary delivery assigns the staffed backup when one is named and the
    hold stays in force either way.  Attempts are closed once acknowledged."""
    notice = _require_notice_access(store, actor, _notice_or_404(store, notice_id))
    _require_not_acknowledged(notice)
    auth.check_action(store, actor, "escalation_record", project_id=notice["project_id"])
    outcome = (outcome or "").strip().lower()
    allowed = {"dispatched", "delivered", "acknowledged", "failed", "no_answer",
               "queued"}
    if outcome not in allowed:
        raise validation("outcome is not recognised.", allowed=sorted(allowed))
    if outcome == "failed" and not failure_reason and not response_ref:
        raise missing_basis("failure_reason or response_ref for a failed delivery")
    if outcome == "acknowledged" and not response_ref:
        raise missing_basis("response_ref for an acknowledgement")
    chan = _channel(channel or notice["channel"])
    if outcome == "acknowledged" and chan not in ACK_METHODS:
        raise validation("Acknowledgement requires a direct channel; e-mail "
                         "delivery and support tickets never count.",
                         code="ACK_CHANNEL_NOT_DIRECT")
    auth.resolve_party_refs(store, backup_person_id, backup_org_id,
                            person_field="backup_person_id",
                            org_field="backup_org_id")
    when = parse_instant(attempted_at, "attempted_at") if attempted_at else now_dt()
    if when > now_dt() + timedelta(seconds=60):
        raise validation("attempted_at is in the future; server time "
                         "governs the attempt record.",
                         code="ATTEMPT_IN_FUTURE", attempted_at=iso_z(when))
    now = now_iso()
    attempt_id = new_id("ATT")
    backup_assigned = False
    with store.tx() as conn:
        last = conn.execute("SELECT COALESCE(MAX(attempt_no),0) AS n FROM "
                            "escalation_attempts WHERE notice_id=?",
                            (notice_id,)).fetchone()
        attempt_no = last["n"] + 1
        conn.execute(
            "INSERT INTO escalation_attempts(id,notice_id,attempt_no,channel,outcome,"
            "attempted_at,initiated_by_person,initiated_by_org,response_ref,"
            "failure_reason,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (attempt_id, notice_id, attempt_no, chan, outcome, iso_z(when),
             actor.person_id, actor.acting_org_id, response_ref or "",
             failure_reason or "", note or "", now))
        dispatch = notice["dispatch_status"]
        delivery = notice["delivery_status"]
        ack = notice["acknowledgement_status"]
        status = notice["status"]
        backup_updates = ""
        params: list = []
        if outcome in {"dispatched", "delivered", "acknowledged"}:
            dispatch = "dispatched"
        if outcome == "delivered":
            delivery = "delivered"
            status = "delivered"
        if outcome == "acknowledged":
            delivery = "delivered"
            ack = "acknowledged"
            status = "acknowledged"
            params = [actor.person_id, actor.acting_org_id, now, response_ref]
            backup_updates = ("acknowledged_by_person=?, acknowledged_by_org=?, "
                              "acknowledged_at=?, acknowledgement_ref=?, ")
        if outcome in {"failed", "no_answer"}:
            dispatch = "failed"
            delivery = "failed"
            status = "failed"
            # Assign only a real staffed backup — never a placeholder
            # (ADR 24).  With none named, the failure stands unassigned
            # until assign_backup names one.
            chosen_ref = backup_ref or notice["backup_ref"] or ""
            chosen_person = backup_person_id or notice["backup_person_id"]
            chosen_org = backup_org_id or notice["backup_org_id"]
            if chosen_ref or chosen_person:
                backup_assigned = True
                backup_updates = ("backup_ref=?, backup_person_id=?, backup_org_id=?, "
                                  "backup_assigned_by=?, backup_assigned_at=?, ")
                params = [chosen_ref, chosen_person, chosen_org, actor.person_id, now]
        conn.execute(
            f"UPDATE escalation_notices SET status=?, dispatch_status=?, "
            f"delivery_status=?, acknowledgement_status=?, {backup_updates}"
            f"updated_at=? WHERE id=?",
            (status, dispatch, delivery, ack, *params, now, notice_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=notice["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_ATTEMPT_RECORDED",
                           entity_type="escalation_notice", entity_id=notice_id,
                           payload={"attempt_id": attempt_id, "attempt_no": attempt_no,
                                    "channel": chan, "outcome": outcome,
                                    "backup_assigned": backup_assigned})
    return get_escalation_notice(store, actor, notice_id)


def acknowledge_escalation(store: Store, actor: Actor, notice_id, *, method,
                           response_ref, acknowledged_by_person=None,
                           acknowledged_by_org=None) -> dict:
    """Acknowledgement requires a direct-channel response.  E-mail delivery
    and support tickets never count (PR-19)."""
    notice = _require_notice_access(store, actor, _notice_or_404(store, notice_id))
    _require_not_acknowledged(notice)
    auth.check_action(store, actor, "escalation_record", project_id=notice["project_id"])
    method = (method or "").strip().lower()
    if method == "support_ticket":
        raise validation("A support ticket is insufficient proof of official "
                         "notice or acknowledgement.", code="SUPPORT_TICKET_NOT_ACK")
    if method not in ACK_METHODS:
        raise validation("method must be a direct channel.", allowed=sorted(ACK_METHODS))
    if not response_ref or not str(response_ref).strip():
        raise missing_basis("response_ref")
    auth.resolve_party_refs(store, acknowledged_by_person, acknowledged_by_org,
                            person_field="acknowledged_by_person",
                            org_field="acknowledged_by_org")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE escalation_notices SET status='acknowledged', "
            "dispatch_status='dispatched', delivery_status='delivered', "
            "acknowledgement_status='acknowledged', acknowledged_by_person=?, "
            "acknowledged_by_org=?, acknowledged_at=?, acknowledgement_ref=?, "
            "updated_at=? WHERE id=?",
            (acknowledged_by_person or actor.person_id,
             acknowledged_by_org or actor.acting_org_id, now,
             str(response_ref).strip(), now, notice_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=notice["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_ACKNOWLEDGED", entity_type="escalation_notice",
                           entity_id=notice_id,
                           payload={"method": method,
                                    "acknowledgement_ref": str(response_ref).strip()})
    return get_escalation_notice(store, actor, notice_id)


def assign_backup(store: Store, actor: Actor, notice_id, *, backup_ref="",
                  backup_person_id=None, backup_org_id=None) -> dict:
    notice = _require_notice_access(store, actor, _notice_or_404(store, notice_id))
    _require_not_acknowledged(notice)
    auth.check_action(store, actor, "escalation_record", project_id=notice["project_id"])
    if not (backup_ref or backup_person_id):
        raise missing_basis("backup_ref or backup_person_id")
    auth.resolve_party_refs(store, backup_person_id, backup_org_id,
                            person_field="backup_person_id",
                            org_field="backup_org_id")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE escalation_notices SET backup_ref=?, backup_person_id=?, "
            "backup_org_id=?, backup_assigned_by=?, backup_assigned_at=?, "
            "status=CASE WHEN status='failed' THEN 'backup_assigned' ELSE status END, "
            "updated_at=? WHERE id=?",
            (backup_ref or notice["backup_ref"], backup_person_id, backup_org_id,
             actor.person_id, now, now, notice_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=notice["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_BACKUP_ASSIGNED",
                           entity_type="escalation_notice", entity_id=notice_id,
                           payload={"backup_ref": backup_ref or ""})
    return get_escalation_notice(store, actor, notice_id)


def reconcile_escalation(store: Store, actor: Actor, notice_id, *, formal_notice_ref) -> dict:
    notice = _require_notice_access(store, actor, _notice_or_404(store, notice_id))
    auth.check_action(store, actor, "escalation_record", project_id=notice["project_id"])
    if not formal_notice_ref or not str(formal_notice_ref).strip():
        raise missing_basis("formal_notice_ref")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE escalation_notices SET reconciliation_status='reconciled', "
            "formal_notice_ref=?, status=CASE WHEN acknowledgement_status='acknowledged' "
            "THEN 'reconciled' ELSE status END, updated_at=? WHERE id=?",
            (str(formal_notice_ref).strip(), now, notice_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=notice["project_id"], actor_person_id=actor.person_id,
                           action="ESCALATION_RECONCILED_WITH_FORMAL_NOTICE",
                           entity_type="escalation_notice", entity_id=notice_id,
                           payload={"formal_notice_ref": str(formal_notice_ref).strip()})
    return get_escalation_notice(store, actor, notice_id)
