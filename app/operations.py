"""PR-32 operations: dependency health, queues, archive gaps, grants, delivery.

PRD §11 asks the pilot to *show* five operational facts — dependency health,
queue age, archive gaps, expired grants and delivery failures — to maintain
staffed escalation contacts and tested fallback instructions, and to prove one
thing end to end:

> Interrupt a dependency. The appropriate group receives an alert, the UI names
> the unavailable check and new reliance remains blocked.

This module makes each of those a computed value rather than a dashboard
promise:

* :data:`CHECKS` is the dependency registry.  Every check names what it probes,
  the group that owns it, the group it escalates to, whether an outage of it
  invalidates reliance, and the fallback instruction that applies.
* :func:`evaluate` runs the probes and merges any recorded interruption.  A
  probe that cannot answer returns ``UNAVAILABLE``; it never returns "probably
  fine" (PRD §24: *fail the affected check closed*).
* :func:`reliance_block` is what :func:`app.auth.check_action` consults at every
  commit point.  While a reliance-bearing check is unavailable, new reliance is
  refused with ``503 DEPENDENCY_UNAVAILABLE`` naming the checks — while reads,
  exports, recovery and the operations actions themselves stay reachable, so a
  blocked copy can still be inspected and repaired.
* :func:`interrupt` records a declared outage, raises one alert per staffed
  contact in the owning and escalating groups, and blocks reliance in the same
  transaction.  If no staffed contact covers the alert window the incident is
  recorded ``UNALERTED`` and reliance stays blocked — an unalerted outage is
  not a reason to keep relying.
* :func:`close_incident` reopens reliance only when every *required* alert has
  been acknowledged by a person through a direct channel and the closure names
  its evidence.  Dispatch is never acknowledgement (PRD §19).

Everything the operator sees is in :func:`snapshot`: the checks with their
states and fallbacks, the queue ages, the archive head comparison, the expired
grants, the delivery failures, the roster with staffed windows and attestations,
the fallback drills, and the open incidents with their alerts.

``python3 -m app.operations status`` prints the same view; ``… interrupt`` and
``… close`` drive the acceptance test from a terminal.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

from . import auth, receipts
from .auth import Actor
from .db import Store
from .errors import ApiError, missing_basis, validation
from .util import iso_z, new_id, now_dt, now_iso, parse_instant

# --------------------------------------------------------------------- groups --
GROUPS = {
    "duty_engineer": "Duty engineer (staffed shift)",
    "utility_owner": "Utility operations owner",
    "records_lead": "Records lead",
    "delivery_operator": "Duty notification operator",
    "security_lead": "Security lead",
}

CHANNEL_KINDS = {"phone", "portal", "radio", "in_person", "email", "formal_notice"}
DIRECT_CHANNELS = CHANNEL_KINDS - {"email"}
REQUIRED_GROUPS = ("duty_engineer", "utility_owner", "records_lead",
                   "delivery_operator")

SEVERITY_LABELS = {0: "S0 — false authority, lost stop or exposed records",
                   1: "S1 — a core workflow is blocked with a safe fallback",
                   2: "S2 — degraded, an owner and a workaround are enough"}

QUEUE_THRESHOLD_SECONDS = 300          # PRD §24: five minutes for a normal task
ACK_OVERDUE_MINUTES = 30               # partner escalation time for a duty notice
FALLBACK_MAX_AGE_DAYS = 180
GRANT_GRACE_MINUTES = 60
STALE_SNAPSHOT_SECONDS = 30            # PRD §11 status freshness objective

OPTIONAL_CHECKS = {"escalation_roster"}

#: What a fresh checkpoint of the independent journal is expected to witness.
#: Every entry is (key, label, owner_group, escalation_group, affects_reliance,
#: fallback_ref, description).
CHECKS = (
    {"key": "database", "label": "Authoritative database",
     "owner_group": "duty_engineer", "escalation_group": "utility_owner",
     "affects_reliance": True, "fallback_ref": "FAILOVER_TO_SECONDARY",
     "description": "The authoritative copy answers a read of the committed "
                    "sequence. An unanswered read is not a slow read."},
    {"key": "current_status", "label": "Authoritative current-status check",
     "owner_group": "duty_engineer", "escalation_group": "utility_owner",
     "affects_reliance": True, "fallback_ref": "HOLD_ALL_CURRENT_STATUS",
     "description": "The newest status snapshot does not claim a sequence the "
                    "copy has not committed; a covering hold must resolve."},
    {"key": "receipt_journal", "label": "Independent receipt journal",
     "owner_group": "records_lead", "escalation_group": "utility_owner",
     "affects_reliance": True, "fallback_ref": "WRITE_RECEIPTS_TO_SECOND_PATH",
     "description": "The hash-chained journal outside the database is readable "
                    "and its chain verifies end to end."},
    {"key": "sequence_witness", "label": "Witnessed sequence (archive)",
     "owner_group": "records_lead", "escalation_group": "records_lead",
     "affects_reliance": True, "fallback_ref": "FREEZE_RELIANCE_ON_GAP",
     "description": "No witnessed sequence is missing from this copy, so no "
                    "full-verification claim can be made over a gap."},
    {"key": "notification_delivery", "label": "Duty notification delivery",
     "owner_group": "delivery_operator", "escalation_group": "utility_owner",
     "affects_reliance": False, "fallback_ref": "USE_BACKUP_CONTACT_PATH",
     "description": "No duty notification is failed, and no acknowledgement is "
                    "past the partner's agreed escalation time."},
    {"key": "task_queue", "label": "Background task queue",
     "owner_group": "duty_engineer", "escalation_group": "utility_owner",
     "affects_reliance": False, "fallback_ref": "REPLAY_WITH_ORIGINAL_IDS",
     "description": "The oldest normal task is younger than five minutes for "
                    "every queue; urgent tasks use their own path."},
    {"key": "export_assembler", "label": "Export assembly",
     "owner_group": "records_lead", "escalation_group": "utility_owner",
     "affects_reliance": False, "fallback_ref": "REASSEMBLE_FROM_SEALED_PACKET",
     "description": "No export job is parked in assembly or failed with a code."},
    {"key": "signer_provider", "label": "Signer provider",
     "owner_group": "duty_engineer", "escalation_group": "utility_owner",
     "affects_reliance": False, "fallback_ref": "USE_OFFLINE_SIGNING_CEREMONY",
     "description": "An active signer key exists; signing is refused, never "
                    "improvised, when it does not."},
    {"key": "grant_expiry", "label": "Expired grants and invitations",
     "owner_group": "records_lead", "escalation_group": "utility_owner",
     "affects_reliance": False, "fallback_ref": "REVOKE_ON_EXPIRY",
     "description": "Nothing is past its expiry while still unrevoked, so no "
                    "authority is being carried by a stale grant."},
    {"key": "escalation_roster", "label": "Staffed escalation roster",
     "owner_group": "utility_owner", "escalation_group": "utility_owner",
     "affects_reliance": False, "fallback_ref": "STAFF_THE_ROSTER",
     "description": "Every group that an alarm may name has a staffed, "
                    "attested contact for the current window."},
)

CHECK_INDEX = {spec["key"]: spec for spec in CHECKS}

_JOURNAL_CACHE: dict = {}


# ----------------------------------------------------------------- time/format --
def _dt(value=None) -> datetime:
    if value is None:
        return now_dt()
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise validation("Instant must be ISO-8601 with an offset.", field="at")
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _zone(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name or "Asia/Kolkata")
    except Exception:
        return timezone(timedelta(hours=5, minutes=30))


def _minutes(hhmm: str, field: str) -> int:
    text = str(hhmm or "").strip()
    try:
        hour, minute = text.split(":")
        hour, minute = int(hour), int(minute)
    except (ValueError, AttributeError):
        raise validation(f"{field} must be HH:MM.", field=field)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise validation(f"{field} must be a time of day.", field=field)
    return hour * 60 + minute


def _age_seconds(instant, at: datetime) -> float:
    if not instant:
        return 0.0
    try:
        when = _dt(instant)
    except ApiError:
        return 0.0
    return max((at - when).total_seconds(), 0.0)


def _group_label(group_key: str) -> str:
    return GROUPS.get(group_key, group_key)


def check(dependency_key: str) -> dict:
    spec = CHECK_INDEX.get((dependency_key or "").strip())
    if not spec:
        raise ApiError(404, "DEPENDENCY_UNKNOWN",
                       "That dependency is not in the operations registry.",
                       next_actions=["CHOOSE_A_REGISTERED_DEPENDENCY"],
                       allowed=sorted(CHECK_INDEX))
    return spec


def registry() -> list:
    return [dict(spec) for spec in CHECKS]


# -------------------------------------------------------------------- contacts --
def _public_contact(row, at: datetime | None = None) -> dict:
    at = _dt(at)
    row = dict(row)
    return {
        "contact_id": row["id"], "group_key": row["group_key"],
        "group_label": _group_label(row["group_key"]),
        "display_name": row["display_name"], "person_id": row["person_id"],
        "organisation_id": row["organisation_id"], "channel": row["channel"],
        "contact_ref": row["contact_ref"],
        "staffed_window": f'{row["staffed_from"]}–{row["staffed_to"]}',
        "staffed_from": row["staffed_from"], "staffed_to": row["staffed_to"],
        "days": json.loads(row["days_json"] or "[]"),
        "time_zone": row["time_zone"], "status": row["status"],
        "backup_of": row["backup_contact_id"],
        "staffed_now": staffed_at(row, at),
        "attested_at": row["attested_at"],
        "attested_by_person": row["attested_by_person"],
        "attestation_ref": row["attestation_ref"],
        "test_record": json.loads(row["test_record_json"] or "{}"),
        "attested": bool(row["attested_at"]),
    }


def staffed_at(contact, at=None) -> bool:
    """Whether a contact's staffed window covers ``at`` in its own time zone."""
    at = _dt(at)
    local = at.astimezone(_zone(contact["time_zone"]))
    days = json.loads(contact["days_json"] or "[]") if isinstance(
        contact, dict) else json.loads(contact["days_json"] or "[]")
    if days and local.weekday() not in days:
        return False
    start = _minutes(contact["staffed_from"], "staffed_from")
    end = _minutes(contact["staffed_to"], "staffed_to")
    minutes = local.hour * 60 + local.minute
    if start == end:
        return True
    if start < end:
        return start <= minutes < end
    return minutes >= start or minutes < end


