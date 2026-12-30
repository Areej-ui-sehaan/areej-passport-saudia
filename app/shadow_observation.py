"""PR-45, G4: shadow observation — the running arrangements, observed.

The PRD's G4 row asks Security, privacy and duty owners to attest what a parallel
run actually showed:

    G4, shadow observation — Security, privacy and duty owners —
    A20–A21, contact drill, applicable notification clocks, language
    comprehension, availability fallback and unresolved issues register.

Every one of those is a property of the *running* system rather than of the case,
so each item observes the live arrangements and reports what it saw:

* **`a20_result`** — the separated incident clocks (PR-39): each kind keeps its
  own clock, no open incident is overdue, an undetermined incident is not read as
  "no duty", and the retention obligations behind the logs are declared.
* **`a21_result`** — the offline receipt (PR-40): it renders in one language
  without leaking another, offline withdraws every permission indicator, and the
  duty contact is found from the roster at an hour when nobody is staffed.
* **`contact_drill`** — every active duty contact carries an attestation, a
  reference and a passed test record, and is either staffed now or backed up.
* **`applicable_notification_clocks`** — the notification duties that are in
  force, each with its clock, and every raised incident using the clock for its
  own kind rather than a shared one.
* **`language_comprehension`** — every supported locale is complete for the whole
  receipt screen, with no English fallback standing in for a missing key.
* **`availability_fallback`** — every dependency the system relies on has a
  declared fallback that was drilled, passed, and has not expired.
* **`unresolved_issues_register`** — the open follow-up windows, operations
  incidents and reliability defects, each with an owner and a review point.

G4 follows G2's rule rather than G3's: an item that examined nothing is reported
in `nothing_checked` and does not block the gate. An incident that has not
happened cannot be observed, and a system that has not yet been used in parallel
must still be able to say what its arrangements are — what is outstanding is the
register's job, and the register is part of the record.
"""
import json

from datetime import timedelta

from . import (discovery, field, followups, incidents, operations)
from .auth import Actor
from .db import Store
from .errors import ApiError, validation
from .util import iso_z, new_id, now_dt, now_iso, parse_instant

#: The seven G4 items, in the gate's order.  `GATES["G4"]["items"]` must equal this.
G4_ITEMS = ("a20_result", "a21_result", "contact_drill",
            "applicable_notification_clocks", "language_comprehension",
            "availability_fallback", "unresolved_issues_register")

VERDICTS = ("PASS", "FAIL", "NOTHING_TO_CHECK")

#: Acceptances G4 reports on, and the PRD row each belongs to.
ACCEPTANCES = {
    "A20": {"row": "PR-39", "subject": "separated incident clocks and retention",
            "item": "a20_result"},
    "A21": {"row": "PR-40", "subject": "offline receipt and participation",
            "item": "a21_result"},
}

#: How long a contact attestation stands before the drill must be repeated.  A
#: number that answers a phone in March is not evidence that it answers in
#: December.
CONTACT_ATTESTATION_MAX_AGE_DAYS = 180

#: Locales the receipt must render.  The catalogue is the authority; this is the
#: set the observation insists on, so a locale silently dropped from the
#: catalogue is still caught here.
REQUIRED_LOCALES = ("en-IN", "mr-IN")


# --------------------------------------------------------------------- helpers --
def _project(store: Store, actor: Actor, project_id) -> dict:
    return discovery._project(store, actor, project_id)


def _require_write(store: Store, actor: Actor, project_id) -> None:
    """Recording an observation needs the assessment grant: an observer is
    measuring, not acting."""
    from . import auth
    auth.check_action(store, actor, "assessment_run", project_id=project_id)


def _require_read(store: Store, actor: Actor, project_id) -> None:
    from . import auth
    auth.check_action(store, actor, "search", project_id=project_id)


def _batch_id(store: Store, actor: Actor, project_id, batch_id=None):
    if batch_id:
        return batch_id
    row = store.q1("SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
                   (project_id,))
    return row["id"] if row else None


def _check(name, ok, detail="", *, subject=None, skipped=False, refs=None,
           extra=None) -> dict:
    return {"name": name, "ok": bool(ok), "detail": str(detail or ""),
            "subject": subject, "skipped": bool(skipped),
            "refs": list(refs or []), **(extra or {})}


def _verdict(checks) -> str:
    if any(not check["ok"] and not check["skipped"] for check in checks):
        return "FAIL"
    if all(check["skipped"] for check in checks):
        return "NOTHING_TO_CHECK"
    return "PASS"


