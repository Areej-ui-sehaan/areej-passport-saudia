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
import re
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

#: The assessment that decides whether a cyber incident is *qualifying* (A20).
#: An incident starts UNDETERMINED; the two decided states both need a basis, so
#: "we decided this does not count" is never silent.
QUALIFICATION_STATES = ("UNDETERMINED", "QUALIFYING", "NOT_QUALIFYING")
CRITERIA = ("UNAUTHORISED_ACCESS", "DATA_LOSS_OR_ALTERATION",
            "SERVICE_DISRUPTION", "SAFETY_OR_ENVIRONMENTAL_IMPACT",
            "THIRD_PARTY_DEPENDENCY", "REGULATORY_DUTY_TRIGGERED")

#: What each role may see of an incident (PR-39, "role-based disclosure").
#: Every incident field belongs to exactly one class; a role's view is the union
#: of its classes, and what is withheld is named in `redactions`.
FIELD_CLASSES = {
    "PUBLIC_CLOCK": ("incident_id", "kind", "kind_label", "noticed_at", "due_at",
                     "clock_hours", "immediate", "status", "remaining_seconds",
                     "due_in", "state", "overdue", "separate_clock"),
    "IDENTITY": ("noticed_by_person", "closed_by_person", "organisation_id",
                 "project_id"),
    "NOTIFICATION": ("notification_ref", "notification_channel", "notified_at",
                     "closure_ref", "closed_at", "closure_kind", "late",
                     "delay_seconds", "still_open"),
    "NOTE": ("note",),
    "ASSESSMENT": ("qualification_state", "qualification_basis_ref",
                   "provision_ref", "provision_state", "preserved_classes",
                   "preserved_obligations", "criteria", "assessed_by_person",
                   "assessed_at", "qualification_basis"),
}
ROLE_CLASSES = {
    "records_officer": set(FIELD_CLASSES),
    "org_admin": set(FIELD_CLASSES),
    "utility_decision_officer": set(FIELD_CLASSES),
    "project_admin": set(FIELD_CLASSES),
    "auditor": set(FIELD_CLASSES),
    "ehs_lead": {"PUBLIC_CLOCK", "IDENTITY", "NOTE", "ASSESSMENT"},
    "utility_reviewer": {"PUBLIC_CLOCK", "ASSESSMENT"},
    "contractor_preparer": {"PUBLIC_CLOCK"},
    "contractor_signatory": {"PUBLIC_CLOCK"},
    "field_reporter": {"PUBLIC_CLOCK"},
    "laboratory_contributor": {"PUBLIC_CLOCK"},
    "support": set(),
}
#: Why a class is withheld, said in the response rather than left to inference.
CLASS_REASONS = {
    "IDENTITY": "Names of the people involved are shown to the roles that act on them.",
    "NOTIFICATION": ("Notification and closure references are shown to the roles that "
                     "own the regulatory channel."),
    "NOTE": "Free-text notes may contain personal data, so they are restricted.",
    "ASSESSMENT": ("The qualification and the provision relied on are shown to the "
                   "roles that take that decision."),
}

#: Patterns that must not be collected into a free-text note at all.  The refusal
#: names the class it matched, never the value it found.
_NOTE_PATTERNS = (
    ("EMAIL_ADDRESS", r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    ("PHONE_NUMBER", r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)"),
    ("LONG_NUMBER", r"(?<!\d)\d{12,}(?!\d)"),
    ("TOKEN", r"(?i)\b(?:bearer|token|eyJ|sk_live|AKIA)[\s:=-]*[A-Za-z0-9._-]{8,}"),
    ("FORBIDDEN_FIELD", r"(?i)\b(?:access_token|password|secret|api_key|"
                        r"signed_payload|raw_report)\b"),
)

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
        "organisation_id": row["organisation_id"],
        "qualification_state": row["qualification_state"] or "UNDETERMINED",
        "qualification_basis_ref": row["qualification_basis_ref"] or "",
        "preserved_obligations": json.loads(row["preserved_versions_json"] or "[]"),
        "closure_kind": row["closure_kind"] or "",
        "provision_version": row["provision_version"] or "",
    }


def _incident_or_404(store: Store, incident_id) -> dict:
    row = store.q1("SELECT * FROM incident_clocks WHERE id=?", (incident_id,))
    if row is None:
        raise concealed_not_found()
    return dict(row)


def _check_note(note, *, field="note") -> str:
    """Refuse a free-text note that would collect personal data (PR-39).

    Minimisation is enforced at collection, not only audited afterwards: the
    refusal names the *class* it matched and never repeats the value, so the
    refusal itself cannot become the leak.
    """
    text = str(note or "").strip()[:_MAX_NOTE]
    if not text:
        return ""
    matched = sorted({label for label, pattern in _NOTE_PATTERNS
                      if re.search(pattern, text)})
    if matched:
        raise ApiError(422, "NOTE_NOT_MINIMAL",
                       "That note appears to contain personal data or a "
                       "credential. Record what happened and a reference, not "
                       "the value itself.",
                       field=field, matched_classes=matched,
                       next_actions=["RECORD_A_REFERENCE"])
    return text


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