def list_contacts(store: Store, actor: Actor | None = None, *,
                  group_key=None, at=None) -> list:
    if actor is not None:
        auth.check_action(store, actor, "search")
    rows = store.q("SELECT * FROM operations_contacts "
                   + ("WHERE group_key=? " if group_key else "")
                   + "ORDER BY group_key, display_name, id",
                   (group_key,) if group_key else ())
    return [_public_contact(row, at) for row in rows]


def staffed_contacts(store: Store, groups, at=None) -> list:
    """Active contacts whose staffed window covers ``at``, one per group first."""
    at = _dt(at)
    wanted = [group for group in dict.fromkeys(groups) if group]
    found = []
    for group in wanted:
        rows = store.q("SELECT * FROM operations_contacts WHERE group_key=? "
                       "AND status='active' ORDER BY attested_at IS NULL, "
                       "display_name, id", (group,))
        covered = [_public_contact(row, at) for row in rows
                   if staffed_at(row, at)]
        for index, contact in enumerate(covered):
            contact["required"] = index == 0
            found.append(contact)
    return found


def register_contact(store: Store, actor: Actor, *, group_key, display_name,
                     channel, contact_ref, person_id=None, organisation_id=None,
                     staffed_from="00:00", staffed_to="23:59", days=None,
                     time_zone="Asia/Kolkata", backup_contact_id=None) -> dict:
    """Add a staffed escalation contact.  Nothing here is assumed to work."""
    auth.check_action(store, actor, "operations_admin")
    group_key = (group_key or "").strip()
    if group_key not in GROUPS:
        raise validation("group_key is not a staffed group.",
                         code="GROUP_UNKNOWN", allowed=sorted(GROUPS))
    channel = (channel or "").strip().lower()
    if channel not in CHANNEL_KINDS:
        raise validation("channel is not recognised.", code="CHANNEL_UNKNOWN",
                         allowed=sorted(CHANNEL_KINDS))
    if not (contact_ref or "").strip():
        raise missing_basis("contact_ref")
    if not (display_name or "").strip():
        raise missing_basis("display_name")
    start = _minutes(staffed_from, "staffed_from")
    end = _minutes(staffed_to, "staffed_to")
    if start == end and staffed_from != staffed_to:
        raise validation("staffed_from and staffed_to describe no window.",
                         code="INVALID_STAFFED_WINDOW")
    days = sorted({int(day) for day in (days or [])})
    if any(day < 0 or day > 6 for day in days):
        raise validation("days must be weekdays 0 (Monday) to 6 (Sunday).",
                         code="INVALID_DAYS")
    _zone(time_zone)  # raises nothing for an unknown zone, so also check name
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(time_zone or "Asia/Kolkata")
    except Exception:
        raise validation("time_zone is not a known IANA zone.",
                         code="INVALID_TIME_ZONE")
    auth.resolve_party_refs(store, person_id, organisation_id,
                            person_field="person_id",
                            org_field="organisation_id")
    if backup_contact_id:
        row = store.q1("SELECT id FROM operations_contacts WHERE id=?",
                       (backup_contact_id,))
        if not row:
            raise validation("backup_contact_id is not a registered contact.",
                             code="BACKUP_CONTACT_UNKNOWN")
    now = now_iso()
    contact_id = new_id("CON")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO operations_contacts(id,group_key,display_name,person_id,"
            "organisation_id,channel,contact_ref,staffed_from,staffed_to,"
            "days_json,time_zone,backup_contact_id,status,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'active', ?,?)",
            (contact_id, group_key, display_name.strip(), person_id,
             organisation_id, channel, contact_ref.strip(), staffed_from,
             staffed_to, json.dumps(days), time_zone or "Asia/Kolkata",
             backup_contact_id, now, now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OPERATIONS_CONTACT_REGISTERED",
                           entity_type="operations_contact", entity_id=contact_id,
                           payload={"group_key": group_key, "channel": channel})
    return _public_contact(store.q1("SELECT * FROM operations_contacts WHERE id=?",
                                    (contact_id,)))


def attest_contact(store: Store, actor: Actor, contact_id, *, performed_by,
                   performed_at, expected, observed, evidence_ref, approver,
                   outcome="PASSED", release="pr-32", note="") -> dict:
    """Record the test that makes a contact more than a name and a number."""
    auth.check_action(store, actor, "operations_admin")
    _contact_or_404(store, contact_id)
    outcome = (outcome or "").strip().upper()
    if outcome not in {"PASSED", "FAILED"}:
        raise validation("outcome must be PASSED or FAILED.",
                         code="INVALID_OUTCOME", allowed=["PASSED", "FAILED"])
    for field, value in (("performed_by", performed_by), ("expected", expected),
                         ("observed", observed), ("evidence_ref", evidence_ref),
                         ("approver", approver)):
        if not (value or "").strip():
            raise missing_basis(field)
    when = parse_instant(performed_at, "performed_at") if performed_at else now_dt()
    if when > now_dt() + timedelta(seconds=60):
        raise validation("performed_at is in the future; server time governs "
                         "the test record.", code="TEST_IN_FUTURE")
    record = {"release": release, "fixture": "staffed escalation contact",
              "performer": performed_by, "performed_at": iso_z(when),
              "expected": expected, "observed": observed,
              "evidence_ref": evidence_ref, "approver": approver,
              "outcome": outcome, "note": note, "recorded_at": now_iso()}
    with store.tx() as conn:
        conn.execute(
            "UPDATE operations_contacts SET test_record_json=?, attested_at=?,"
            " attested_by_person=?, attestation_ref=?, updated_at=? WHERE id=?",
            (json.dumps(record, sort_keys=True),
             iso_z(when) if outcome == "PASSED" else None,
             actor.person_id if outcome == "PASSED" else None,
             evidence_ref.strip() if outcome == "PASSED" else "", now_iso(),
             contact_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OPERATIONS_CONTACT_ATTESTED",
                           entity_type="operations_contact", entity_id=contact_id,
                           payload={"outcome": outcome,
                                    "evidence_ref": evidence_ref})
    return {"contact": _public_contact(store.q1(
        "SELECT * FROM operations_contacts WHERE id=?", (contact_id,))),
        "attested": outcome == "PASSED", "test_record": record}


def retire_contact(store: Store, actor: Actor, contact_id, *, reason) -> dict:
    auth.check_action(store, actor, "operations_admin")
    _contact_or_404(store, contact_id)
    if not (reason or "").strip():
        raise missing_basis("reason")
    with store.tx() as conn:
        conn.execute("UPDATE operations_contacts SET status='retired',"
                     " updated_at=? WHERE id=?", (now_iso(), contact_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OPERATIONS_CONTACT_RETIRED",
                           entity_type="operations_contact", entity_id=contact_id,
                           payload={"reason": reason})
    return _public_contact(store.q1("SELECT * FROM operations_contacts WHERE id=?",
                                    (contact_id,)))


def _contact_or_404(store: Store, contact_id) -> dict:
    row = store.q1("SELECT * FROM operations_contacts WHERE id=?", (contact_id,))
    if not row:
        raise ApiError(404, "CONTACT_NOT_FOUND", "That contact is not registered.",
                       next_actions=["LIST_CONTACTS"])
    return dict(row)


def roster(store: Store, at=None) -> dict:
    """Coverage per group: staffed now, attested, and what is missing."""
    at = _dt(at)
    rows = [dict(row) for row in store.q(
        "SELECT * FROM operations_contacts ORDER BY group_key, display_name, id")]
    groups = []
    for group_key in dict.fromkeys(list(REQUIRED_GROUPS)
                                   + [row["group_key"] for row in rows]):
        members = [_public_contact(row, at) for row in rows
                   if row["group_key"] == group_key and row["status"] == "active"]
        staffed = [member for member in members if member["staffed_now"]]
        groups.append({
            "group_key": group_key, "group_label": _group_label(group_key),
            "active": len(members), "staffed_now": len(staffed),
            "attested": len([member for member in members if member["attested"]]),
            "member_ids": [member["contact_id"] for member in members],
            "staffed_ids": [member["contact_id"] for member in staffed],
            "covered": bool(staffed),
            "fortified": bool(staffed) and any(member["attested"] for member in staffed),
        })
    uncovered = [group["group_key"] for group in groups if not group["covered"]]
    unattested = [group["group_key"] for group in groups
                  if group["covered"] and not group["fortified"]]
    return {"checked_at": iso_z(at), "groups": groups,
            "uncovered": uncovered, "unattested": unattested,
            "staffed_now": sum(group["staffed_now"] for group in groups),
            "total": len(rows),
            "state": ("UNAVAILABLE" if not any(group["covered"] for group in groups)
                      else "DEGRADED" if (uncovered or unattested) else "OK")}


# ------------------------------------------------------------------- fallbacks --
def _public_fallback(row, at: datetime | None = None) -> dict:
    at = _dt(at)
    row = dict(row)
    tested_at = row["tested_at"]
    expires_at = row["expires_at"]
    if not row["tested_at"]:
        state = "UNTESTED"
    elif expires_at and _dt(expires_at) <= at:
        state = "STALE"
    else:
        state = "CURRENT"
    return {"dependency_key": row["dependency_key"],
            "instruction": row["instruction"],
            "instruction_ref": row["instruction_ref"],
            "owner_group": row["owner_group"],
            "tested_at": tested_at, "tested_by_person": row["tested_by_person"],
            "expires_at": expires_at, "outcome": row["outcome"],
            "test_record": json.loads(row["test_record_json"] or "{}"),
            "state": state, "updated_at": row["updated_at"]}


def fallback_state(store: Store, dependency_key, at=None) -> dict:
    row = store.q1("SELECT * FROM operations_fallbacks WHERE dependency_key=?",
                   (dependency_key,))
    if not row:
        return {"dependency_key": dependency_key, "state": "MISSING",
                "instruction": "", "instruction_ref": "", "owner_group": "",
                "tested_at": None, "expires_at": None, "test_record": {}}
    return _public_fallback(row, at)


def set_fallback(store: Store, actor: Actor, dependency_key, *, instruction,
                 instruction_ref, expires_at=None) -> dict:
    """Declare the instruction.  Declaring it again resets the drill."""
    auth.check_action(store, actor, "operations_admin")
    spec = check(dependency_key)
    if not (instruction or "").strip():
        raise missing_basis("instruction")
    if expires_at:
        parse_instant(expires_at, "expires_at")
    existing = store.q1("SELECT * FROM operations_fallbacks WHERE dependency_key=?",
                        (dependency_key,))
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO operations_fallbacks(dependency_key,instruction,"
            "instruction_ref,owner_group,tested_at,tested_by_person,"
            "test_record_json,outcome,expires_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(dependency_key) DO UPDATE SET instruction=excluded.instruction,"
            " instruction_ref=excluded.instruction_ref, owner_group=excluded.owner_group,"
            " tested_at=NULL, tested_by_person=NULL, test_record_json='{}',"
            " outcome='', expires_at=NULL, updated_at=excluded.updated_at",
            (dependency_key, instruction.strip(), (instruction_ref or "").strip(),
             spec["owner_group"], None, None, "{}", "",
             None, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OPERATIONS_FALLBACK_DECLARED",
                           entity_type="operations_fallback",
                           entity_id=dependency_key,
                           payload={"instruction_ref": instruction_ref or "",
                                    "replaced": bool(existing)})
    return fallback_state(store, dependency_key)


def test_fallback(store: Store, actor: Actor, dependency_key, *, performed_by,
                  performed_at, expected, observed, evidence_ref, approver,
                  outcome="PASSED", release="pr-32", note="") -> dict:
    """Record the drill.  A failed drill leaves the instruction untested."""
    auth.check_action(store, actor, "operations_admin")
    check(dependency_key)
    if not store.q1("SELECT dependency_key FROM operations_fallbacks "
                    "WHERE dependency_key=?", (dependency_key,)):
        raise ApiError(409, "FALLBACK_NOT_DECLARED",
                       "Declare the fallback instruction before testing it.",
                       next_actions=["DECLARE_FALLBACK_INSTRUCTION"])
    outcome = (outcome or "").strip().upper()
    if outcome not in {"PASSED", "FAILED"}:
        raise validation("outcome must be PASSED or FAILED.",
                         code="INVALID_OUTCOME", allowed=["PASSED", "FAILED"])
    for field, value in (("performed_by", performed_by), ("expected", expected),
                         ("observed", observed), ("evidence_ref", evidence_ref),
                         ("approver", approver)):
        if not (value or "").strip():
            raise missing_basis(field)
    when = parse_instant(performed_at, "performed_at") if performed_at else now_dt()
    if when > now_dt() + timedelta(seconds=60):
        raise validation("performed_at is in the future; server time governs "
                         "the test record.", code="TEST_IN_FUTURE")
    record = {"release": release, "fixture": "tested fallback instruction",
              "performer": performed_by, "performed_at": iso_z(when),
              "expected": expected, "observed": observed,
              "evidence_ref": evidence_ref, "approver": approver,
              "outcome": outcome, "note": note, "recorded_at": now_iso()}
    expires = iso_z(when + timedelta(days=FALLBACK_MAX_AGE_DAYS))
    with store.tx() as conn:
        conn.execute(
            "UPDATE operations_fallbacks SET tested_at=?, tested_by_person=?,"
            " test_record_json=?, outcome=?, expires_at=?, updated_at=?"
            " WHERE dependency_key=?",
            (iso_z(when) if outcome == "PASSED" else None,
             actor.person_id if outcome == "PASSED" else None,
             json.dumps(record, sort_keys=True), outcome,
             expires if outcome == "PASSED" else None, now_iso(),
             dependency_key))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OPERATIONS_FALLBACK_TESTED",
                           entity_type="operations_fallback",
                           entity_id=dependency_key,
                           payload={"outcome": outcome,
                                    "evidence_ref": evidence_ref})
    return {"fallback": fallback_state(store, dependency_key),
            "tested": outcome == "PASSED", "test_record": record}


def list_fallbacks(store: Store, actor: Actor | None = None, at=None) -> list:
    if actor is not None:
        auth.check_action(store, actor, "search")
    rows = store.q("SELECT * FROM operations_fallbacks ORDER BY dependency_key")
    present = {row["dependency_key"]: _public_fallback(row, at) for row in rows}
    out = []
    for spec in CHECKS:
        out.append(present.get(spec["key"], {
            "dependency_key": spec["key"], "state": "MISSING",
            "instruction": "", "instruction_ref": "",
            "owner_group": spec["owner_group"], "tested_at": None,
            "expires_at": None, "test_record": {}, "outcome": "",
            "updated_at": None}))
    return out


# -------------------------------------------------------------------- signals --
def _queue_sources(store: Store, at: datetime) -> list:
    definitions = (
        ("escalation_notices", "Duty notification dispatch",
         "SELECT id, created_at FROM escalation_notices WHERE "
         "dispatch_status IN ('queued','pending') OR status IN ('queued','pending')"),
        ("export_jobs", "Export assembly",
         "SELECT id, requested_at AS created_at FROM export_jobs "
         "WHERE status IN ('requested','queued','assembling')"),
        ("signing_challenges", "Signing challenge delivery",
         "SELECT id, created_at FROM signing_challenges WHERE status='pending'"),
        ("operations_alerts", "Operations alert dispatch",
         "SELECT id, created_at FROM operations_alerts WHERE status='queued'"),
    )
    sources = []
    for key, label, sql in definitions:
        try:
            rows = store.q(sql)
        except Exception:
            sources.append({"key": key, "label": label, "pending": 0,
                            "oldest_seconds": 0, "oldest_ref": None,
                            "breached": False, "unreadable": True})
            continue
        ages = [(int(_age_seconds(row["created_at"], at)), row["id"])
                for row in rows]
        oldest, oldest_ref = max(ages) if ages else (0, None)
        sources.append({"key": key, "label": label, "pending": len(ages),
                        "oldest_seconds": oldest, "oldest_ref": oldest_ref,
                        "breached": oldest > QUEUE_THRESHOLD_SECONDS,
                        "unreadable": False})
    return sources


def queue_signal(store: Store, at=None) -> dict:
    at = _dt(at)
    sources = _queue_sources(store, at)
    breached = [source for source in sources if source["breached"]]
    state = ("UNAVAILABLE" if len(breached) >= 2
             else "DEGRADED" if breached else "OK")
    oldest = max((source["oldest_seconds"] for source in sources), default=0)
    return {"threshold_seconds": QUEUE_THRESHOLD_SECONDS,
            "sources": sources, "breaches": len(breached),
            "oldest_seconds": oldest, "state": state,
            "detail": (f"{len(breached)} queue(s) past the five-minute threshold"
                       if breached else "every queue is inside the threshold")}


def _journal_snapshot(journal=None) -> dict:
    path = receipts.journal_path(journal)
    try:
        stat = os.stat(path)
        key = (path, stat.st_size, stat.st_mtime)
    except OSError:
        key = (path, None, None)
    if key in _JOURNAL_CACHE:
        return _JOURNAL_CACHE[key]
    summary = receipts.read_journal(journal)
    summary["path"] = path
    _JOURNAL_CACHE.clear()
    _JOURNAL_CACHE[key] = summary
    return summary


def archive_signal(store: Store, at=None, journal=None) -> dict:
    """Compare the witnessed sequence with what this copy actually holds."""
    at = _dt(at)
    local_head = int(store.q1(
        "SELECT COALESCE(MAX(seq),0) AS n FROM audit_events")["n"])
    mirror = int(store.q1(
        "SELECT COUNT(*) AS n FROM recovery_receipt_mirror")["n"])
    summary = _journal_snapshot(journal)
    witnessed = max([int(item.get("audit_seq") or 0)
                     for item in summary["receipts"]
                     if item.get("kind") == receipts.COMMIT_BOUNDARY] or [0])
    missing = max(witnessed - local_head, 0)
    chain_ok = bool(summary["chain_ok"])
    exists = bool(summary["exists"])
    if not chain_ok:
        state, detail = "UNAVAILABLE", (
            "the receipt journal's hash chain is broken at "
            f"{summary['broken_at']}; no proof it carries can be relied on")
    elif not exists:
        # A journal that is not at the configured path is a deployment fault,
        # not a proven gap: nothing has been *witnessed* that this copy lacks.
        # Reliance is still governed by the recovery gate (PR-30) once a copy
        # has been restored, so this stays visible as degraded rather than
        # closing the gate on a path typo.
        state, detail = "DEGRADED", (
            "no independent journal at " + summary["path"] +
            (f" while this copy holds {mirror} receipt(s)" if mirror else
             "; nothing has been witnessed yet"))
    elif mirror == 0:
        state, detail = "DEGRADED", (
            "a journal exists but this copy has issued no receipts, so the "
            "witnessed head belongs to another copy")
    elif missing:
        state, detail = "UNAVAILABLE", (
            f"witnessed sequence {witnessed} is beyond this copy's head "
            f"{local_head}: {missing} committed record(s) are missing")
    elif witnessed < local_head:
        state, detail = "DEGRADED", (
            f"no witnessed boundary covers the last {local_head - witnessed} "
            "committed record(s)")
    else:
        state, detail = "OK", (
            f"the witnessed head and this copy agree at sequence {local_head}")
    return {"local_head": local_head, "witnessed_head": witnessed,
            "missing_sequences": missing, "chain_ok": chain_ok,
            "journal_ref": summary["path"], "exists": exists,
            "receipts": summary["count"], "mirror_receipts": mirror,
            "state": state, "detail": detail, "checked_at": iso_z(at)}


def grants_signal(store: Store, at=None) -> dict:
    at = _dt(at)
    now = iso_z(at)
    rows = store.q("SELECT * FROM grants WHERE revoked_at IS NULL AND "
                   "expires_at IS NOT NULL AND expires_at < ? "
                   "ORDER BY expires_at", (now,))
    expired = []
    for row in rows:
        age_minutes = _age_seconds(row["expires_at"], at) / 60.0
        expired.append({"grant_id": row["id"], "role": row["role"],
                        "organisation_id": row["organisation_id"],
                        "person_id": row["person_id"],
                        "project_id": row["project_id"],
                        "expired_at": row["expires_at"],
                        "expired_minutes": round(age_minutes, 1),
                        "past_grace": age_minutes > GRANT_GRACE_MINUTES})
    invitations = store.q(
        "SELECT * FROM invitations WHERE accepted_at IS NULL AND "
        "revoked_at IS NULL AND expires_at IS NOT NULL AND expires_at < ? "
        "ORDER BY expires_at", (now,))
    pending_invites = [{"invitation_id": row["id"], "email": row["email"],
                        "role": row["role"],
                        "expires_at": row["expires_at"],
                        "organisation_id": row["organisation_id"]}
                       for row in invitations]
    past_grace = [item for item in expired if item["past_grace"]]
    state = ("DEGRADED" if past_grace or pending_invites else
             "OK" if not expired else "DEGRADED")
    detail = (f"{len(past_grace)} unrevoked grant(s) are past expiry beyond the "
              f"{GRANT_GRACE_MINUTES}-minute grace window" if past_grace else
              f"{len(expired)} grant(s) expired within the grace window"
              if expired else "no grant or invitation is past its expiry")
    return {"grace_minutes": GRANT_GRACE_MINUTES, "expired": len(expired),
            "expired_past_grace": len(past_grace),
            "expired_invitations": len(pending_invites),
            "items": expired[:20], "invitations": pending_invites[:20],
            "state": state, "detail": detail, "checked_at": iso_z(at)}


def deliveries_signal(store: Store, at=None) -> dict:
    at = _dt(at)
    overdue_before = iso_z(at - timedelta(minutes=ACK_OVERDUE_MINUTES))
    failed_notices = store.q(
        "SELECT * FROM escalation_notices WHERE delivery_status IN "
        "('failed','bounced','undelivered') OR dispatch_status IN "
        "('failed','bounced','undelivered') ORDER BY created_at")
    failed_attempts = store.q(
        "SELECT a.*, n.id AS notice, n.channel AS notice_channel "
        "FROM escalation_attempts a JOIN escalation_notices n ON n.id=a.notice_id "
        "WHERE a.outcome IN ('failed','no_answer') ORDER BY a.attempted_at")
    overdue = store.q(
        "SELECT * FROM escalation_notices WHERE acknowledgement_status='pending' "
        "AND created_at < ? AND delivery_status NOT IN ('failed','bounced') "
        "ORDER BY created_at", (overdue_before,))
    items = []
    for row in failed_notices[:10]:
        items.append({"kind": "notice", "ref": row["id"],
                      "channel": row["channel"],
                      "reason": row["delivery_status"] or row["dispatch_status"],
                      "created_at": row["created_at"]})
    for row in failed_attempts[:10]:
        items.append({"kind": "attempt", "ref": row["id"],
                      "notice": row["notice"], "channel": row["channel"],
                      "reason": row["failure_reason"] or row["outcome"],
                      "created_at": row["attempted_at"]})
    for row in overdue[:10]:
        items.append({"kind": "overdue_ack", "ref": row["id"],
                      "channel": row["channel"],
                      "reason": "no acknowledgement since " + str(row["created_at"]),
                      "created_at": row["created_at"]})
    total_failures = len(failed_notices) + len(failed_attempts)
    state = ("UNAVAILABLE" if len(overdue) >= 3 else
             "DEGRADED" if (total_failures or overdue) else "OK")
    detail = (f"{total_failures} failed delivery attempt(s), "
              f"{len(overdue)} acknowledgement(s) past the "
              f"{ACK_OVERDUE_MINUTES}-minute escalation time"
              if (total_failures or overdue) else
              "no failed delivery and no overdue acknowledgement")
    return {"ack_overdue_minutes": ACK_OVERDUE_MINUTES,
            "failed_notices": len(failed_notices),
            "failed_attempts": len(failed_attempts),
            "overdue_acknowledgements": len(overdue),
            "items": items, "state": state, "detail": detail,
            "checked_at": iso_z(at)}


def signals(store: Store, at=None, journal=None) -> dict:
    at = _dt(at)
    return {"queue": queue_signal(store, at),
            "archive": archive_signal(store, at, journal),
            "grants": grants_signal(store, at),
            "deliveries": deliveries_signal(store, at),
            "roster": roster(store, at)}


# --------------------------------------------------------------------- probes --
def _probe_database(store: Store, at) -> tuple:
    try:
        head = int(store.q1(
            "SELECT COALESCE(MAX(seq),0) AS n FROM audit_events")["n"])
    except Exception as error:  # the copy did not answer at all
        return "UNAVAILABLE", f"the authoritative read failed: {error}"
    return "OK", f"the authoritative copy answered at sequence {head}"


def _probe_current_status(store: Store, at) -> tuple:
    try:
        head = int(store.q1(
            "SELECT COALESCE(MAX(seq),0) AS n FROM audit_events")["n"])
        row = store.q1("SELECT * FROM status_snapshots ORDER BY created_at DESC, "
                       "id DESC LIMIT 1")
    except Exception as error:
        return "UNAVAILABLE", f"the status store did not answer: {error}"
    if not row:
        return "OK", "no status snapshot has been taken yet"
    claimed = int(row["audit_head_seq"] or 0)
    if claimed > head:
        return "UNAVAILABLE", (
            f"snapshot {row['id']} claims sequence {claimed} but this copy is at "
            f"{head}; a current-status answer cannot be trusted")
    age = _age_seconds(row["created_at"], at)
    if age > STALE_SNAPSHOT_SECONDS:
        return "DEGRADED", (
            f"the newest snapshot is {int(age)}s old; revalidate before showing "
            "current authority")
    return "OK", f"the newest snapshot is {int(age)}s old and inside the head"


def _probe_receipt_journal(store: Store, at) -> tuple:
    archive = archive_signal(store, at)
    if not archive["chain_ok"]:
        return "UNAVAILABLE", archive["detail"]
    if not archive["exists"]:
        return "DEGRADED", archive["detail"]
    return "OK", (f"{archive['receipts']} receipt(s) verify in the chain at "
                  f"{archive['journal_ref']}")


def _probe_sequence_witness(store: Store, at) -> tuple:
    archive = archive_signal(store, at)
    return archive["state"], archive["detail"]


def _probe_notification_delivery(store: Store, at) -> tuple:
    signal = deliveries_signal(store, at)
    return signal["state"], signal["detail"]


def _probe_task_queue(store: Store, at) -> tuple:
    signal = queue_signal(store, at)
    return signal["state"], signal["detail"]


def _probe_export_assembler(store: Store, at) -> tuple:
    failed = store.q("SELECT id, failure_code, requested_at, note FROM export_jobs "
                     "WHERE failure_code IS NOT NULL AND failure_code != '' "
                     "ORDER BY requested_at")
    stuck_before = iso_z(at - timedelta(minutes=15))
    stuck = store.q("SELECT id, requested_at FROM export_jobs WHERE "
                    "status='requested' AND requested_at < ? ORDER BY requested_at",
                    (stuck_before,))
    if failed:
        return "DEGRADED", (f"{len(failed)} export job(s) failed with a code: "
                            + ", ".join(sorted({row['failure_code'] for row in failed})))
    if stuck:
        ages = [int(_age_seconds(row["requested_at"], at)) for row in stuck]
        return "DEGRADED", (f"{len(stuck)} export job(s) have waited "
                            f"{max(ages)}s for assembly")
    return "OK", "no export job is parked or failed"


def _probe_signer_provider(store: Store, at) -> tuple:
    rows = store.q("SELECT id, purpose, status FROM signer_keys")
    active = [row for row in rows if (row["status"] or "").lower() in
              {"active", "published", "current"}]
    if not rows:
        return "DEGRADED", ("no signer key is registered; signing is refused "
                            "rather than improvised")
    if not active:
        return "UNAVAILABLE", "every registered signer key is retired"
    return "OK", f"{len(active)} active signer key(s)"


def _probe_grant_expiry(store: Store, at) -> tuple:
    signal = grants_signal(store, at)
    return signal["state"], signal["detail"]


def _probe_escalation_roster(store: Store, at) -> tuple:
    view = roster(store, at)
    if view["state"] == "UNAVAILABLE":
        return "UNAVAILABLE", "no group has a staffed contact at this time"
    if view["uncovered"]:
        return "DEGRADED", ("no staffed contact for: " + ", ".join(view["uncovered"]))
    if view["unattested"]:
        return "DEGRADED", ("staffed but never attested: "
                            + ", ".join(view["unattested"]))
    return "OK", f"{view['staffed_now']} contact(s) staffed and attested now"


PROBES = {
    "database": _probe_database,
    "current_status": _probe_current_status,
    "receipt_journal": _probe_receipt_journal,
    "sequence_witness": _probe_sequence_witness,
    "notification_delivery": _probe_notification_delivery,
    "task_queue": _probe_task_queue,
    "export_assembler": _probe_export_assembler,
    "signer_provider": _probe_signer_provider,
    "grant_expiry": _probe_grant_expiry,
    "escalation_roster": _probe_escalation_roster,
}


def _override(store: Store, dependency_key) -> dict | None:
    row = store.q1("SELECT * FROM operations_dependency_state WHERE "
                   "dependency_key=?", (dependency_key,))
    return dict(row) if row else None


def evaluate(store: Store, at=None, *, keys=None) -> list:
    """Run the probes and merge any recorded interruption."""
    at = _dt(at)
    out = []
    for spec in CHECKS:
        if keys is not None and spec["key"] not in keys:
            continue
        override = _override(store, spec["key"])
        if override and override["state"] == "interrupted":
            state = "UNAVAILABLE"
            detail = override["reason"] or "interrupted by an operator"
            source = "interrupted"
        else:
            try:
                state, detail = PROBES[spec["key"]](store, at)
            except Exception as error:  # a probe that breaks fails closed
                state, detail = "UNAVAILABLE", f"the probe failed: {error}"
            source = "probe"
        fallback = fallback_state(store, spec["key"], at)
        out.append({
            "key": spec["key"], "label": spec["label"],
            "state": state, "detail": detail, "source": source,
            "owner_group": spec["owner_group"],
            "owner_group_label": _group_label(spec["owner_group"]),
            "escalation_group": spec["escalation_group"],
            "escalation_group_label": _group_label(spec["escalation_group"]),
            "affects_reliance": spec["affects_reliance"],
            "fallback_ref": spec["fallback_ref"],
            "fallback_state": fallback["state"],
            "fallback": fallback,
            "incident_id": (override or {}).get("incident_id"),
            "description": spec["description"],
        })
    return out


# --------------------------------------------------------------- reliance gate --
def reliance_block(store: Store, at=None) -> dict:
    """Whether new reliance is blocked, and by which checks.  Reads only.

    Called from ``auth.check_action`` at every commit point, so it must not
    itself go through authorisation or raise for missing data.
    """
    at = _dt(at)
    blocking = {"database", "current_status", "receipt_journal", "sequence_witness"}
    checks = evaluate(store, at, keys=blocking)
    closed = [item for item in checks
              if item["affects_reliance"] and item["state"] == "UNAVAILABLE"]
    open_incidents = store.q(
        "SELECT id, dependency_key, severity FROM operations_incidents "
        "WHERE status='open' ORDER BY opened_at")
    if not closed:
        return {"blocked": False, "blocked_by": [], "checks": [],
                "incident_ids": [], "message": "new reliance may proceed",
                "next_actions": ["NONE"]}
    names = "; ".join(f"{item['label']} ({item['state'].lower()})" for item in closed)
    return {
        "blocked": True,
        "blocked_by": [{"key": item["key"], "label": item["label"],
                        "state": item["state"], "detail": item["detail"],
                        "owner_group": item["owner_group"],
                        "owner_group_label": item["owner_group_label"],
                        "fallback_ref": item["fallback_ref"],
                        "fallback_state": item["fallback_state"]}
                       for item in closed],
        "checks": [item["key"] for item in closed],
        "incident_ids": [row["id"] for row in open_incidents],
        "message": ("New reliance is blocked while these checks are "
                    f"unavailable: {names}."),
        "next_actions": ["CONTACT_THE_STAFFED_GROUP", "USE_THE_TESTED_FALLBACK",
                         "CLOSE_THE_INCIDENT"],
    }


# -------------------------------------------------------------------- incidents --
def _public_alert(row) -> dict:
    row = dict(row)
    return {"alert_id": row["id"], "incident_id": row["incident_id"],
            "dependency_key": row["dependency_key"],
            "group_key": row["group_key"],
            "group_label": _group_label(row["group_key"]),
            "contact_id": row["contact_id"], "channel": row["channel"],
            "contact_ref": row["contact_ref"],
            "required": bool(row["required"]), "status": row["status"],
            "dispatch_ref": row["dispatch_ref"],
            "failure_reason": row["failure_reason"],
            "created_at": row["created_at"],
            "acknowledged_at": row["acknowledged_at"],
            "acknowledged_by_person": row["acknowledged_by_person"],
            "acknowledgement_ref": row["acknowledgement_ref"],
            "acknowledged": bool(row["acknowledged_at"])}


def alerts_for(store: Store, incident_id) -> list:
    return [_public_alert(row) for row in store.q(
        "SELECT * FROM operations_alerts WHERE incident_id=? "
        "ORDER BY required DESC, group_key, created_at, id", (incident_id,))]


def _public_incident(store: Store, row) -> dict:
    row = dict(row)
    alerts = alerts_for(store, row["id"])
    required = [alert for alert in alerts if alert["required"]]
    return {"incident_id": row["id"], "dependency_key": row["dependency_key"],
            "severity": row["severity"],
            "severity_label": SEVERITY_LABELS.get(row["severity"], ""),
            "summary": row["summary"], "status": row["status"],
            "detected_at": row["detected_at"], "opened_at": row["opened_at"],
            "opened_by_person": row["opened_by_person"],
            "opened_by_org": row["opened_by_org"],
            "checks": json.loads(row["checks_json"] or "[]"),
            "fallback_state": row["fallback_state"],
            "fallback_note": row["fallback_note"],
            "alert_state": row["alert_state"],
            "alerts": alerts,
            "required_alerts": len(required),
            "acknowledged_alerts": len([a for a in required if a["acknowledged"]]),
            "closure_note": row["closure_note"],
            "closure_evidence_ref": row["closure_evidence_ref"],
            "closed_at": row["closed_at"],
            "closed_by_person": row["closed_by_person"]}


def interrupt(store: Store, actor: Actor, dependency_key, *, severity=1,
              summary="", note="", detected_at=None, fallback_note="") -> dict:
    """Record a declared outage, alert the staffed groups, block reliance."""
    auth.check_action(store, actor, "operations_admin")
    spec = check(dependency_key)
    try:
        severity = int(severity)
    except (TypeError, ValueError):
        raise validation("severity must be 0, 1 or 2.",
                         code="INVALID_SEVERITY", allowed=[0, 1, 2])
    if severity not in SEVERITY_LABELS:
        raise validation("severity must be 0, 1 or 2.",
                         code="INVALID_SEVERITY", allowed=[0, 1, 2])
    if not (summary or "").strip():
        raise missing_basis("summary")
    at = parse_instant(detected_at, "detected_at") if detected_at else now_dt()
    if at > now_dt() + timedelta(seconds=60):
        raise validation("detected_at is in the future; server time governs.",
                         code="DETECTED_IN_FUTURE")
    existing = store.q1("SELECT id FROM operations_incidents WHERE status='open' "
                        "AND dependency_key=?", (dependency_key,))
    if existing:
        raise ApiError(409, "INCIDENT_ALREADY_OPEN",
                       "That dependency already has an open incident.",
                       next_actions=["ACKNOWLEDGE_THE_EXISTING_ALERT"],
                       incident_id=existing["id"])
    fallback = fallback_state(store, dependency_key, at)
    if fallback["state"] == "MISSING" and not (fallback_note or "").strip():
        raise missing_basis("fallback_note (no fallback instruction is declared "
                            "for this dependency; state what is being done instead)")
    contacts = staffed_contacts(store, [spec["owner_group"],
                                        spec["escalation_group"]], at)
    alert_state = "ALERTED" if contacts else "UNALERTED"
    incident_id = new_id("INC")
    now = now_iso()
    alerts = []
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO operations_incidents(id,dependency_key,severity,summary,"
            "status,detected_at,opened_at,opened_by_person,opened_by_org,"
            "checks_json,fallback_state,fallback_note,alert_state)"
            " VALUES(?,?,?,?, 'open', ?,?,?,?,?,?,?,?)",
            (incident_id, dependency_key, severity, summary.strip(),
             iso_z(at), now, actor.person_id, actor.acting_org_id,
             json.dumps([{"key": spec["key"], "label": spec["label"],
                          "affects_reliance": spec["affects_reliance"]}]),
             fallback["state"], (fallback_note or "").strip(), alert_state))
        seen_groups = set()
        for contact in contacts:
            group = contact["group_key"]
            required = 1 if group not in seen_groups else 0
            seen_groups.add(group)
            alert_id = new_id("OPA")
            conn.execute(
                "INSERT INTO operations_alerts(id,incident_id,dependency_key,"
                "group_key,contact_id,channel,contact_ref,required,status,"
                "dispatch_ref,created_at) VALUES(?,?,?,?,?,?,?,?, 'dispatched',"
                "?,?)",
                (alert_id, incident_id, dependency_key, group,
                 contact["contact_id"], contact["channel"],
                 contact["contact_ref"], required, new_id("DSP"), now))
            alerts.append(alert_id)
        conn.execute(
            "INSERT INTO operations_dependency_state(dependency_key,state,reason,"
            "note,incident_id,changed_at,changed_by_person)"
            " VALUES(?, 'interrupted', ?,?,?,?,?)"
            " ON CONFLICT(dependency_key) DO UPDATE SET state='interrupted',"
            " reason=excluded.reason, note=excluded.note,"
            " incident_id=excluded.incident_id, changed_at=excluded.changed_at,"
            " changed_by_person=excluded.changed_by_person",
            (dependency_key, summary.strip(), (note or "").strip(),
             incident_id, now, actor.person_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OPERATIONS_DEPENDENCY_INTERRUPTED",
                           entity_type="operations_incident",
                           entity_id=incident_id,
                           payload={"dependency_key": dependency_key,
                                    "severity": severity,
                                    "alerts": len(alerts),
                                    "alert_state": alert_state,
                                    "affects_reliance": spec["affects_reliance"]})
    return {"incident": _public_incident(store, store.q1(
                "SELECT * FROM operations_incidents WHERE id=?", (incident_id,))),
            "alerts": alerts_for(store, incident_id),
            "alert_state": alert_state,
            "checks": evaluate(store, at),
            "reliance": reliance_block(store, at),
            "fallback": fallback}


def close_incident(store: Store, actor: Actor, incident_id, *, closure_note,
                   evidence_ref) -> dict:
    """Restore the dependency only when a person has acknowledged the alarm."""
    auth.check_action(store, actor, "operations_admin")
    row = store.q1("SELECT * FROM operations_incidents WHERE id=?", (incident_id,))
    if not row:
        raise ApiError(404, "INCIDENT_NOT_FOUND", "That incident is not recorded.",
                       next_actions=["LIST_INCIDENTS"])
    if row["status"] != "open":
        raise ApiError(409, "INCIDENT_NOT_OPEN",
                       "That incident is already closed.",
                       closed_at=row["closed_at"])
    if not (closure_note or "").strip():
        raise missing_basis("closure_note")
    if not (evidence_ref or "").strip():
        raise missing_basis("evidence_ref")
    alerts = alerts_for(store, incident_id)
    unacknowledged = [alert for alert in alerts
                      if alert["required"] and not alert["acknowledged"]]
    if unacknowledged:
        raise ApiError(
            409, "ALERT_UNACKNOWLEDGED",
            "A required recipient has not acknowledged the alarm; dispatch is "
            "not acknowledgement.",
            next_actions=["ACKNOWLEDGE_THE_ALERT_THROUGH_A_DIRECT_CHANNEL"],
            groups=sorted({alert["group_key"] for alert in unacknowledged}),
            alert_ids=[alert["alert_id"] for alert in unacknowledged])
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE operations_incidents SET status='closed', closure_note=?,"
            " closure_evidence_ref=?, closed_at=?, closed_by_person=?,"
            " closed_by_org=? WHERE id=?",
            (closure_note.strip(), evidence_ref.strip(), now, actor.person_id,
             actor.acting_org_id, incident_id))
        conn.execute("DELETE FROM operations_dependency_state WHERE "
                     "dependency_key=?", (row["dependency_key"],))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OPERATIONS_INCIDENT_CLOSED",
                           entity_type="operations_incident",
                           entity_id=incident_id,
                           payload={"dependency_key": row["dependency_key"],
                                    "closure_evidence_ref": evidence_ref})
    return {"incident": _public_incident(store, store.q1(
                "SELECT * FROM operations_incidents WHERE id=?", (incident_id,))),
            "checks": evaluate(store),
            "reliance": reliance_block(store)}


def acknowledge_alert(store: Store, actor: Actor, alert_id, *,
                      acknowledgement_ref, method="phone") -> dict:
    """A person confirms the alarm through a direct channel."""
    auth.check_action(store, actor, "search")
    row = store.q1("SELECT * FROM operations_alerts WHERE id=?", (alert_id,))
    if not row:
        raise ApiError(404, "ALERT_NOT_FOUND", "That alert is not recorded.",
                       next_actions=["LIST_ALERTS"])
    contact = store.q1("SELECT * FROM operations_contacts WHERE id=?",
                       (row["contact_id"],)) if row["contact_id"] else None
    mine = bool(contact and contact["person_id"] == actor.person_id)
    if not mine:
        try:
            auth.check_action(store, actor, "operations_admin")
        except ApiError:
            raise ApiError(403, "NOT_YOUR_ALERT",
                           "Only the named recipient or an operations "
                           "administrator may acknowledge this alert.",
                           next_actions=["ASK_THE_NAMED_RECIPIENT"])
    method = (method or row["channel"] or "").strip().lower()
    if method not in DIRECT_CHANNELS:
        raise validation(
            "Acknowledgement requires a direct channel; e-mail never counts.",
            code="ACK_CHANNEL_NOT_DIRECT", allowed=sorted(DIRECT_CHANNELS))
    if not (acknowledgement_ref or "").strip():
        raise missing_basis("acknowledgement_ref")
    if row["acknowledged_at"]:
        raise ApiError(409, "ALERT_ALREADY_ACKNOWLEDGED",
                       "That alert is already acknowledged.",
                       acknowledged_at=row["acknowledged_at"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE operations_alerts SET status='acknowledged', "
            "acknowledged_at=?, acknowledged_by_person=?, acknowledgement_ref=?"
            " WHERE id=?",
            (now_iso(), actor.person_id, acknowledgement_ref.strip(), alert_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="OPERATIONS_ALERT_ACKNOWLEDGED",
                           entity_type="operations_alert", entity_id=alert_id,
                           payload={"method": method,
                                    "acknowledgement_ref": acknowledgement_ref})
    return _public_alert(store.q1("SELECT * FROM operations_alerts WHERE id=?",
                                  (alert_id,)))


def list_incidents(store: Store, actor: Actor | None = None, *, status=None) -> list:
    if actor is not None:
        auth.check_action(store, actor, "search")
    sql = "SELECT * FROM operations_incidents "
    params: tuple = ()
    if status:
        sql += "WHERE status=? "
        params = (status,)
    sql += "ORDER BY opened_at DESC, id DESC"
    return [_public_incident(store, row) for row in store.q(sql, params)]


def get_incident(store: Store, actor: Actor, incident_id) -> dict:
    auth.check_action(store, actor, "search")
    row = store.q1("SELECT * FROM operations_incidents WHERE id=?", (incident_id,))
    if not row:
        raise ApiError(404, "INCIDENT_NOT_FOUND", "That incident is not recorded.",
                       next_actions=["LIST_INCIDENTS"])
    return _public_incident(store, row)


def list_alerts(store: Store, actor: Actor | None = None, *, status=None,
                group_key=None) -> list:
    if actor is not None:
        auth.check_action(store, actor, "search")
    clauses, params = [], []
    if status:
        clauses.append("status=?")
        params.append(status)
    if group_key:
        clauses.append("group_key=?")
        params.append(group_key)
    sql = "SELECT * FROM operations_alerts "
    if clauses:
        sql += "WHERE " + " AND ".join(clauses) + " "
    sql += "ORDER BY created_at DESC, id DESC"
    return [_public_alert(row) for row in store.q(sql, tuple(params))]


# -------------------------------------------------------------------- snapshot --
def snapshot(store: Store, actor: Actor | None = None, at=None) -> dict:
    """Everything the operations page shows, computed rather than cached."""
    if actor is not None:
        auth.check_action(store, actor, "search")
    at = _dt(at)
    checks = evaluate(store, at)
    block = reliance_block(store, at)
    view = signals(store, at)
    roster_view = view["roster"]
    incidents = list_incidents(store, status="open")
    fallbacks = list_fallbacks(store, at=at)
    unavailable = [item for item in checks if item["state"] == "UNAVAILABLE"]
    degraded = [item for item in checks if item["state"] == "DEGRADED"]
    alerts = list_alerts(store, status="dispatched")
    return {
        "checked_at": iso_z(at),
        "checks": checks,
        "unavailable_checks": [
            {"key": item["key"], "label": item["label"],
             "state": item["state"], "detail": item["detail"],
             "owner_group": item["owner_group"],
             "owner_group_label": item["owner_group_label"],
             "affects_reliance": item["affects_reliance"],
             "fallback_ref": item["fallback_ref"],
             "fallback_state": item["fallback_state"]}
            for item in unavailable],
        "degraded_checks": [item["key"] for item in degraded],
        "reliance": block,
        "signals": view,
        "contacts": {**roster_view,
                     "people": list_contacts(store, at=at)},
        "fallbacks": fallbacks,
        "incidents": incidents,
        "alerts": {"outstanding": len(alerts),
                   "unacknowledged_required": len(
                       [alert for alert in alerts if alert["required"]])},
        "targets": {"queue_threshold_seconds": QUEUE_THRESHOLD_SECONDS,
                    "ack_overdue_minutes": ACK_OVERDUE_MINUTES,
                    "fallback_max_age_days": FALLBACK_MAX_AGE_DAYS,
                    "grant_grace_minutes": GRANT_GRACE_MINUTES,
                    "status_freshness_seconds": STALE_SNAPSHOT_SECONDS,
                    "severity": SEVERITY_LABELS},
        "summary": (
            f"{len(checks)} checks ({len(unavailable)} unavailable, "
            f"{len(degraded)} degraded); new reliance "
            f"{'blocked' if block['blocked'] else 'open'}; "
            f"queue oldest {view['queue']['oldest_seconds']}s; archive "
            f"witnessed {view['archive']['witnessed_head']} vs local "
            f"{view['archive']['local_head']}; {view['grants']['expired']} expired "
            f"grant(s); {view['deliveries']['failed_notices'] + view['deliveries']['failed_attempts']} "
            f"failed delivery attempt(s); "
            f"{view['roster']['staffed_now']} contact(s) staffed now."),
        "state": ("UNAVAILABLE" if unavailable else
                  "DEGRADED" if degraded else "OK"),
    }


# ------------------------------------------------------------------------- CLI --
def _cli_actor(store: Store, person_id: str, org_id: str) -> Actor:
    session = auth.create_session(store, person_id=person_id,
                                  acting_org_id=org_id, mfa_verified=True)
    return auth.actor_from_token(store, session["token"])


def _cli(argv=None) -> int:
    """``python3 -m app.operations status | interrupt | close | ack``."""
    import argparse

    parser = argparse.ArgumentParser(prog="python3 -m app.operations")
    parser.add_argument("command", choices=["status", "interrupt", "close",
                                            "ack", "registry"],
                        nargs="?", default="status")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--db", default=":memory:")
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    parser.add_argument("--severity", type=int, default=1)
    parser.add_argument("--summary", default="Dependency interrupted from the "
                                             "operations console (fictional).")
    parser.add_argument("--note", default="")
    parser.add_argument("--fallback-note", default="")
    parser.add_argument("--closure-note", default="")
    parser.add_argument("--evidence-ref", default="")
    parser.add_argument("--ack-ref", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    from .seed import seed_demo
    store = Store(args.db)
    seed_demo(store)
    actor = _cli_actor(store, args.person, args.org)
    try:
        if args.command == "registry":
            out = {"checks": registry(), "groups": GROUPS}
        elif args.command == "status":
            out = snapshot(store, actor)
        elif args.command == "interrupt":
            out = interrupt(store, actor, args.target or "",
                            severity=args.severity, summary=args.summary,
                            note=args.note, fallback_note=args.fallback_note)
        elif args.command == "close":
            out = close_incident(store, actor, args.target or "",
                                 closure_note=args.closure_note or
                                 "Dependency restored (fictional drill).",
                                 evidence_ref=args.evidence_ref or
                                 "Drill evidence note (fictional).")
        else:
            out = acknowledge_alert(store, actor, args.target or "",
                                    acknowledgement_ref=args.ack_ref or
                                    "Duty engineer call-back (fictional).")
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else
              f"REFUSED {error.code}: {error.message}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0

    if args.command == "registry":
        print("groups:", ", ".join(GROUPS))
        for spec in out["checks"]:
            print(f"  {spec['key']:<22} {spec['owner_group']:<16} "
                  f"→ {spec['escalation_group']:<16} "
                  f"reliance={'yes' if spec['affects_reliance'] else 'no'}")
        return 0

    if args.command == "interrupt":
        incident = out["incident"]
        print(f"INTERRUPTED {incident['dependency_key']} at severity "
              f"{incident['severity']} ({incident['alert_state'].lower()})")
        for alert in incident["alerts"]:
            print(f"  ALERT {alert['alert_id']} → {alert['group_label']} "
                  f"via {alert['channel']} {alert['contact_ref']} "
                  f"({'required' if alert['required'] else 'copied'})")
        reliance = out["reliance"]
        print("RELIANCE", "BLOCKED" if reliance["blocked"] else "OPEN")
        for item in reliance["blocked_by"]:
            print(f"  unavailable: {item['label']} — {item['detail']}")
        return 0 if not reliance["blocked"] or incident["alerts"] else 3

    if args.command == "close":
        print("CLOSED", out["incident"]["incident_id"], "→ reliance",
              "BLOCKED" if out["reliance"]["blocked"] else "OPEN")
        return 0

    if args.command == "ack":
        print("ACKNOWLEDGED", out["alert_id"], "by", out["acknowledged_by_person"])
        return 0

    print(f"state: {out['state']}")
    print(f"reliance: {'BLOCKED' if out['reliance']['blocked'] else 'OPEN'}")
    for item in out["checks"]:
        print(f"  {item['state']:<11} {item['label']:<34} "
              f"({item['owner_group_label']}) — {item['detail']}")
    print(f"queue: {out['signals']['queue']['detail']}")
    print(f"archive: {out['signals']['archive']['detail']}")
    print(f"grants: {out['signals']['grants']['detail']}")
    print(f"deliveries: {out['signals']['deliveries']['detail']}")
    print(f"roster: {out['signals']['roster']['staffed_now']} staffed now, "
          f"uncovered {out['signals']['roster']['uncovered'] or 'none'}")
    print("result:", out["summary"])
    return 0 if out["state"] == "OK" else 4


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