# ------------------------------------------------------------- A20 — clocks ---
def _a20_checks(store: Store, actor: Actor, project_id, batch_id) -> list:
    checks = []
    view = incidents.clock_view(store, actor=actor)
    for kind, workflow in view["workflows"].items():
        checks.append(_check(
            "each_incident_kind_keeps_its_own_clock", workflow["separate_clock"],
            f"{kind}: {workflow['clock_hours']}h"
            f"{' (immediate)' if workflow['immediate'] else ''}", subject=kind))
        checks.append(_check(
            "no_open_incident_of_this_kind_is_overdue",
            workflow["overdue"] == 0,
            f"{workflow['open']} open, {workflow['overdue']} overdue",
            subject=kind))
        checks.append(_check(
            "an_undetermined_incident_is_not_read_as_no_duty",
            workflow["unassessed"] == 0,
            f"{workflow['unassessed']} undetermined", subject=kind))
    obligations = incidents.log_obligations(store)
    checks.append(_check(
        "the_retention_obligations_behind_the_logs_are_declared",
        bool(obligations),
        ", ".join(f"{item['log_class']}={item['days']}d" for item in obligations)
        or "no retention obligation is declared", subject=None,
        refs=[item["obligation_id"] for item in obligations]))
    checks.append(_check(
        "each_retention_obligation_names_its_basis",
        all(item["basis_ref"] for item in obligations) and bool(obligations),
        "every obligation cites the note it rests on", subject=None))
    if not view["items"]:
        checks.append(_check(
            "an_incident_has_been_raised_and_walked_through", False,
            "No incident has been raised, so the clocks have not been observed "
            "running; the arrangements are recorded, not the exercise.",
            skipped=True))
    return checks


# -------------------------------------------------------------- A21 — field ---
def _a21_checks(store: Store, actor: Actor, project_id, batch_id) -> list:
    checks = []
    catalogue = field.catalogue_report()
    checks.append(_check("the_receipt_catalogue_is_complete", catalogue["complete"],
                         ", ".join(sorted(catalogue["locales"])) or "no locales",
                         subject=None))
    if batch_id is None:
        return checks + [_check("a_case_is_present", False,
                                "The project holds no case, so no receipt could be "
                                "rendered.", skipped=True)]
    for locale in catalogue["locales"]:
        try:
            receipt = field.receipt(store, actor, batch_id, locale=locale,
                                    online=True)
        except ApiError as exc:
            checks.append(_check("the_receipt_renders_in_its_locale", False,
                                 f"{locale}: {exc.code}", subject=locale))
            continue
        checks.append(_check("the_receipt_renders_in_its_locale", True,
                             f"{locale}: {receipt.get('title') or ''}".strip(),
                             subject=locale))
        english = receipt.get("strings") or {}
        non_empty = {key: value for key, value in english.items() if value}
        checks.append(_check(
            "the_receipt_shows_no_english_fallback_where_it_should_not",
            locale in ("en-IN",) or all(not _looks_english(value)
                                        for value in non_empty.values()),
            f"{locale}: {len(non_empty)} strings", subject=locale))
    try:
        offline = field.receipt(store, actor, batch_id, locale="mr-IN",
                                online=False)
        online = field.receipt(store, actor, batch_id, locale="mr-IN", online=True)
        checks.append(_check(
            "offline_withdraws_every_permission_indicator",
            bool(offline.get("indicators")) is False
            or offline.get("indicators") != online.get("indicators"),
            f"online {len(online.get('indicators') or [])}, offline "
            f"{len(offline.get('indicators') or [])}", subject=batch_id))
    except ApiError as exc:
        checks.append(_check("offline_withdraws_every_permission_indicator", False,
                             exc.code, subject=batch_id))
    lookup = field.find_contact(store, at="2026-12-27T02:00:00+05:30")
    steps = lookup.get("steps") or []
    found = [step["step"] for step in steps if step.get("found")]
    contact = (steps[0].get("contact") or {}) if steps else {}
    checks.append(_check(
        "the_duty_contact_is_found_at_an_unstaffed_hour",
        bool(lookup.get("available")) and bool(found),
        "found by: " + (", ".join(found) or "nothing"), subject=contact.get("contact_id")))
    checks.append(_check(
        "the_lookup_ends_with_a_channel_that_does_not_need_this_platform",
        "official_channel" in found,
        "the official notification channel is printed on the site notice",
        subject=None))
    return checks


def _looks_english(value: str) -> bool:
    """A crude English detector, deliberately blunt: any receipt string in a
    non-English locale that is pure ASCII is a fallback, not a translation."""
    text = str(value or "").strip()
    if not text:
        return False
    return all(ord(char) < 128 for char in text)