def log_obligation_at(store: Store, log_class, at=None,
                      organisation_id=None) -> dict:
    """The declared period that *applies* to a class at an instant.

    Retention is versioned (rows in ``log_retention_versions``) and resolved by
    date, so a re-declaration cannot retroactively shorten or lengthen a window
    that already started.  ``resolution`` says how the answer was reached; the
    one honest fallback is ``EARLIEST_VERSION`` when the instant predates every
    declaration, and it is reported rather than hidden.
    """
    at_dt = _dt(at)
    rows = [dict(r) for r in store.q(
        "SELECT * FROM log_retention_versions WHERE log_class=? "
        "ORDER BY effective_from, version", (log_class,))]
    if organisation_id:
        mine = [r for r in rows if r["organisation_id"] in (None, "", organisation_id)]
        rows = mine or rows
    if not rows:
        current = store.q1("SELECT * FROM log_retention_obligations WHERE log_class=?",
                           (log_class,))
        if not current:
            return {"log_class": log_class, "applicable": False,
                    "state": "NO_DECLARED_RETENTION"}
        return {"log_class": log_class, "applicable": True,
                "days": current["days"], "basis_ref": current["basis_ref"],
                "version": current["version"], "version_id": "",
                "effective_from": None,
                "resolution": "CURRENT_OBLIGATION", "as_of": iso_z(at_dt)}
    applicable = [r for r in rows if _dt(r["effective_from"]) <= at_dt]
    if applicable:
        chosen, resolution = applicable[-1], "IN_FORCE_AT_INSTANT"
    else:
        chosen, resolution = rows[0], "EARLIEST_VERSION"
    return {"log_class": log_class, "applicable": True,
            "days": chosen["days"], "basis_ref": chosen["basis_ref"],
            "version": chosen["version"], "version_id": chosen["id"],
            "effective_from": chosen["effective_from"],
            "resolution": resolution, "as_of": iso_z(at_dt),
            "versions": len(rows)}


def retention_history(store: Store, log_class=None) -> list:
    sql = "SELECT * FROM log_retention_versions"
    params: tuple = ()
    if log_class:
        sql += " WHERE log_class=?"
        params = (log_class,)
    return [dict(r) for r in store.q(sql + " ORDER BY log_class, version", params)]


def declare_log_obligation(store: Store, actor: Actor, *, log_class, days,
                           basis_ref, effective_from=None,
                           organisation_id=None) -> dict:
    """Declare (or re-declare) how long a class of logs is kept.

    The current pointer in ``log_retention_obligations`` is updated and a
    *version row* is appended with an effective date, so history survives — a
    re-declaration is a new version, never an overwrite (PR-39, "applicable log
    retention").
    """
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
    version_id = new_id("LRV")
    applies_from = iso_z(_dt(effective_from)) if effective_from else now_iso()
    if _dt(applies_from) > now_dt() + timedelta(minutes=1):
        raise validation("effective_from cannot be in the future.",
                         code="EFFECTIVE_IN_FUTURE", effective_from=applies_from)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO log_retention_versions(id,log_class,days,basis_ref,"
            "version,organisation_id,effective_from,declared_by_person,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (version_id, class_key, keep, basis, version,
             organisation_id or None, applies_from, actor.person_id, now_iso()))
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
                     "basis_ref": basis, "version": version,
                     "version_id": version_id, "effective_from": applies_from,
                     "organisation_id": organisation_id or None})
    out = [row for row in log_obligations(store)
           if row["obligation_id"] == obligation_id][0]
    out.update({"version_id": version_id, "effective_from": applies_from,
                "organisation_id": organisation_id or None})
    return out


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


def _version_key(value) -> tuple:
    """Order versions by their numbers, not by their text ("v1.10" > "v1.9")."""
    parts = re.findall(r"\d+", str(value or ""))
    return tuple(int(part) for part in parts) or (0,)


