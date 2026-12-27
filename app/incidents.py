"""PR-39: separated incident clocks, applicable log retention and DPDP state.

PRD §11's Maharashtra rows (PR-39/A20) ask for four things that are easy to
fake and hard to do: *separated* incident clocks, the log retention that
actually applies, DPDP commencement versions, and data minimisation — plus
preservation while an incident is open.

The acceptance row is a clock:

> Simulate a qualifying cyber incident noticed at 14:00 IST. The six-hour time
> is 20:00 IST. An environmental notice requiring immediate communication
> remains immediate. One workflow cannot close the other.

So this module keeps one row per noticed incident, with its own due time, its
own notification evidence and its own closure.  A cyber incident runs the
six-hour CERT-In clock; an environmental notice is *immediate* — its due time
is its noticed time, and no arithmetic may stretch it.  Closing one incident
never closes another: the closure names the incident it closes, and the
response reports what is still open.

Three rules keep the surrounding claims honest:

* **A log class with no declared retention cannot be preserved.** An incident
  records which classes it preserves and for how long, taken from
  :func:`log_obligations`; if a class has no declared obligation the incident
  is refused rather than given an invented period.
* **A provision applies from its commencement, not before.** A DPDP provision
  whose commencement is not recorded is ``NOT_COMMENCED``: the incident keeps
  the row and states the fact, instead of manufacturing an obligation that may
  not exist.
* **Minimisation is scanned, not asserted.** :func:`minimisation_scan` reads
  the signed audit payloads and reports the fields that must never be logged
  (signed payloads, tokens, raw reports). A finding is a finding.
"""
from __future__ import annotations

import json
import sys
from datetime import timedelta, timezone

from . import auth
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import iso_z, new_id, now_dt, now_iso, parse_instant

#: The two clocks PR-39 separates.  ``None`` means immediate.
CLOCKS = {"cyber": 6.0, "environmental": None}

KIND_LABELS = {
    "cyber": "Cyber incident (six-hour notification)",
    "environmental": "Environmental notice (immediate communication)",
}

STATUSES = ("open", "notified", "closed")

CHANNELS = {"portal", "email", "formal_notice", "phone", "in_person"}

#: Which log classes each kind preserves by default.
PRESERVES = {"cyber": ("security_log", "access_log"),
             "environmental": ("operations_log",)}

#: The provision a cyber incident is reported under, when it has commenced.
PROVISIONS = {"cyber": "dpdp.8.6", "environmental": ""}

#: Fields that must never appear in a signed audit payload.
FORBIDDEN_FIELDS = {"signed_payload", "raw_report", "raw_lab_report",
                    "access_token", "token", "password", "secret", "api_key"}

IST = timezone(timedelta(hours=5, minutes=30))

_MAX_NOTE = 2000


def _cli_actor(store: Store, person_id: str, org_id: str) -> Actor:
    session = auth.create_session(store, person_id=person_id,
                                  acting_org_id=org_id, mfa_verified=True)
    return auth.actor_from_token(store, session["token"])


def _dt(value=None):
    if value is None:
        return now_dt()
    return parse_instant(value, "instant")


def _public(row) -> dict:
    row = dict(row)
    return {
        "incident_id": row["id"],
        "project_id": row["project_id"],
        "kind": row["kind"],
        "kind_label": KIND_LABELS[row["kind"]],
        "noticed_at": row["noticed_at"],
        "noticed_by_person": row["noticed_by_person"],
        "notice_channel": row["notice_channel"],
        "clock_hours": row["clock_hours"],
        "due_at": row["due_at"],
        "immediate": row["clock_hours"] is None,
        "status": row["status"],
        "provision_ref": row["provision_ref"],
        "provision_state": row["provision_state"],
        "preserved_classes": json.loads(row["preserved_classes_json"] or "[]"),
        "notification_ref": row["notification_ref"],
        "notification_channel": row["notification_channel"],
        "notified_at": row["notified_at"],
        "closure_ref": row["closure_ref"],
        "closed_at": row["closed_at"],
        "closed_by_person": row["closed_by_person"],
        "note": row["note"],
        "created_at": row["created_at"],
    }


def _incident_or_404(store: Store, incident_id) -> dict:
    row = store.q1("SELECT * FROM incident_clocks WHERE id=?", (incident_id,))
    if row is None:
        raise concealed_not_found()
    return dict(row)