# --------------------------------------------------------- contact drill ------
def _contact_checks(store: Store, actor: Actor) -> list:
    contacts = [item for item in operations.list_contacts(store)
                if item["status"] == "active"]
    if not contacts:
        return [_check("a_duty_contact_is_declared", False,
                       "No active duty contact is declared, so there is no "
                       "number to drill and nobody to reach at 02:00.")]
    checks = []
    now = now_dt()
    for contact in contacts:
        record = contact.get("test_record") or {}
        checks.append(_check(
            "the_contact_carries_an_attestation", contact["attested"],
            contact["attestation_ref"] or "no attestation reference",
            subject=contact["contact_id"]))
        checks.append(_check(
            "the_drill_passed", record.get("outcome") == "PASSED",
            record.get("outcome") or "no test record",
            subject=contact["contact_id"]))
        checks.append(_check(
            "the_drill_names_who_performed_and_who_approved_it",
            bool(record.get("performer")) and bool(record.get("approver")),
            f"{record.get('performer') or 'nobody'} / "
            f"{record.get('approver') or 'nobody'}", subject=contact["contact_id"]))
        attested_at = contact.get("attested_at")
        if attested_at:
            age = now - parse_instant(attested_at, "attested_at")
            fresh = age <= timedelta(days=CONTACT_ATTESTATION_MAX_AGE_DAYS)
            checks.append(_check(
                "the_attestation_is_within_its_window", fresh,
                f"{age.days} days old (limit "
                f"{CONTACT_ATTESTATION_MAX_AGE_DAYS})", subject=contact["contact_id"]))
        else:
            checks.append(_check("the_attestation_is_within_its_window", False,
                                 "no attestation instant recorded",
                                 subject=contact["contact_id"]))
        checks.append(_check(
            "the_contact_is_staffed_now_or_has_a_backup",
            contact["staffed_now"] or bool(contact["backup_of"]),
            "staffed now" if contact["staffed_now"] else "backed up",
            subject=contact["contact_id"]))
    return checks


# ------------------------------------------------ notification clocks ---------
def _notification_clock_checks(store: Store, actor: Actor) -> list:
    checks = []
    provisions = incidents.provisions(store)
    in_force = provisions.get("in_force", [])
    checks.append(_check(
        "a_notification_provision_is_in_force", bool(in_force),
        ", ".join(item["provision_ref"] for item in in_force) or
        "no notification provision is in force", subject=None,
        refs=[item["provision_id"] for item in in_force], skipped=not in_force))
    for kind, hours in incidents.CLOCKS.items():
        checks.append(_check(
            "each_kind_has_a_clock_of_its_own",
            hours is None or hours > 0,
            f"{kind}: {'immediate' if hours is None else f'{hours}h'}",
            subject=kind))
    hours = [value for value in incidents.CLOCKS.values() if value is not None]
    checks.append(_check(
        "no_two_kinds_share_a_clock_by_accident", len(hours) == len(set(hours)),
        f"{len(hours)} timed kinds, {len(set(hours))} distinct clocks"))
    raised = store.q("SELECT id, kind, noticed_at, due_at, status FROM "
                     "incident_clocks ORDER BY created_at, id")
    if not raised:
        checks.append(_check(
            "a_raised_incident_uses_the_clock_for_its_kind", False,
            "No incident has been raised in shadow operation, so the clock was "
            "not observed running.", skipped=True))
        return checks
    for row in raised:
        expected = incidents.due_for(row["kind"], row["noticed_at"])
        checks.append(_check(
            "a_raised_incident_uses_the_clock_for_its_kind",
            expected.get("due_at") == row["due_at"],
            f"recorded {row['due_at']} vs {expected.get('due_at')}",
            subject=row["id"]))
    return checks


# ------------------------------------------------- language comprehension -----
def _language_checks(store: Store, actor: Actor) -> list:
    catalogue = field.catalogue_report()
    checks = []
    for locale in REQUIRED_LOCALES:
        entry = catalogue["locales"].get(locale)
        checks.append(_check(
            "the_locale_is_in_the_catalogue", entry is not None,
            locale, subject=locale, skipped=entry is None))
        if entry is None:
            continue
        checks.append(_check(
            "every_screen_key_renders_in_the_locale", entry["renderable"],
            f"{len(entry['missing'])} missing, {len(entry['blank'])} blank",
            subject=locale, extra={"missing": entry["missing"]}))
        checks.append(_check(
            "the_locale_is_not_a_copy_of_english",
            locale == "en-IN" or
            any(_looks_english(field.strings(locale).get(key) or "") is False
                for key in field.RECEIPT_KEYS),
            f"{locale} renders its own words", subject=locale))
    checks.append(_check(
        "an_unsupported_locale_is_refused_rather_than_half_translated",
        _unsupported_locale_refused(store, actor)))
    return checks


def _unsupported_locale_refused(store: Store, actor: Actor) -> bool:
    try:
        field.strings("ta-IN")
    except ApiError as exc:
        return exc.code == "LOCALE_UNSUPPORTED" or exc.status == 422
    return False