def _provision_state(store: Store, kind: str, at) -> tuple:
    """Which version of the provision was in force at an instant, and its state.

    A provision is a *series* of versions.  The one in force at ``at`` is the
    highest version that had commenced by then — so a later amendment that
    commences next year does not make today's obligation disappear, which is the
    failure a single ``ORDER BY version DESC`` produces.
    """
    ref = PROVISIONS.get(kind) or ""
    if not ref:
        return "", "NOT_APPLICABLE", ""
    rows = [dict(r) for r in store.q(
        "SELECT * FROM data_protection_provisions WHERE provision_ref=?", (ref,))]
    if not rows:
        return ref, "NOT_RECORDED", ""
    rows.sort(key=lambda r: _version_key(r["version"]))
    in_force = [r for r in rows
                if r["commenced_on"] and _dt(r["commenced_on"]) <= _dt(at)]
    if in_force:
        return ref, "IN_FORCE", in_force[-1]["version"]
    latest = rows[-1]
    if not latest["commenced_on"]:
        return ref, "NOT_COMMENCED", latest["version"]
    return ref, "COMMENCES_LATER", latest["version"]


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
    provision_ref, provision_state, provision_version = _provision_state(
        store, kind_key, clock["noticed_at"])
    incident_id = new_id("INC")
    person = noticed_by_person or actor.person_id
    text = _check_note(note)
    # The retention versions that apply are resolved now, at the notice, and
    # recorded: a re-declaration afterwards cannot move a window that has begun.
    applied = []
    for log_class in wanted:
        resolved = log_obligation_at(store, log_class, clock["noticed_at"],
                                     organisation_id=actor.acting_org_id)
        applied.append({**resolved, "days": resolved["days"],
                        "until": iso_z(_dt(clock["noticed_at"])
                                       + timedelta(days=resolved["days"]))})
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO incident_clocks(id,project_id,kind,noticed_at,"
            "noticed_by_person,notice_channel,clock_hours,due_at,status,"
            "provision_ref,provision_state,preserved_classes_json,note,"
            "created_at,organisation_id,qualification_state,"
            "preserved_versions_json,provision_version) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (incident_id, project_id or None, kind_key, clock["noticed_at"],
             person, channel, clock["clock_hours"], clock["due_at"], "open",
             provision_ref, provision_state, json.dumps(wanted), text,
             now_iso(), actor.acting_org_id, "UNDETERMINED",
             json.dumps(applied, sort_keys=True), provision_version))
        for item in applied:
            conn.execute(
                "INSERT INTO incident_preservation(id,incident_id,log_class,days,"
                "obligation_version_id,obligation_version,basis_ref,"
                "effective_from,resolution,until,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (new_id("PRS"), incident_id, item["log_class"], item["days"],
                 item.get("version_id") or "", item.get("version") or 0,
                 item.get("basis_ref") or "", item.get("effective_from"),
                 item.get("resolution") or "", item["until"], now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="INCIDENT_OPENED",
            entity_type="incident_clock", entity_id=incident_id,
            payload={"kind": kind_key, "noticed_at": clock["noticed_at"],
                     "due_at": clock["due_at"],
                     "clock_hours": clock["clock_hours"],
                     "preserved_classes": wanted,
                     "preserved_until": {item["log_class"]: item["until"]
                                         for item in applied},
                     "provision_ref": provision_ref,
                     "provision_state": provision_state,
                     "provision_version": provision_version,
                     "organisation_id": actor.acting_org_id,
                     "qualification_state": "UNDETERMINED"})
    return _with_qualification(store, _incident_or_404(store, incident_id))


def qualify_incident(store: Store, actor: Actor, incident_id, *,
                     state, criteria=None, basis_ref="",
                     assessed_by_person=None) -> dict:
    """Decide whether an incident is *qualifying* — and record why.

    A20 opens with "a qualifying cyber incident", which presumes somebody decided
    that it qualifies.  Three states are possible and two of them need a reason
    on the record:

    * ``QUALIFYING`` — at least one criterion was met; the clock stands as it was
      (a determination never moves a deadline that already started);
    * ``NOT_QUALIFYING`` — a ``basis_ref`` is mandatory, because "we decided this
      does not count" is the sentence that most needs a signature;
    * ``UNDETERMINED`` — the default, and it is not a way out: an incident cannot
      be closed *without* its notification unless a decision says no duty arose.
    """
    auth.check_action(store, actor, "incident_manage")
    row = _incident_or_404(store, incident_id)
    if row["status"] == "closed":
        raise ApiError(409, "INCIDENT_NOT_OPEN",
                       "A closed incident's assessment is not re-opened; the "
                       "closure stands with the assessment it was closed on.",
                       closed_at=row["closed_at"],
                       qualification_state=row["qualification_state"],
                       next_actions=["RAISE_A_NEW_INCIDENT"])
    state_key = str(state or "").strip().upper()
    if state_key not in QUALIFICATION_STATES:
        raise validation("state is not a recognised qualification.",
                         code="QUALIFICATION_UNKNOWN",
                         allowed=list(QUALIFICATION_STATES))
    chosen = sorted({str(c).strip().upper() for c in (criteria or []) if str(c).strip()})
    unknown = [c for c in chosen if c not in CRITERIA]
    if unknown:
        raise validation("A criterion is not recognised.",
                         code="CRITERION_UNKNOWN", criterion=unknown[0],
                         allowed=list(CRITERIA))
    basis = str(basis_ref or "").strip()
    if state_key == "QUALIFYING" and not chosen:
        raise ApiError(422, "CRITERION_REQUIRED",
                       "A qualifying determination must name the criterion "
                       "that was met.",
                       next_actions=["NAME_THE_CRITERION"])
    if state_key == "NOT_QUALIFYING" and not basis:
        raise missing_basis("basis_ref (why no duty arises)")
    if state_key == "UNDETERMINED" and basis:
        raise validation("An undetermined assessment cannot carry a basis.",
                         code="BASIS_ON_UNDETERMINED")
    assessed_at = now_iso()
    person = assessed_by_person or actor.person_id
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO incident_qualifications(id,incident_id,state,"
            "criteria_json,basis_ref,assessed_by_person,assessed_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (new_id("IQF"), incident_id, state_key, json.dumps(chosen), basis,
             person, assessed_at, assessed_at))
        conn.execute(
            "UPDATE incident_clocks SET qualification_state=?, "
            "qualification_basis_ref=? WHERE id=?",
            (state_key, basis, incident_id))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=row["project_id"], actor_person_id=actor.person_id,
            action="INCIDENT_QUALIFIED", entity_type="incident_clock",
            entity_id=incident_id,
            payload={"kind": row["kind"], "state": state_key,
                     "criteria": chosen, "basis_ref": basis,
                     "assessed_by_person": person,
                     # The clock is not touched by a determination.
                     "due_at": row["due_at"], "noticed_at": row["noticed_at"]})
    return _with_qualification(store, _incident_or_404(store, incident_id))