def due_for(kind: str, noticed_at) -> dict:
    """The due time for a kind, computed from its noticed time."""
    if kind not in CLOCKS:
        raise validation("Incident kind is not recognised.",
                         code="INCIDENT_KIND_UNKNOWN", allowed=sorted(CLOCKS))
    noticed = _dt(noticed_at)
    hours = CLOCKS[kind]
    due = noticed if hours is None else noticed + timedelta(hours=hours)
    return {"kind": kind, "clock_hours": hours, "noticed_at": iso_z(noticed),
            "due_at": iso_z(due), "immediate": hours is None,
            "window_seconds": None if hours is None else int(hours * 3600)}


# --------------------------------------------------------------- obligations --
def log_obligations(store: Store) -> list:
    return [{"obligation_id": row["id"], "log_class": row["log_class"],
             "days": row["days"], "basis_ref": row["basis_ref"],
             "version": row["version"], "created_at": row["created_at"]}
            for row in store.q(
                "SELECT * FROM log_retention_obligations ORDER BY log_class")]


def declare_log_obligation(store: Store, actor: Actor, *, log_class, days,
                           basis_ref) -> dict:
    """Declare (or re-declare) how long a class of logs is kept."""
    class_key = str(log_class or "").strip()
    if class_key not in {"security_log", "access_log", "operations_log",
                         "notification_log", "export_log"}:
        raise validation("log_class is not a recognised log class.",
                         code="LOG_CLASS_UNKNOWN",
                         allowed=["access_log", "export_log",
                                  "notification_log", "operations_log",
                                  "security_log"])
    basis = str(basis_ref or "").strip()
    if not basis:
        raise missing_basis("basis_ref")
    try:
        keep = int(days)
    except (TypeError, ValueError):
        raise validation("days must be a whole number of days.")
    if keep <= 0:
        raise validation("days must be greater than zero.")
    auth.check_action(store, actor, "data_protection_admin")
    previous = store.q1(
        "SELECT * FROM log_retention_obligations WHERE log_class=?",
        (class_key,))
    version = int(previous["version"]) + 1 if previous else 1
    obligation_id = previous["id"] if previous else new_id("LRO")
    with store.tx() as conn:
        if previous:
            conn.execute(
                "UPDATE log_retention_obligations SET days=?, basis_ref=?, "
                "version=? WHERE id=?", (keep, basis, version, obligation_id))
        else:
            conn.execute(
                "INSERT INTO log_retention_obligations(id,log_class,days,"
                "basis_ref,version,created_at) VALUES(?,?,?,?,?,?)",
                (obligation_id, class_key, keep, basis, version, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="LOG_RETENTION_DECLARED",
            entity_type="log_retention_obligation", entity_id=obligation_id,
            payload={"log_class": class_key, "days": keep,
                     "basis_ref": basis, "version": version})
    return [row for row in log_obligations(store)
            if row["obligation_id"] == obligation_id][0]


# ------------------------------------------------------------------ DPDP --
def provisions(store: Store, at=None) -> dict:
    at_dt = _dt(at)
    rows = [dict(row) for row in store.q(
        "SELECT * FROM data_protection_provisions ORDER BY provision_ref, "
        "version")]
    applicable, not_commenced = [], []
    for row in rows:
        started = row["commenced_on"]
        entry = {"provision_id": row["id"],
                 "provision_ref": row["provision_ref"], "title": row["title"],
                 "version": row["version"], "basis_ref": row["basis_ref"],
                 "commenced_on": started,
                 "supersedes_id": row["supersedes_id"]}
        if not started:
            entry["state"] = "NOT_COMMENCED"
            not_commenced.append(entry)
        elif _dt(started) <= at_dt:
            entry["state"] = "IN_FORCE"
            applicable.append(entry)
        else:
            entry["state"] = "COMMENCES_LATER"
            not_commenced.append(entry)
    return {"as_of": iso_z(at_dt), "in_force": applicable,
            "not_in_force": not_commenced, "items": rows}


def declare_provision(store: Store, actor: Actor, *, provision_ref, title,
                      version, basis_ref, commenced_on=None,
                      supersedes_id=None) -> dict:
    ref = str(provision_ref or "").strip()
    if not ref:
        raise missing_basis("provision_ref")
    name = str(title or "").strip()
    if not name:
        raise missing_basis("title")
    ver = str(version or "").strip()
    if not ver:
        raise missing_basis("version")
    basis = str(basis_ref or "").strip()
    if not basis:
        raise missing_basis("basis_ref")
    started = iso_z(_dt(commenced_on)) if commenced_on else None
    if supersedes_id:
        prior = store.q1("SELECT * FROM data_protection_provisions WHERE id=?",
                         (supersedes_id,))
        if prior is None:
            raise concealed_not_found()
        if prior["provision_ref"] != ref:
            raise validation("A superseding version must carry the same "
                             "provision_ref.",
                             code="PROVISION_REF_MISMATCH",
                             provision_ref=ref,
                             prior_provision_ref=prior["provision_ref"])
    auth.check_action(store, actor, "data_protection_admin")
    provision_id = new_id("DPP")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO data_protection_provisions(id,provision_ref,title,"
            "commenced_on,version,basis_ref,supersedes_id,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (provision_id, ref, name, started, ver, basis, supersedes_id,
             now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="DPDP_PROVISION_RECORDED",
            entity_type="data_protection_provision", entity_id=provision_id,
            payload={"provision_ref": ref, "version": ver,
                     "commenced_on": started, "basis_ref": basis,
                     "supersedes_id": supersedes_id})
    return provision(store, provision_id)


def provision(store: Store, provision_id) -> dict:
    row = store.q1("SELECT * FROM data_protection_provisions WHERE id=?",
                   (provision_id,))
    if row is None:
        raise concealed_not_found()
    return dict(row)


def require_applicable(store: Store, provision_ref, at=None) -> dict:
    """A provision may only be relied on from its commencement."""
    view = provisions(store, at)
    for item in view["in_force"]:
        if item["provision_ref"] == provision_ref:
            return item
    raise ApiError(422, "PROVISION_NOT_COMMENCED",
                   "That data-protection provision is not in force on this "
                   "date, so no obligation is recorded for it.",
                   provision_ref=provision_ref, as_of=view["as_of"],
                   next_actions=["RECORD_THE_COMMENCEMENT", "RECORD_THE_FACT"])


def _provision_state(store: Store, kind: str, at) -> tuple:
    ref = PROVISIONS.get(kind) or ""
    if not ref:
        return "", "NOT_APPLICABLE"
    started = store.q1(
        "SELECT * FROM data_protection_provisions WHERE provision_ref=? "
        "ORDER BY version DESC", (ref,))
    if started is None:
        return ref, "NOT_RECORDED"
    if not started["commenced_on"]:
        return ref, "NOT_COMMENCED"
    if _dt(started["commenced_on"]) > _dt(at):
        return ref, "COMMENCES_LATER"
    return ref, "IN_FORCE"


# ---------------------------------------------------------------- incidents --
def raise_incident(store: Store, actor: Actor, *, kind, project_id=None,
                   noticed_at=None, noticed_by_person=None,
                   notice_channel="", note="", preserved_classes=None) -> dict:
    kind_key = str(kind or "").strip()
    clock = due_for(kind_key, noticed_at)          # validates the kind
    noticed_dt = _dt(noticed_at)
    if noticed_dt > now_dt() + timedelta(minutes=1):
        raise validation("noticed_at cannot be in the future.",
                         code="NOTICE_IN_FUTURE",
                         noticed_at=clock["noticed_at"], now=now_iso())
    channel = str(notice_channel or "").strip()
    if channel and channel not in CHANNELS:
        raise validation("notice_channel is not recognised.",
                         code="CHANNEL_UNKNOWN", allowed=sorted(CHANNELS))
    if project_id:
        if store.q1("SELECT id FROM projects WHERE id=?", (project_id,)) is None:
            raise concealed_not_found()
    auth.check_action(store, actor, "incident_manage", project_id=project_id)
    declared = {row["log_class"]: row for row in log_obligations(store)}
    wanted = [str(c).strip() for c in (preserved_classes or PRESERVES[kind_key])
              if str(c).strip()]
    undeclared = sorted({c for c in wanted if c not in declared})
    if undeclared:
        raise ApiError(422, "LOG_OBLIGATION_UNDECLARED",
                       "An incident cannot preserve a log class whose "
                       "retention period has not been declared.",
                       log_classes=undeclared,
                       next_actions=["DECLARE_LOG_RETENTION"])
    provision_ref, provision_state = _provision_state(store, kind_key,
                                                      clock["noticed_at"])
    incident_id = new_id("INC")
    person = noticed_by_person or actor.person_id
    text = str(note or "").strip()[:_MAX_NOTE]
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO incident_clocks(id,project_id,kind,noticed_at,"
            "noticed_by_person,notice_channel,clock_hours,due_at,status,"
            "provision_ref,provision_state,preserved_classes_json,note,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (incident_id, project_id or None, kind_key, clock["noticed_at"],
             person, channel, clock["clock_hours"], clock["due_at"], "open",
             provision_ref, provision_state, json.dumps(wanted), text,
             now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="INCIDENT_OPENED",
            entity_type="incident_clock", entity_id=incident_id,
            payload={"kind": kind_key, "noticed_at": clock["noticed_at"],
                     "due_at": clock["due_at"],
                     "clock_hours": clock["clock_hours"],
                     "preserved_classes": wanted,
                     "provision_ref": provision_ref,
                     "provision_state": provision_state})
    return _public(_incident_or_404(store, incident_id))


def notify_incident(store: Store, actor: Actor, incident_id, *,
                    notification_ref, channel="", notified_at=None) -> dict:
    auth.check_action(store, actor, "incident_manage")
    row = _incident_or_404(store, incident_id)
    ref = str(notification_ref or "").strip()
    if not ref:
        raise missing_basis("notification_ref")
    reported = channel or row["notice_channel"]
    if reported and reported not in CHANNELS:
        raise validation("notification channel is not recognised.",
                         code="CHANNEL_UNKNOWN", allowed=sorted(CHANNELS))
    if row["status"] == "closed":
        raise ApiError(409, "INCIDENT_NOT_OPEN",
                       "That incident is already closed.")
    if row["status"] == "notified":
        raise ApiError(409, "INCIDENT_ALREADY_NOTIFIED",
                       "That incident already has its notification on record.",
                       notified_at=row["notified_at"],
                       notification_ref=row["notification_ref"])
    at = _dt(notified_at)
    if at > now_dt() + timedelta(minutes=1):
        raise validation("notified_at cannot be in the future.",
                         code="NOTICE_IN_FUTURE", notified_at=iso_z(at))
    if at < _dt(row["noticed_at"]):
        raise validation("A notification cannot precede the notice.",
                         code="NOTIFICATION_BEFORE_NOTICE",
                         noticed_at=row["noticed_at"], notified_at=iso_z(at))
    due = _dt(row["due_at"])
    late = at > due
    with store.tx() as conn:
        conn.execute(
            "UPDATE incident_clocks SET status='notified', notification_ref=?, "
            "notification_channel=?, notified_at=? WHERE id=?",
            (ref, reported, iso_z(at), incident_id))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=row["project_id"], actor_person_id=actor.person_id,
            action="INCIDENT_NOTIFIED", entity_type="incident_clock",
            entity_id=incident_id,
            payload={"kind": row["kind"], "notification_ref": ref,
                     "channel": reported, "notified_at": iso_z(at),
                     "due_at": row["due_at"], "late": late,
                     "delay_seconds": int((at - due).total_seconds())})
    out = _public(_incident_or_404(store, incident_id))
    out.update({"late": late,
                "delay_seconds": int((at - due).total_seconds())})
    return out