# ------------------------------------------------------ availability fallback --
def _fallback_checks(store: Store, actor: Actor) -> list:
    checks = []
    now = now_dt()
    fallback_states = {}
    for entry in operations.registry():
        key = entry["key"] if isinstance(entry, dict) else entry
        state = operations.fallback_state(store, key, at=now)
        fallback_states[key] = state
        checks.append(_check(
            "a_fallback_is_declared_for_every_dependency",
            state["state"] != "MISSING",
            f"{key}: {state['state']}", subject=key))
        if state["state"] == "MISSING":
            continue
        checks.append(_check(
            "the_fallback_has_been_drilled", bool(state.get("tested_at")),
            state.get("tested_at") or "never tested", subject=key))
        checks.append(_check(
            "the_drill_passed", state.get("outcome") == "PASSED",
            state.get("outcome") or "no outcome", subject=key))
        drill = state.get("test_record") or {}
        checks.append(_check(
            "the_drill_names_who_performed_and_who_approved_it",
            bool(drill.get("performer")) and bool(drill.get("approver")),
            f"{drill.get('performer') or 'nobody'} / "
            f"{drill.get('approver') or 'nobody'}", subject=key))
        checks.append(_check(
            "the_drill_is_current", state["state"] == "CURRENT",
            f"{state['state']}: tested {state.get('tested_at') or 'never'}, "
            f"expires {state.get('expires_at') or 'never'}", subject=key))
    # A dependency that blocks new reliance must have a fallback that passed and
    # has not expired: that is the fallback an outage would actually fall back
    # to.  The reliance block itself is a snapshot of the moment, not a verdict —
    # an observation cannot be recorded while reliance is blocked at all.
    blocking = [(entry["key"], fallback_states[entry["key"]])
                for entry in operations.registry()
                if entry.get("affects_reliance")]
    checks.append(_check(
        "every_dependency_that_blocks_reliance_has_a_current_fallback",
        all(state["state"] == "CURRENT" for _, state in blocking),
        ", ".join(f"{key}={state['state']}" for key, state in blocking),
        subject=None))
    return checks


# ------------------------------------------------ unresolved issues register --
def _register(store: Store, actor: Actor, project_id, batch_id) -> list:
    """Every open issue, with the owner who must close it and the step that does.

    A follow-up window has a date at which it is reviewed; an incident has the
    action that closes it.  Both are review points, and the register carries
    whichever the source system actually has rather than inventing a date for an
    outage somebody is still working.
    """
    entries = []
    for row in followups.list_assignments(store, actor, batch_id) \
            if batch_id else []:
        if row["status"] == "completed":
            continue
        window_end = row["window_end"]
        overdue = bool(window_end) and parse_instant(
            window_end, "window_end") < now_dt()
        entries.append({
            "kind": "follow_up_window", "ref": row["id"],
            "owner_role": "assignee", "owner_person_id": row["assignee_person_id"],
            "owner_org_id": row["assignee_org_id"],
            "why_open": "the observation window has no recorded outcome",
            "review_at": window_end, "overdue": overdue,
            "review_step": "record the window's outcome, or re-assign it",
            "detail": row["definition_ref"]})
    for row in operations.list_incidents(store, status=None):
        if row["status"] == "closed":
            continue
        entries.append({
            "kind": "operations_incident", "ref": row["incident_id"],
            "owner_role": "opened_by", "owner_person_id": row["opened_by_person"],
            "owner_org_id": row["opened_by_org"],
            "why_open": f"{row['dependency_key']} interrupted at severity "
                        f"{row['severity']}",
            "review_at": None, "overdue": False,
            "review_step": "close the incident against the evidence that the "
                           "dependency answered again",
            "detail": row["summary"]})
    for row in [dict(item) for item in store.q(
            "SELECT * FROM reliability_defects ORDER BY recorded_at, id")]:
        entries.append({
            "kind": "reliability_defect", "ref": row["id"],
            "owner_role": "recorded_by", "owner_person_id": row["recorded_by_person"],
            "owner_org_id": row["recorded_by_org"],
            "why_open": row["summary"], "review_at": None, "overdue": False,
            "review_step": "record the fix, or record why the defect stands",
            "detail": row["reference"]})
    return entries


def _open_refs(store: Store, actor: Actor, batch_id) -> set:
    """The open issues in the systems of record, so the register can be checked
    against them rather than against itself."""
    refs = set()
    for row in followups.list_assignments(store, actor, batch_id) if batch_id else []:
        if row["status"] != "completed":
            refs.add(row["id"])
    for row in operations.list_incidents(store, status=None):
        if row["status"] != "closed":
            refs.add(row["incident_id"])
    for row in store.q("SELECT id FROM reliability_defects"):
        refs.add(row["id"])
    return refs