def _with_qualification(store: Store, row: dict) -> dict:
    out = _public(row)
    latest = store.q1(
        "SELECT * FROM incident_qualifications WHERE incident_id=? "
        "ORDER BY created_at DESC, rowid DESC", (row["id"],))
    if latest:
        out["criteria"] = json.loads(latest["criteria_json"] or "[]")
        out["assessed_by_person"] = latest["assessed_by_person"]
        out["assessed_at"] = latest["assessed_at"]
        out["qualification_basis"] = latest["basis_ref"]
    else:
        out["criteria"] = []
        out["assessed_by_person"] = ""
        out["assessed_at"] = ""
        out["qualification_basis"] = ""
    out["qualifying"] = out["qualification_state"] == "QUALIFYING"
    return out


def qualification_history(store: Store, incident_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM incident_qualifications WHERE incident_id=? "
        "ORDER BY created_at, rowid", (incident_id,))]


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
    no_duty = (row["status"] != "notified"
               and row["qualification_state"] == "NOT_QUALIFYING"
               and (row["qualification_basis_ref"] or "").strip())
    if row["status"] != "notified" and not no_duty:
        raise ApiError(409, "NOTIFICATION_MISSING",
                       "An incident cannot be closed before its own "
                       "notification is on record — unless a recorded "
                       "assessment says no duty arose.",
                       kind=row["kind"], due_at=row["due_at"],
                       qualification_state=row["qualification_state"],
                       next_actions=["NOTIFY_THEN_CLOSE",
                                     "RECORD_A_NOT_QUALIFYING_ASSESSMENT"])
    text = _check_note(note) if str(note or "").strip() else ""
    closure_kind = "NO_DUTY" if no_duty else "NOTIFIED"
    with store.tx() as conn:
        conn.execute(
            "UPDATE incident_clocks SET status='closed', closure_ref=?, "
            "closed_at=?, closed_by_person=?, note=?, closure_kind=? WHERE id=?",
            (ref, now_iso(), actor.person_id,
             (text or row["note"])[:_MAX_NOTE], closure_kind, incident_id))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=row["project_id"], actor_person_id=actor.person_id,
            action="INCIDENT_CLOSED", entity_type="incident_clock",
            entity_id=incident_id,
            payload={"kind": row["kind"], "closure_ref": ref,
                     "closure_kind": closure_kind,
                     "qualification_state": row["qualification_state"],
                     "qualification_basis_ref":
                         row["qualification_basis_ref"] or "",
                     "notified": bool(row["notified_at"])})
    out = _with_qualification(store, _incident_or_404(store, incident_id))
    others = [item["incident_id"] for item in list_incidents(store, status="open")]
    out["still_open"] = others
    out["closed_only_this"] = others and incident_id not in others
    out["other_workflows_untouched"] = [
        {"incident_id": item["incident_id"], "kind": item["kind"],
         "status": item["status"], "due_at": item["due_at"]}
        for item in list_incidents(store)
        if item["incident_id"] in others]
    return out


def _visible(store: Store, actor: Actor, row) -> bool:
    """Whether this actor may see this incident at all (PR-39 disclosure).

    Owner organisation first: before this rule the listing had no owner and any
    reader with ``search`` saw every organisation's incidents.  A party to the
    project may also see it, because the incident is about their case.
    """
    if actor is None:
        return True
    row = dict(row)
    owner = row.get("organisation_id")
    if owner and owner == actor.acting_org_id:
        return True
    project_id = row.get("project_id")
    if project_id:
        project = store.q1("SELECT * FROM projects WHERE id=?", (project_id,))
        if project and auth.can_access_project(store, actor, project):
            return True
    if not owner and not project_id:
        # A legacy row with no owner is visible to the organisation that holds
        # the management action, and concealed from everybody else.
        return "incident_manage" in (actor.roles or set())
    return False