def close_incident(store: Store, actor: Actor, incident_id, *,
                   closure_ref, note="") -> dict:
    auth.check_action(store, actor, "incident_manage")
    row = _incident_or_404(store, incident_id)
    ref = str(closure_ref or "").strip()
    if not ref:
        raise missing_basis("closure_ref")
    if row["status"] == "closed":
        raise ApiError(409, "INCIDENT_NOT_OPEN",
                       "That incident is already closed.",
                       closed_at=row["closed_at"])
    if row["status"] != "notified":
        raise ApiError(409, "NOTIFICATION_MISSING",
                       "An incident cannot be closed before its own "
                       "notification is on record.",
                       kind=row["kind"], due_at=row["due_at"],
                       next_actions=["NOTIFY_THEN_CLOSE"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE incident_clocks SET status='closed', closure_ref=?, "
            "closed_at=?, closed_by_person=?, note=? WHERE id=?",
            (ref, now_iso(), actor.person_id,
             (str(note).strip() or row["note"])[:_MAX_NOTE], incident_id))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=row["project_id"], actor_person_id=actor.person_id,
            action="INCIDENT_CLOSED", entity_type="incident_clock",
            entity_id=incident_id,
            payload={"kind": row["kind"], "closure_ref": ref})
    out = _public(_incident_or_404(store, incident_id))
    out["still_open"] = [item["incident_id"] for item in
                         list_incidents(store, status="open")]
    return out