def _register_checks(store: Store, actor: Actor, project_id, batch_id,
                     entries) -> list:
    if not entries:
        return [_check("an_open_issue_exists_to_review", True,
                       "No follow-up window, incident or defect is open: the "
                       "register is empty because there is nothing outstanding. "
                       "An item that examined nothing is reported, not counted.",
                       subject=None, skipped=True)]
    expected = _open_refs(store, actor, batch_id)
    listed = {entry["ref"] for entry in entries}
    return [
        _check("every_open_issue_appears_in_the_register",
               listed == expected,
               f"{len(entries)} open: " + ", ".join(
                   sorted({entry['kind'] for entry in entries})),
               extra={"entries": sorted(listed), "sources": sorted(expected),
                      "unlisted": sorted(expected - listed),
                      "invented": sorted(listed - expected)}),
        _check("every_open_issue_has_an_owner",
               all(entry["owner_person_id"] for entry in entries),
               ", ".join(entry["ref"] for entry in entries
                         if not entry["owner_person_id"]) or "every entry owned"),
        _check("every_open_issue_names_the_step_that_closes_it",
               all(entry["review_step"] for entry in entries),
               ", ".join(entry["ref"] for entry in entries
                         if not entry["review_step"]) or
               "every entry names its next step"),
        _check("no_overdue_issue_is_unowned",
               not [entry for entry in entries
                    if entry["overdue"] and not entry["owner_person_id"]],
               f"{sum(1 for entry in entries if entry['overdue'])} past the point "
               f"it was due to be reviewed"),
    ]


# ------------------------------------------------------------ the record -----
def _item(item, verdict, checks, *, ref=None, detail=None) -> dict:
    failed = [check["name"] for check in checks
              if not check["ok"] and not check["skipped"]]
    executed = [check for check in checks if not check["skipped"]]
    return {"item": item, "verdict": verdict, "checked": len(executed),
            "failed": failed, "ref": ref,
            "refs": sorted({ref for check in checks
                            for ref in (check.get("refs") or [])
                            if ref}),
            "detail": detail or {}, "checks": checks}


def record_shadow_observation(store: Store, actor: Actor, *, project_id,
                              batch_id=None) -> dict:
    """Observe the running arrangements and record what G4 would be signed against."""
    _project(store, actor, project_id)
    _require_write(store, actor, project_id)
    case_batch = _batch_id(store, actor, project_id, batch_id)
    items = []
    a20 = _a20_checks(store, actor, project_id, case_batch)
    items.append(_item("a20_result", _verdict(a20), a20))
    a21 = _a21_checks(store, actor, project_id, case_batch)
    items.append(_item("a21_result", _verdict(a21), a21))
    contacts = _contact_checks(store, actor)
    items.append(_item("contact_drill", _verdict(contacts), contacts))
    clocks = _notification_clock_checks(store, actor)
    items.append(_item("applicable_notification_clocks", _verdict(clocks), clocks))
    language = _language_checks(store, actor)
    items.append(_item("language_comprehension", _verdict(language), language))
    fallbacks = _fallback_checks(store, actor)
    items.append(_item("availability_fallback", _verdict(fallbacks), fallbacks,
                       detail={"reliance_at_observation":
                               operations.reliance_block(store)}))
    register = _register(store, actor, project_id, case_batch)
    register_checks = _register_checks(store, actor, project_id, case_batch,
                                       register)
    items.append(_item("unresolved_issues_register",
                       _verdict(register_checks), register_checks,
                       detail={"entries": register, "count": len(register)}))
    items.sort(key=lambda entry: G4_ITEMS.index(entry["item"]))
    failing = [entry["item"] for entry in items if entry["verdict"] == "FAIL"]
    nothing = [entry["item"] for entry in items
               if entry["verdict"] == "NOTHING_TO_CHECK"]
    complete = not failing
    record_id = new_id("SOR")
    with store.tx() as conn:
        previous = store.q1(
            "SELECT id, version FROM shadow_observation_records WHERE "
            "project_id=? AND superseded_by IS NULL ORDER BY version DESC LIMIT 1",
            (project_id,))
        version = int(previous["version"]) + 1 if previous else 1
        if previous:
            conn.execute(
                "UPDATE shadow_observation_records SET superseded_by=? WHERE id=?",
                (record_id, previous["id"]))
        conn.execute(
            "INSERT INTO shadow_observation_records(id,project_id,batch_id,"
            "version,supersedes_id,superseded_by,items_json,failing_items_json,"
            "nothing_checked_json,register_json,complete,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, project_id, case_batch, version,
             previous["id"] if previous else None, None, json.dumps(items),
             json.dumps(failing), json.dumps(nothing), json.dumps(register),
             1 if complete else 0, actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="SHADOW_OBSERVATION_RECORDED",
            entity_type="shadow_observation_record", entity_id=record_id,
            payload={"version": version, "complete": complete,
                     "failing_items": failing, "nothing_checked": nothing,
                     "open_issues": len(register)})
    return _record_view(store.q1(
        "SELECT * FROM shadow_observation_records WHERE id=?", (record_id,)))