def _allowed_classes(actor: Actor) -> set:
    if actor is None:
        return set(FIELD_CLASSES)
    allowed = set()
    for role in (actor.roles or set()):
        allowed |= ROLE_CLASSES.get(role, set())
    return allowed


def disclose_incident(store: Store, actor: Actor, incident_id) -> dict:
    """The incident as this role may see it, with what was withheld named.

    Redaction is per field class, and every withheld class is listed with the
    reason and the roles that would see it — a reader is told what they are not
    being shown rather than being handed a silently shorter record (PR-27/PR-39).
    """
    row = _incident_or_404(store, incident_id)
    if not _visible(store, actor, row):
        raise concealed_not_found()
    auth.check_action(store, actor, "search")
    full = _with_qualification(store, row)
    allowed = _allowed_classes(actor)
    out = {}
    withheld = []
    for field_class, fields in FIELD_CLASSES.items():
        for field in fields:
            if field in full and field_class in allowed:
                out[field] = full[field]
        if field_class not in allowed:
            present = [f for f in fields if f in full]
            if present:
                withheld.append({
                    "field_class": field_class, "fields": present,
                    "reason": CLASS_REASONS.get(field_class,
                                                "Restricted by role."),
                    "visible_to": sorted(r for r, classes in ROLE_CLASSES.items()
                                         if field_class in classes)})
    out["redactions"] = withheld
    out["role_classes"] = sorted(allowed)
    out["complete"] = not withheld
    return out


def disclosure_matrix() -> dict:
    """The rule itself, as data: which role sees which class of incident field."""
    return {"classes": {name: list(fields) for name, fields in FIELD_CLASSES.items()},
            "roles": {role: sorted(classes) for role, classes in
                      sorted(ROLE_CLASSES.items())},
            "reasons": dict(CLASS_REASONS)}


def list_incidents(store: Store, *, status=None, kind=None,
                   project_id=None, actor=None) -> list:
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
    rows = [row for row in store.q(sql, tuple(params))
            if _visible(store, actor, row)]
    if actor is None:
        return [_with_qualification(store, row) for row in rows]
    # A listing is a partial view by construction: it shows the classes this
    # role may see and says how many were withheld, without repeating the
    # per-field reasons in every row.
    allowed = _allowed_classes(actor)
    out = []
    for row in rows:
        full = _with_qualification(store, row)
        visible = {field: value for field_class, fields in FIELD_CLASSES.items()
                   if field_class in allowed
                   for field, value in ((f, full[f]) for f in fields if f in full)}
        visible["withheld_classes"] = sorted(
            name for name in FIELD_CLASSES
            if name not in allowed and any(f in full for f in FIELD_CLASSES[name]))
        out.append(visible)
    return out


def get_incident(store: Store, incident_id) -> dict:
    return _public(_incident_or_404(store, incident_id))