def list_incidents(store: Store, *, status=None, kind=None,
                   project_id=None) -> list:
    sql = "SELECT * FROM incident_clocks WHERE 1=1"
    params: list = []
    if status:
        if status not in STATUSES:
            raise validation("status is not recognised.", allowed=list(STATUSES))
        sql += " AND status=?"
        params.append(status)
    if kind:
        if kind not in CLOCKS:
            raise validation("kind is not recognised.", allowed=sorted(CLOCKS))
        sql += " AND kind=?"
        params.append(kind)
    if project_id:
        sql += " AND project_id=?"
        params.append(project_id)
    sql += " ORDER BY noticed_at, id"
    return [_public(row) for row in store.q(sql, tuple(params))]


def get_incident(store: Store, incident_id) -> dict:
    return _public(_incident_or_404(store, incident_id))


# -------------------------------------------------------------- the clocks --
def clock_view(store: Store, at=None) -> dict:
    """Every incident with the time it has left, and each kind's own state."""
    at_dt = _dt(at)
    items = []
    for row in list_incidents(store):
        due = _dt(row["due_at"])
        remaining = int((due - at_dt).total_seconds())
        if row["status"] == "closed":
            state = "CLOSED"
        elif row["status"] == "notified":
            state = "NOTIFIED"
        elif remaining < 0:
            state = "OVERDUE"
        elif remaining == 0:
            state = "DUE_NOW"
        else:
            state = "RUNNING"
        items.append({**row, "remaining_seconds": remaining,
                      "overdue": state == "OVERDUE", "state": state,
                      "due_in": _span(remaining)})
    workflows = {}
    for kind, label in KIND_LABELS.items():
        mine = [item for item in items if item["kind"] == kind]
        workflows[kind] = {
            "label": label,
            "clock_hours": CLOCKS[kind],
            "immediate": CLOCKS[kind] is None,
            "open": sum(1 for item in mine if item["status"] != "closed"),
            "overdue": sum(1 for item in mine if item["state"] == "OVERDUE"),
            "closed": sum(1 for item in mine if item["status"] == "closed"),
            "separate_clock": True,
        }
    return {"as_of": iso_z(at_dt), "items": items, "workflows": workflows,
            "separated": True}