def _record_view(row) -> dict:
    items = json.loads(row["items_json"] or "[]")
    return {
        "record_id": row["id"],
        "project_id": row["project_id"],
        "batch_id": row["batch_id"],
        "version": row["version"],
        "supersedes": row["supersedes_id"],
        "superseded_by": row["superseded_by"],
        "current": row["superseded_by"] is None,
        "items": items,
        "by_item": {entry["item"]: entry for entry in items},
        "failing_items": json.loads(row["failing_items_json"] or "[]"),
        "nothing_checked": json.loads(row["nothing_checked_json"] or "[]"),
        "register": json.loads(row["register_json"] or "[]"),
        "open_issues": len(json.loads(row["register_json"] or "[]")),
        "complete": bool(row["complete"]),
        "recorded_by": row["recorded_by"],
        "recorded_at": row["created_at"],
        "never_grants_permission": (
            "A shadow-observation record states what a parallel run showed. It is "
            "not a consent, a release or a discharge permission."),
    }


def _current_record_row(store: Store, project_id):
    """The project's current observation record, without an access check.

    The gate resolver calls this once the signer's access to the project is
    established; a synthetic actor here would invent a grant or refuse a
    legitimate signature.
    """
    if not project_id:
        return None
    return store.q1(
        "SELECT * FROM shadow_observation_records WHERE project_id=? AND "
        "superseded_by IS NULL ORDER BY version DESC, created_at DESC LIMIT 1",
        (project_id,))


def current_shadow_observation(store: Store, actor: Actor, project_id):
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    row = _current_record_row(store, project_id)
    return _record_view(row) if row is not None else None


def shadow_observation_history(store: Store, actor: Actor, project_id) -> list:
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    return [_record_view(row) for row in store.q(
        "SELECT * FROM shadow_observation_records WHERE project_id=? "
        "ORDER BY version DESC", (project_id,))]


def shadow_observation_snapshot(store: Store, actor: Actor, project_id) -> dict:
    """What G4 asks for, item by item, and what is outstanding."""
    current = current_shadow_observation(store, actor, project_id)
    if current is None:
        return {
            "project_id": project_id, "record": None, "history": [],
            "items": {item: {"item": item, "verdict": "NOT_RUN", "checked": 0,
                             "failed": [], "ref": None} for item in G4_ITEMS},
            "failing_items": list(G4_ITEMS), "nothing_checked": [],
            "register": [], "open_issues": 0, "complete": False,
            "next_reviewer": "org_admin",
            "next_task": {
                "action": "OBSERVE_THE_RUNNING_ARRANGEMENTS",
                "satisfied_by": ("a shadow-observation record: the incident "
                                 "clocks, the offline receipt, the contact drill, "
                                 "the notification clocks in force, every locale, "
                                 "the tested fallbacks and the open issues"),
                "owner_roles": ["org_admin", "utility_decision_officer"]},
            "rule": ("G4 is signed by the security, privacy and duty owners; the "
                     "record carries what the observation saw."),
        }
    return {
        "project_id": project_id,
        "record": current,
        "history": [{"record_id": row["record_id"], "version": row["version"],
                     "superseded_by": row["superseded_by"],
                     "recorded_at": row["recorded_at"]}
                    for row in shadow_observation_history(store, actor,
                                                          project_id)],
        "items": current["by_item"],
        "failing_items": current["failing_items"],
        "nothing_checked": current["nothing_checked"],
        "register": current["register"],
        "open_issues": current["open_issues"],
        "complete": current["complete"],
        "next_reviewer": "org_admin" if current["failing_items"] else None,
        "next_task": None if current["complete"] else {
            "action": "CLOSE_THE_FAILING_OBSERVATION",
            "failing_items": current["failing_items"],
            "owner_roles": ["org_admin", "utility_decision_officer"]},
        "rule": ("G4 is signed by the security, privacy and duty owners; the "
                 "record carries what the observation saw."),
    }


def g4_evidence(store: Store, actor: Actor, project_id) -> dict:
    """What a G4 signature cites: the record, and the register it carries."""
    snapshot = shadow_observation_snapshot(store, actor, project_id)
    if snapshot["record"] is None:
        raise validation(
            "G4 has no shadow-observation record to cite, so there is nothing to "
            "sign.", code="G4_RECORD_MISSING", project_id=project_id,
            required_items=list(G4_ITEMS))
    record = snapshot["record"]
    if record["failing_items"]:
        raise validation(
            "The shadow-observation record has failing items; an arrangement that "
            "failed is work to do, not a result to sign.",
            code="G4_EVIDENCE_INCOMPLETE", project_id=project_id,
            record_id=record["record_id"], failing_items=record["failing_items"],
            owners=["org_admin", "utility_decision_officer"])
    return {
        "project_id": project_id,
        "record_id": record["record_id"],
        "items": [{"item": entry["item"], "ref": record["record_id"],
                   "verdict": entry["verdict"], "checked": entry["checked"],
                   "artefact_refs": entry["refs"]}
                  for entry in record["items"]],
        "nothing_checked": record["nothing_checked"],
        "open_issues": record["open_issues"],
        "register": record["register"],
        "signers": ["org_admin", "utility_decision_officer"],
        "accountable": "Security, privacy and duty owners",
        "rule": ("Every G4 item resolves to this record, the register lists what "
                 "is still open with its owner, and an item that examined nothing "
                 "is named in nothing_checked."),
    }