# -------------------------------------------------------------- the clocks --
def clock_view(store: Store, at=None, *, actor=None) -> dict:
    """Every incident with the time it has left, and each kind's own state."""
    at_dt = _dt(at)
    items = []
    for row in list_incidents(store, actor=actor):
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
        item = {**row, "remaining_seconds": remaining,
                "overdue": state == "OVERDUE", "state": state,
                "due_in": _span(remaining)}
        if row.get("qualification_state") == "UNDETERMINED" \
                and row["status"] != "closed":
            # An undetermined incident is not "no duty": it is undecided, and
            # the view must not let a reader assume otherwise.
            item["qualification_flag"] = "NOT_YET_ASSESSED"
        elif row.get("qualification_state") == "NOT_QUALIFYING" \
                and row["status"] != "closed":
            item["qualification_flag"] = "NO_DUTY_RECORDED"
        items.append(item)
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
            "unassessed": sum(1 for item in mine
                              if item.get("qualification_state") == "UNDETERMINED"
                              and item["status"] != "closed"),
            "no_duty": sum(1 for item in mine
                           if item.get("qualification_state") == "NOT_QUALIFYING"
                           and item["status"] != "closed"),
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
def preservation(store: Store, at=None, *, log_class=None) -> dict:
    """What preservation keeps, and until when — from the recorded windows.

    The windows are the ones recorded when each incident was raised (its own
    obligation versions), not today's declarations, and they outlive the
    incident: closing an incident ends the response, not the retention.  A
    disposal attempt against a class with a live window is refused
    (:func:`request_log_disposal`).
    """
    at_dt = _dt(at)
    rows = [dict(r) for r in store.q(
        "SELECT * FROM incident_preservation ORDER BY incident_id, log_class")]
    if log_class:
        rows = [r for r in rows if r["log_class"] == log_class]
    by_incident: dict = {}
    for row in rows:
        incident = store.q1("SELECT * FROM incident_clocks WHERE id=?",
                            (row["incident_id"],))
        if incident is None:
            continue
        until = _dt(row["until"])
        remaining = int((until - at_dt).total_seconds())
        entry = {"log_class": row["log_class"], "days": row["days"],
                 "basis_ref": row["basis_ref"], "until": row["until"],
                 "obligation_version_id": row["obligation_version_id"],
                 "obligation_version": row["obligation_version"],
                 "resolution": row["resolution"],
                 "effective_from": row["effective_from"],
                 "remaining_seconds": remaining,
                 "state": "ACTIVE" if remaining > 0 else "WINDOW_CLOSED"}
        item = by_incident.setdefault(row["incident_id"], {
            "incident_id": row["incident_id"], "kind": incident["kind"],
            "noticed_at": incident["noticed_at"],
            "incident_status": incident["status"],
            "qualification_state": incident["qualification_state"],
            "classes": []})
        item["classes"].append(entry)
    items = list(by_incident.values())
    # An incident raised before windows were recorded still answers from the
    # current declarations, and says which route it took.
    recorded = set(by_incident)
    for item in list_incidents(store, status="open"):
        if item["incident_id"] in recorded:
            continue
        kept = []
        for class_name in item["preserved_classes"]:
            resolved = log_obligation_at(store, class_name, item["noticed_at"])
            if not resolved["applicable"]:
                kept.append({"log_class": class_name,
                             "state": "NO_DECLARED_RETENTION"})
                continue
            until = _dt(item["noticed_at"]) + timedelta(days=resolved["days"])
            kept.append({"log_class": class_name, "days": resolved["days"],
                         "basis_ref": resolved["basis_ref"],
                         "version": resolved["version"],
                         "resolution": "CURRENT_OBLIGATION",
                         "until": iso_z(until),
                         "remaining_seconds": int((until - at_dt).total_seconds()),
                         "state": "ACTIVE" if until > at_dt else "WINDOW_CLOSED"})
        items.append({"incident_id": item["incident_id"], "kind": item["kind"],
                      "noticed_at": item["noticed_at"],
                      "incident_status": item["status"],
                      "qualification_state": item["qualification_state"],
                      "classes": kept})
    active = [item for item in items
              if any(c.get("state") == "ACTIVE" for c in item["classes"])]
    return {"as_of": iso_z(at_dt), "items": items, "active": bool(active),
            "active_classes": sorted({c["log_class"] for item in active
                                      for c in item["classes"]
                                      if c.get("state") == "ACTIVE"}),
            "note": ("Windows are the ones recorded with each incident and are "
                     "not recomputed from today's declarations.")}


def preservation_blockers(store: Store, log_class, at=None) -> list:
    """Which incidents keep a class alive at an instant."""
    view = preservation(store, at, log_class=log_class)
    out = []
    for item in view["items"]:
        for entry in item["classes"]:
            if entry["log_class"] != log_class or entry.get("state") != "ACTIVE":
                continue
            out.append({"incident_id": item["incident_id"],
                        "kind": item["kind"], "until": entry["until"],
                        "basis_ref": entry.get("basis_ref") or "",
                        "days": entry.get("days")})
    return out


def request_log_disposal(store: Store, actor: Actor, *, log_class,
                         basis_ref, at=None) -> dict:
    """Dispose of a class of logs — refused while an incident preserves it.

    Preservation is enforced rather than displayed: a refusal is recorded with
    the incidents that hold the class and the instant their windows close, so a
    later attempt knows what it is waiting for.
    """
    class_key = str(log_class or "").strip()
    if class_key not in {row["log_class"] for row in log_obligations(store)}:
        raise validation("log_class is not a recognised log class.",
                         code="LOG_CLASS_UNKNOWN",
                         allowed=sorted({row["log_class"]
                                         for row in log_obligations(store)}))
    basis = str(basis_ref or "").strip()
    if not basis:
        raise missing_basis("basis_ref (why this material may go)")
    auth.check_action(store, actor, "retention_admin")
    blockers = preservation_blockers(store, class_key, at)
    outcome = "REFUSED" if blockers else "TAKEN"
    disposal_id = new_id("LGD")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO log_disposals(id,log_class,basis_ref,outcome,"
            "blocking_json,organisation_id,attempted_by_person,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (disposal_id, class_key, basis, outcome,
             json.dumps(blockers, sort_keys=True), actor.acting_org_id,
             actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id,
            action="LOG_DISPOSAL_ATTEMPTED", entity_type="log_disposal",
            entity_id=disposal_id,
            payload={"log_class": class_key, "outcome": outcome,
                     "basis_ref": basis,
                     "blocking_incidents": [b["incident_id"] for b in blockers]})
    if blockers:
        raise ApiError(422, "PRESERVATION_ACTIVE",
                       "That log class is preserved by an open or recent "
                       "incident; it cannot be disposed of until every window "
                       "has closed.",
                       disposal_id=disposal_id, log_class=class_key,
                       blocking_incidents=blockers,
                       next_actions=["WAIT_FOR_THE_WINDOW_TO_CLOSE"])
    return {"disposal_id": disposal_id, "log_class": class_key,
            "basis_ref": basis, "outcome": outcome, "blocking_incidents": []}