def _span(seconds: int) -> str:
    if seconds == 0:
        return "due now"
    sign = "late" if seconds < 0 else "left"
    value = abs(seconds)
    hours, rest = divmod(value, 3600)
    minutes = rest // 60
    if hours:
        return f"{hours}h {minutes:02d}m {sign}"
    return f"{minutes}m {sign}"


# -------------------------------------------------------------- preservation --
def preservation(store: Store) -> dict:
    """What open incidents keep, and until when, from declared obligations."""
    obligations = {row["log_class"]: row for row in log_obligations(store)}
    rows = []
    for item in list_incidents(store, status="open"):
        kept = []
        for log_class in item["preserved_classes"]:
            obligation = obligations.get(log_class)
            if not obligation:
                kept.append({"log_class": log_class,
                             "state": "NO_DECLARED_RETENTION"})
                continue
            until = _dt(item["noticed_at"]) + timedelta(days=obligation["days"])
            kept.append({"log_class": log_class,
                         "days": obligation["days"],
                         "basis_ref": obligation["basis_ref"],
                         "version": obligation["version"],
                         "until": iso_z(until)})
        rows.append({"incident_id": item["incident_id"],
                     "kind": item["kind"], "noticed_at": item["noticed_at"],
                     "classes": kept})
    return {"items": rows, "active": bool(rows)}


# -------------------------------------------------------------- minimisation --
def minimisation_scan(store: Store) -> dict:
    """Read the signed audit payloads and report fields that must not be there."""
    findings = []
    rows = store.q("SELECT seq, action, entity_id, payload_json FROM audit_events")
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            findings.append({"seq": row["seq"], "action": row["action"],
                             "entity_id": row["entity_id"],
                             "field": "payload_json",
                             "reason": "UNPARSEABLE_PAYLOAD"})
            continue
        for path in _paths(payload):
            leaf = path.split(".")[-1].lower()
            if leaf in FORBIDDEN_FIELDS:
                findings.append({"seq": row["seq"], "action": row["action"],
                                 "entity_id": row["entity_id"],
                                 "field": path, "reason": "FORBIDDEN_FIELD"})
    return {"checked_at": now_iso(), "events_scanned": len(rows),
            "findings": findings[:50], "finding_count": len(findings),
            "state": "FINDINGS" if findings else "MINIMAL",
            "forbidden_fields": sorted(FORBIDDEN_FIELDS)}