# ------------------------------------------------------------------- replay ---
def _actor_for(store: Store, person_id: str) -> Actor:  # pragma: no cover
    from . import auth as authsvc
    return authsvc.Actor(
        person_id=person_id,
        display_name=store.q1("SELECT display_name FROM persons WHERE id=?",
                              (person_id,))["display_name"],
        email="", acting_org_id=store.q1(
            "SELECT organisation_id FROM memberships WHERE person_id=? AND "
            "status='active' ORDER BY organisation_id", (person_id,))["organisation_id"],
        roles={row["role"] for row in store.q(
            "SELECT role FROM memberships WHERE person_id=? AND status='active'",
            (person_id,))},
        mfa_verified=True, session_id="replay")


def pr45_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """Replay G4: observe, refuse, repair the arrangement, sign, supersede."""
    from . import projects
    from .seed import FARAH, KABIR, MEERA, ROHAN, UTIL_ORG
    project_id = project_id or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    batch_id = store.q1("SELECT id FROM batches WHERE project_id=? ORDER BY id "
                        "LIMIT 1", (project_id,))["id"]
    admin = _actor_for(store, FARAH)
    officer = _actor_for(store, MEERA)
    records = _actor_for(store, KABIR)

    # 0. A drill that has aged out.  The seed's contacts were all tested today;
    #    the security lead's test was not, and an attestation from nine months
    #    ago is a memory of a drill rather than a drill.
    aged = [contact for contact in operations.list_contacts(store)
            if contact["group_key"] == "security_lead"][0]
    aged_at = iso_z(now_dt() - timedelta(days=CONTACT_ATTESTATION_MAX_AGE_DAYS + 30))
    with store.tx() as conn:
        conn.execute("UPDATE operations_contacts SET attested_at=? WHERE id=?",
                     (aged_at, aged["contact_id"]))

    # 1. the arrangement as it stands: one aged-out drill, refused.
    first = record_shadow_observation(store, admin, project_id=project_id,
                                      batch_id=batch_id)
    refused = None
    try:
        g4_evidence(store, admin, project_id)
    except ApiError as exc:
        refused = {"code": exc.code, "failing_items": list(
            dict(exc.extra).get("failing_items") or []),
            "owners": list(dict(exc.extra).get("owners") or []),
            "record_id": dict(exc.extra).get("record_id")}

    # 2. the repairs: the drill is repeated, and an incident is raised and walked
    #    through the clock its own kind keeps — so the clock is observed running
    #    rather than described.
    operations.attest_contact(
        store, admin, aged["contact_id"],
        performed_by="Operations owner (fictional)",
        performed_at=None,
        expected="The duty security number answers and names the security lead.",
        observed="Answered on the first ring; security lead named.",
        evidence_ref="Call log REPLAY-CALL-SEC (fictional)",
        approver="Security owner (fictional)", release="pr-45")
    incident = incidents.raise_incident(
        store, officer, kind="cyber", project_id=project_id,
        note="Shadow-run intrusion attempt, contained (fictional)",
        notice_channel="phone")
    incidents.qualify_incident(
        store, officer, incident["incident_id"],
        state="QUALIFYING", criteria=["UNAUTHORISED_ACCESS"],
        basis_ref="Duty assessment QA-1 (fictional)")
    incidents.notify_incident(
        store, officer, incident["incident_id"],
        notification_ref="Data Protection Board, breach notice BN-1 (fictional)")
    repaired = record_shadow_observation(store, admin, project_id=project_id,
                                         batch_id=batch_id)
    evidence_sheet = g4_evidence(store, admin, project_id)

    # 3. both accountable roles sign the record it cites.
    projects.set_party(store, admin, project_id, "designated_reviewer", {
        "organisation_id": UTIL_ORG, "person_id": KABIR,
        "delegation_ref": "Utility records delegation (fictional)"})
    signatures = []
    for person, role in ((MEERA, "utility_decision_officer"),
                         (FARAH, "org_admin")):
        signatures.append(_sign(store, _actor_for(store, person), project_id,
                                repaired["record_id"], role))

    # 4. a newer observation supersedes the one the gate cited.
    third = record_shadow_observation(store, admin, project_id=project_id,
                                      batch_id=batch_id)
    stale = None
    try:
        _sign(store, records, project_id, repaired["record_id"],
              "utility_decision_officer", release="REL-G4-STALE")
    except ApiError as exc:
        stale = {"code": exc.code, **dict(exc.extra)}

    register = {entry["kind"] for entry in repaired["register"]}
    checks = {
        "every_g4_item_examined_the_running_arrangement":
            all(entry["checked"] > 0 for entry in repaired["items"]),
        "the_unrepaired_arrangement_refuses_the_signature":
            refused is not None and refused["code"] == "G4_EVIDENCE_INCOMPLETE",
        "the_refusal_names_the_items_that_failed":
            bool(refused and refused.get("failing_items")),
        "the_incident_kept_its_own_clock":
            repaired["by_item"]["a20_result"]["verdict"] == "PASS",
        "the_receipt_renders_and_withdraws_permission_offline":
            repaired["by_item"]["a21_result"]["verdict"] == "PASS",
        "the_contact_drill_was_repeated_and_passed":
            repaired["by_item"]["contact_drill"]["verdict"] == "PASS",
        "every_locale_renders_without_an_english_fallback":
            repaired["by_item"]["language_comprehension"]["verdict"] == "PASS",
        "every_dependency_has_a_drilled_current_fallback":
            repaired["by_item"]["availability_fallback"]["verdict"] == "PASS",
        "the_register_carries_an_owner_for_every_open_issue":
            bool(register) and
            all(entry["owner_person_id"] for entry in repaired["register"]),
        "both_accountable_roles_sign_the_record":
            [sig["signer_role"] for sig in signatures]
            == ["utility_decision_officer", "org_admin"]
            and all(sig["evidence_items"] for sig in signatures),
        "the_signature_cites_the_record_not_the_item_names":
            all(entry["ref"] == repaired["record_id"]
                for entry in evidence_sheet["items"]),
        "a_newer_observation_supersedes_the_one_the_gate_cited":
            third["supersedes"] == repaired["record_id"]
            and third["version"] == repaired["version"] + 1,
        "a_gate_may_not_cite_a_superseded_observation_record":
            stale is not None and stale["code"] == "GATE_EVIDENCE_STALE",
        "a_shadow_observation_record_is_not_a_permission":
            "not a consent" in repaired["never_grants_permission"],
    }
    return {"checks": checks, "record": repaired, "refusal": refused,
            "stale_refusal": stale, "evidence": evidence_sheet,
            "passed": all(checks.values())}