def log_disposals(store: Store, *, log_class=None) -> list:
    sql = "SELECT * FROM log_disposals"
    params: tuple = ()
    if log_class:
        sql += " WHERE log_class=?"
        params = (log_class,)
    return [dict(r) for r in store.q(sql + " ORDER BY created_at, id", params)]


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
def snapshot(store: Store, at=None, *, actor=None) -> dict:
    clocks = clock_view(store, at, actor=actor)
    view = provisions(store, at)
    minimisation = minimisation_scan(store)
    obligations = log_obligations(store)
    kept = preservation(store, at)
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
    unassessed = [item["incident_id"] for item in open_items
                  if item.get("qualification_state") == "UNDETERMINED"]
    return {"checked_at": clocks["as_of"], "state": state,
            "clocks": clocks["items"], "workflows": clocks["workflows"],
            "separated": True, "preservation": kept,
            "unassessed_incidents": unassessed,
            "disclosure": ({"scoped_to_actor": True,
                            "role_classes": sorted(_allowed_classes(actor))}
                           if actor is not None else
                           {"scoped_to_actor": False, "system_view": True}),
            "provisions": view, "log_obligations": obligations,
            "minimisation": minimisation, "summary": summary}


# ------------------------------------------------------------------ A20 -----
def a20_replay(store: Store) -> dict:  # pragma: no cover - used by the CLI
    """PR-39/A20 from zero on a throwaway store.

    A qualifying cyber incident is noticed at 14:00 IST, so its six hours end at
    20:00 IST.  An environmental notice raised at the same instant is due at that
    instant — there is no arithmetic that turns "immediately" into a window.  The
    two are separate rows: notifying and closing the cyber incident leaves the
    environmental notice open, and the closure reports it as still open.
    """
    from .seed import FARAH, KABIR, seed_demo

    if not store.q1("SELECT id FROM projects LIMIT 1"):
        seed_demo(store)

    admin = _cli_actor(store, FARAH, "ORG-EPC-DEMO")
    records = _cli_actor(store, KABIR, "ORG-UTIL-DEMO")
    project = store.q1("SELECT id FROM projects WHERE programme='IN-MH-TTC-DEMO'")
    project_id = project["id"] if project else None
    noticed_ist = "2026-12-27T14:00:00+05:30"
    noticed = _dt(noticed_ist)

    cyber = raise_incident(store, admin, kind="cyber", project_id=project_id,
                           noticed_at=noticed_ist, notice_channel="phone",
                           note="Phishing mail on the commissioning laptop "
                                "(fictional).")
    environmental = raise_incident(store, admin, kind="environmental",
                                   project_id=project_id,
                                   noticed_at=noticed_ist,
                                   note="Sulphur smell at the boundary drain "
                                        "(fictional).")
    qualified = qualify_incident(store, admin, cyber["incident_id"],
                                 state="QUALIFYING",
                                 criteria=["UNAUTHORISED_ACCESS",
                                           "THIRD_PARTY_DEPENDENCY"],
                                 basis_ref="CERT-In advisory AD-1 (fictional).")

    def in_ist(value):
        return _dt(value).astimezone(IST).strftime("%Y-%m-%d %H:%M IST")

    notified = notify_incident(
        store, admin, cyber["incident_id"],
        notification_ref="CERT-In portal reference F-20 (fictional)",
        channel="portal", notified_at=iso_z(noticed + timedelta(hours=3)))
    closed = close_incident(store, admin, cyber["incident_id"],
                            closure_ref="Closure note CN-20 (fictional)",
                            note="Mailbox isolated; staff briefed (fictional).")
    after = clock_view(store, at=iso_z(noticed + timedelta(hours=4)))
    kept = preservation(store, at=iso_z(noticed))
    # Retention is versioned and dated: re-declaring the class afterwards does
    # not move a window that has already begun.
    later = declare_log_obligation(store, records, log_class="security_log",
                                   days=30,
                                   basis_ref="Shortened note SL-9 (fictional).")
    kept_after = preservation(store, at=iso_z(noticed))
    disclosure = {
        role: sorted(set().union(*[ROLE_CLASSES.get(r, set())
                                   for r in (role,)]))
        for role in ("records_officer", "field_reporter", "support")}
    # An incident cannot be closed without a duty decision or a notification.
    unassessed = raise_incident(store, admin, kind="cyber",
                                project_id=project_id, noticed_at=noticed_ist,
                                note="Second report, not yet assessed (fictional).")
    refusal = None
    try:
        close_incident(store, admin, unassessed["incident_id"],
                       closure_ref="Closure CN-21 (fictional)")
    except ApiError as error:
        refusal = {"code": error.code}
    blocked = None
    try:
        request_log_disposal(store, records, log_class="operations_log",
                             basis_ref="Routine clear-out (fictional).")
    except ApiError as error:
        blocked = {"code": error.code,
                   "blocking": [b["incident_id"] for b in
                                (error.extra or {}).get("blocking_incidents", [])]}
    return {
        "noticed": {"ist": in_ist(cyber["noticed_at"]),
                    "utc": cyber["noticed_at"]},
        "cyber": {**cyber, "due_ist": in_ist(cyber["due_at"])},
        "environmental": {**environmental,
                          "due_ist": in_ist(environmental["due_at"])},
        "qualified": qualified,
        "notified": notified,
        "closed": closed,
        "after_close": {"open": [item["incident_id"] for item in after["items"]
                                 if item["status"] != "closed"],
                        "workflows": after["workflows"]},
        "preservation": kept,
        "preservation_after_redeclaration": kept_after,
        "redeclared": later,
        "disclosure": disclosure,
        "close_without_duty_refused": refusal,
        "disposal_blocked": blocked,
        "snapshot": snapshot(store, at=iso_z(noticed + timedelta(hours=4))),
    }