def _paths(value, prefix="") -> list:
    out = []
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{prefix}{key}"
            out.append(here)
            out.extend(_paths(item, here + "."))
    elif isinstance(value, list):
        for item in value:
            out.extend(_paths(item, prefix))
    return out


# ---------------------------------------------------------------- snapshot --
def snapshot(store: Store, at=None) -> dict:
    clocks = clock_view(store, at)
    view = provisions(store, at)
    minimisation = minimisation_scan(store)
    obligations = log_obligations(store)
    kept = preservation(store)
    open_items = [item for item in clocks["items"]
                  if item["status"] != "closed"]
    overdue = [item for item in open_items if item["state"] == "OVERDUE"]
    if overdue:
        state = "OVERDUE"
    elif open_items:
        state = "OPEN"
    else:
        state = "CLEAR"
    summary = (
        f"{len(open_items)} incident(s) open ({len(overdue)} past its clock); "
        f"{len(view['in_force'])} provision(s) in force, "
        f"{len(view['not_in_force'])} not in force; "
        f"{len(obligations)} log class(es) with declared retention; "
        f"{minimisation['finding_count']} minimisation finding(s); "
        f"preservation {'active' if kept['active'] else 'not required'}.")
    return {"checked_at": clocks["as_of"], "state": state,
            "clocks": clocks["items"], "workflows": clocks["workflows"],
            "separated": True, "preservation": kept,
            "provisions": view, "log_obligations": obligations,
            "minimisation": minimisation, "summary": summary}


# ---------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python3 -m app.incidents")
    parser.add_argument("command", nargs="?",
                        choices=["status", "raise", "notify", "close",
                                 "provisions"],
                        default="status")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--kind", default="cyber", choices=sorted(CLOCKS))
    parser.add_argument("--noticed-at", default=None)
    parser.add_argument("--ref", default="")
    parser.add_argument("--channel", default="portal")
    parser.add_argument("--project", default=None)
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    from .seed import seed_demo
    store = Store(args.db)
    seed_demo(store)
    session = auth.create_session(store, person_id=args.person,
                                  acting_org_id=args.org, mfa_verified=True)
    actor = auth.actor_from_token(store, session["token"])
    try:
        if args.command == "raise":
            out = raise_incident(store, actor, kind=args.kind,
                                 project_id=args.project,
                                 noticed_at=args.noticed_at)
        elif args.command == "notify":
            out = notify_incident(store, actor, args.target or "",
                                  notification_ref=args.ref,
                                  channel=args.channel)
        elif args.command == "close":
            out = close_incident(store, actor, args.target or "",
                                 closure_ref=args.ref)
        elif args.command == "provisions":
            out = provisions(store)
        else:
            out = snapshot(store)
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.command == "provisions":
        for item in out["in_force"]:
            print(f"IN FORCE   {item['provision_ref']} v{item['version']} "
                  f"from {item['commenced_on']} — {item['title']}")
        for item in out["not_in_force"]:
            print(f"{item['state']:<10} {item['provision_ref']} "
                  f"v{item['version']} — {item['title']}")
        return 0
    if args.command in {"raise", "notify", "close"}:
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    print(f"state: {out['state']}")
    for item in out["clocks"]:
        window = "immediate" if item["immediate"] else f"{item['clock_hours']:.0f}h"
        print(f"  {item['state']:<9} {item['kind']:<14} {window:<9} "
              f"noticed {item['noticed_at']} due {item['due_at']} "
              f"({item['due_in']})")
    for kind, flow in out["workflows"].items():
        print(f"workflow {kind}: {flow['open']} open, {flow['overdue']} "
              f"overdue, {flow['closed']} closed (its own clock)")
    print("preservation:", "active" if out["preservation"]["active"]
          else "not required")
    print("minimisation:", out["minimisation"]["state"],
          f"({out['minimisation']['finding_count']} finding(s))")
    print("result:", out["summary"])
    return 0 if out["state"] != "OVERDUE" else 4


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