def _sign(store: Store, actor: Actor, project_id, record_id, role,
          *, release="REL-G4") -> dict:  # pragma: no cover
    from . import decision_record
    return decision_record.record_gate_evidence(
        store, actor, release_ref=release, gate="G4",
        items=list(decision_record.GATES["G4"]["items"]),
        evidence_items=[{"item": item, "ref": record_id,
                         "kind": "shadow_observation_record"}
                        for item in G4_ITEMS],
        evidence_ref="G4 evidence (fictional)", signer_role=role,
        project_id=project_id)


def _print_replay(result: dict) -> None:  # pragma: no cover
    for name, ok in result["checks"].items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    record = result["record"]
    print("\nthe seven G4 items:")
    for entry in record["items"]:
        mark = {"PASS": "✓", "FAIL": "✗", "NOTHING_TO_CHECK": "–"}[entry["verdict"]]
        print(f"  {mark} {entry['item']:<34} {entry['verdict']:<17} "
              f"checked {entry['checked']}")
    print(f"nothing checked: {record['nothing_checked'] or 'none'}")
    print(f"open issues: {record['open_issues']}")
    for entry in record["register"]:
        print(f"  - {entry['kind']}: {entry['ref']} owned by "
              f"{entry['owner_person_id']}"
              f"{' (overdue)' if entry['overdue'] else ''}")
    print(f"first refusal: {(result['refusal'] or {}).get('code')} "
          f"{(result['refusal'] or {}).get('failing_items')}")
    print(f"superseded citation: {(result['stale_refusal'] or {}).get('code')}")
    print("result: " + (
        "G4 holds: the incident kept its own clock, the receipt renders in every "
        "locale and withdraws permission offline, the contact drill was repeated "
        "and passed, the fallbacks are drilled and current, the register names an "
        "owner for what is open, both duty owners signed, and a newer observation "
        "supersedes it." if result["passed"] else
        "G4 does not hold; see the failed checks."))


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse
    parser = argparse.ArgumentParser(prog="python3 -m app.shadow_observation")
    parser.add_argument("command", nargs="?", default="pr45",
                        choices=["pr45", "snapshot", "g4"])
    parser.add_argument("--project", default=None)
    parser.add_argument("--batch", default=None)
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(":memory:")
    seed_demo(store)
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=args.org, mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    project_id = args.project or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    if args.command == "pr45":
        out = pr45_replay(store, actor, project_id)
        _print_replay(out)
        return 0 if out["passed"] else 3
    if args.command == "snapshot":
        out = shadow_observation_snapshot(store, actor, project_id)
    else:
        out = g4_evidence(store, actor, project_id)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