def _print_a20(result: dict) -> None:  # pragma: no cover - used by the CLI
    cyber, environmental = result["cyber"], result["environmental"]
    print("noticed:", result["noticed"]["ist"], f"({result['noticed']['utc']})")
    print(f"cyber          due {cyber['due_ist']}  "
          f"({cyber['clock_hours']:.0f}h)  state {cyber['status']}")
    print(f"environmental  due {environmental['due_ist']}  immediate  "
          f"state {environmental['status']}")
    print("assessment:", result["qualified"]["qualification_state"],
          result["qualified"]["criteria"])
    notified = result["notified"]
    print("notified:", notified["notification_ref"],
          "late" if notified["late"] else "within the six hours")
    closed = result["closed"]
    print("closed cyber:", closed["closure_kind"],
          "| still open:", closed["still_open"])
    still_open = result["after_close"]["open"]
    print("environmental after the cyber closure:",
          "open" if environmental["incident_id"] in still_open else "closed",
          f"(id {environmental['incident_id']})")
    for kind, flow in result["after_close"]["workflows"].items():
        print(f"  workflow {kind}: {flow['open']} open, {flow['overdue']} "
              f"overdue, {flow['closed']} closed")
    kept = result["preservation"]
    classes = {c["log_class"]: c for item in kept["items"]
               for c in item["classes"]}
    print("preservation:", ", ".join(sorted(classes)),
          "| active:", kept["active"])
    again = result["preservation_after_redeclaration"]
    same = {c["log_class"]: c["until"] for item in again["items"]
            for c in item["classes"]}
    print("  after a later 30-day re-declaration, windows unchanged:",
          all(same[c] == classes[c]["until"] for c in classes if c in same))
    print("disclosure:", {role: len(classes_) for role, classes_
                          in result["disclosure"].items()},
          "(field classes visible per role)")
    print("close without a notification or a no-duty decision ->",
          result["close_without_duty_refused"])
    print("dispose of a preserved class ->", result["disposal_blocked"])
    snap = result["snapshot"]
    print("state:", snap["state"], "| separated:", snap["separated"],
          "| unassessed:", len(snap["unassessed_incidents"]))
    print("result:", snap["summary"])


# ---------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python3 -m app.incidents")
    parser.add_argument("command", nargs="?",
                        choices=["status", "raise", "notify", "close",
                                 "provisions", "qualify", "disposal", "a20"],
                        default="status")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--db", default="data/pilot.db")
    parser.epilog = ("`a20` replays the acceptance sequence; pass --db :memory: "
                     "for a throwaway run.")
    parser.add_argument("--kind", default="cyber", choices=sorted(CLOCKS))
    parser.add_argument("--noticed-at", default=None)
    parser.add_argument("--ref", default="")
    parser.add_argument("--channel", default="portal")
    parser.add_argument("--project", default=None)
    parser.add_argument("--state", default="QUALIFYING")
    parser.add_argument("--days", type=int, default=0)
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    from .seed import seed_demo
    if args.command == "a20" and args.db == "data/pilot.db":
        args.db = ":memory:"      # the replay is from zero, never into the pilot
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
        elif args.command == "qualify":
            out = qualify_incident(store, actor, args.target or "",
                                   state=args.state, basis_ref=args.ref,
                                   criteria=["UNAUTHORISED_ACCESS"]
                                   if args.state == "QUALIFYING" else [])
        elif args.command == "disposal":
            out = request_log_disposal(store, actor, log_class=args.kind
                                       if args.kind in {"security_log",
                                                        "access_log",
                                                        "operations_log",
                                                        "notification_log",
                                                        "export_log"}
                                       else "security_log",
                                       basis_ref=args.ref)
        elif args.command == "provisions":
            out = provisions(store)
        elif args.command == "a20":
            out = a20_replay(store)
        else:
            out = snapshot(store)
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}",
              file=sys.stderr)
        return 2
    if args.command == "a20":
        if args.json:
            print(json.dumps(out, indent=2, sort_keys=True, default=str))
        else:
            _print_a20(out)
        return 0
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
    if args.command in {"raise", "notify", "close", "qualify", "disposal"}:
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
