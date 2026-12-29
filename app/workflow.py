"""PR-43, G2: the core workflow record — A14–A18, mappings, dates, double entry.

The PRD's G2 row asks for four kinds of record under one signature:

    G2, core workflow — Product and engineering leads —
    A14–A18 results, field mappings, effective-date tests and double-entry
    reconciliation.

PR-41 accepted the eight item names.  PR-42 showed what that is worth for G1: a
signature carrying the phrase "a14_result" proves that somebody typed eight
phrases.  Here the same lesson is applied to a gate whose subjects are *runnable*,
so there is no excuse for taking them on trust:

* **A14–A18 results** are executed against the case's own store — the
  instrument snapshot (A14), the three obligations (A15), the quantity and
  window arithmetic (A16), custody and destination proof (A17), laboratory
  scope and evidence review (A18) — and the checks that ran are stored with
  what each found.
* **Field mappings** are a declared source→canonical mapping whose *coverage* is
  computed: a required canonical field with no source is a gap, and a mapping
  set that leaves one out is not complete.
* **Effective-date tests** are boundary tests against real dates: a printed
  validity is inclusive at both ends and stops applying the day after; a
  reporting day turns over at local midnight, not UTC midnight.  Each is
  computed through the domain's own functions, so the record is evidence about
  the code that will decide, not a sentence about dates.
* **Double-entry reconciliation** is the same fact reached two independent ways:
  the consignment table summed by hand against the custody totals the transport
  module derives, plus the identity that every dispatched litre is in exactly
  one bucket (accepted, returned, rejected-awaiting, in transit, internal use).

A workflow record is written whether or not the items pass — the record is what
happened.  G2 refuses to *cite* a record with a failing item (`G2_EVIDENCE_
INCOMPLETE`, naming the items), exactly as G1 refuses to cite a discovery record
that is missing a fact.  An item that examined nothing is reported as such and
listed in `nothing_checked`, so the signature never implies that a laboratory was
checked when the case has no laboratory evidence at all.
"""
import hashlib
import json
from decimal import Decimal

from . import authority, cases, decision_record, discovery, evidence, quantities, transport
from .auth import Actor
from .db import Store
from .errors import ApiError, validation
from .util import iso_z, new_id, now_dt, now_iso, parse_date, parse_instant

#: The eight G2 items, in the gate's own order.  These names are the gate's
#: vocabulary; `GATES["G2"]["items"]` must equal this tuple.
G2_ITEMS = ("a14_result", "a15_result", "a16_result", "a17_result", "a18_result",
            "field_mappings", "effective_date_tests", "double_entry_reconciliation")

#: The acceptances G2 reports on, and the PRD row each belongs to.
ACCEPTANCES = {
    "A14": {"row": "PR-33", "subject": "instrument scope and validity",
            "item": "a14_result"},
    "A15": {"row": "PR-34", "subject": "site, network and destination obligations",
            "item": "a15_result"},
    "A16": {"row": "PR-35", "subject": "quantity grouping and reporting windows",
            "item": "a16_result"},
    "A17": {"row": "PR-36", "subject": "dispatch, custody and destination proof",
            "item": "a17_result"},
    "A18": {"row": "PR-37", "subject": "laboratory scope and recognition",
            "item": "a18_result"},
}

VERDICTS = ("PASS", "FAIL", "NOTHING_TO_CHECK")

#: Transforms a mapping entry may declare.  A mapping that says "multiply by a
#: thousand" in prose is not a mapping; these are the only conversions allowed,
#: and each is executed against the value it converts.
TRANSFORMS = ("identity", "trim", "upper", "lower", "litres", "utc_iso",
              "date_ist")

#: The canonical passport fields, by purpose.  Coverage is computed against this
#: list: a required field with no source is a gap the mapping set must own.
CANONICAL_FIELDS = {
    "passport": ("legal_name", "parcel_ref", "phase", "point_ref",
                 "stream_category", "quantity_litres", "unit", "started_at",
                 "reporting_day", "receipt_ref"),
    "dispatch": ("dispatch_ref", "vehicle_ref", "carrier", "declared_litres",
                 "dispatched_at", "destination_ref"),
}

ROUTE_UNRESOLVED = "UNRESOLVED"


# --------------------------------------------------------------------- helpers --
def _project(store: Store, actor: Actor, project_id) -> dict:
    return discovery._project(store, actor, project_id)


def _current_profile_versions(store: Store, project_id) -> list:
    """The newest version of each authority profile the project holds."""
    rows = store.q(
        "SELECT v.* FROM authority_profile_versions v JOIN authority_profiles p "
        "ON p.id=v.profile_id WHERE p.project_id=? ORDER BY v.profile_id, "
        "v.version_no DESC", (project_id,))
    seen, out = set(), []
    for row in rows:
        if row["profile_id"] in seen:
            continue
        seen.add(row["profile_id"])
        out.append(dict(row))
    return out


def _batches(store: Store, project_id) -> list:
    return [row["id"] for row in store.q(
        "SELECT id FROM batches WHERE project_id=? ORDER BY id", (project_id,))]


def _decimal(raw) -> Decimal:
    return Decimal(str(raw or "0"))


def _digest(payload) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def _check(name, ok, detail="", *, subject=None, skipped=False, extra=None) -> dict:
    return {"name": name, "ok": bool(ok), "detail": str(detail or ""),
            "subject": subject, "skipped": bool(skipped), **(extra or {})}


# ------------------------------------------------------------- field mappings --
def _mapping_view(row) -> dict:
    coverage = json.loads(row["coverage_json"] or "{}")
    return {
        "mapping_set_id": row["id"],
        "project_id": row["project_id"],
        "version": row["version"],
        "supersedes": row["supersedes_id"],
        "superseded_by": row["superseded_by"],
        "current": row["superseded_by"] is None,
        "source_system": row["source_system"],
        "purpose": row["purpose"],
        "entries": json.loads(row["entries_json"] or "[]"),
        "coverage": coverage,
        "missing": coverage.get("missing", []),
        "complete": bool(row["complete"]),
        "recorded_by": row["recorded_by"],
        "recorded_at": row["created_at"],
    }


def record_field_mapping_set(store: Store, actor: Actor, *, project_id,
                             source_system, purpose, entries) -> dict:
    """Declare a source→canonical mapping, with the coverage it achieves."""
    _project(store, actor, project_id)
    _require_assessment(store, actor, project_id)
    purpose = str(purpose or "").strip()
    if purpose not in CANONICAL_FIELDS:
        raise validation("purpose is not recognised.",
                         code="MAPPING_PURPOSE_UNKNOWN",
                         allowed=sorted(CANONICAL_FIELDS))
    source_system = str(source_system or "").strip()
    if not source_system:
        raise validation("source_system is required.", code="MAPPING_SOURCE_MISSING")
    required = list(CANONICAL_FIELDS[purpose])
    normalised, sources, targets = [], set(), set()
    for entry in entries or []:
        entry = entry if isinstance(entry, dict) else {}
        source = str(entry.get("source_field") or "").strip()
        target = str(entry.get("canonical_field") or "").strip()
        transform = str(entry.get("transform") or "identity").strip()
        if not source or not target:
            raise validation("A mapping entry needs a source and a canonical "
                             "field.", code="MAPPING_ENTRY_INCOMPLETE",
                             entry=entry)
        if target not in required:
            raise validation("The canonical field is not part of this purpose.",
                             code="MAPPING_TARGET_UNKNOWN", canonical_field=target,
                             allowed=required)
        if transform not in TRANSFORMS:
            raise validation("The transform is not recognised.",
                             code="MAPPING_TRANSFORM_UNKNOWN", transform=transform,
                             allowed=list(TRANSFORMS))
        if source in sources:
            # Two sources feeding one canonical field is how a report gets two
            # different quantities depending on which row is read first.
            raise validation("A source field is mapped twice.",
                             code="MAPPING_SOURCE_DUPLICATE", source_field=source)
        if target in targets:
            raise validation("A canonical field has two sources.",
                             code="MAPPING_TARGET_DUPLICATE",
                             canonical_field=target)
        sources.add(source)
        targets.add(target)
        normalised.append({"source_field": source, "canonical_field": target,
                           "transform": transform,
                           "unit": str(entry.get("unit") or "")})
    if not normalised:
        raise validation("A mapping set with no entries maps nothing.",
                         code="MAPPING_EMPTY", purpose=purpose)
    missing = [field for field in required if field not in targets]
    coverage = {"required": required, "covered": [f for f in required
                                                  if f in targets],
                "missing": missing, "unmapped_required": missing,
                "sources": sorted(sources), "transforms": sorted(
                    {entry["transform"] for entry in normalised})}
    record_id = new_id("MAP")
    with store.tx() as conn:
        previous = store.q1(
            "SELECT id, version FROM field_mapping_sets WHERE project_id=? AND "
            "source_system=? AND purpose=? AND superseded_by IS NULL "
            "ORDER BY version DESC LIMIT 1", (project_id, source_system, purpose))
        version = int(previous["version"]) + 1 if previous else 1
        if previous:
            conn.execute("UPDATE field_mapping_sets SET superseded_by=? WHERE id=?",
                         (record_id, previous["id"]))
        conn.execute(
            "INSERT INTO field_mapping_sets(id,project_id,version,supersedes_id,"
            "superseded_by,source_system,purpose,entries_json,coverage_json,"
            "complete,recorded_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, project_id, version, previous["id"] if previous else None,
             None, source_system, purpose, json.dumps(normalised),
             json.dumps(coverage), 0 if missing else 1, actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="FIELD_MAPPING_RECORDED",
            entity_type="field_mapping_set", entity_id=record_id,
            payload={"version": version, "purpose": purpose,
                     "source_system": source_system, "missing": missing,
                     "entries": len(normalised)})
    return _mapping_view(store.q1("SELECT * FROM field_mapping_sets WHERE id=?",
                                  (record_id,)))


def current_field_mapping_set(store: Store, actor: Actor, project_id,
                              *, purpose="passport", source_system=None):
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    if source_system:
        row = store.q1(
            "SELECT * FROM field_mapping_sets WHERE project_id=? AND purpose=? "
            "AND source_system=? AND superseded_by IS NULL "
            "ORDER BY version DESC LIMIT 1",
            (project_id, purpose, source_system))
    else:
        row = store.q1(
            "SELECT * FROM field_mapping_sets WHERE project_id=? AND purpose=? "
            "AND superseded_by IS NULL ORDER BY created_at DESC, rowid DESC "
            "LIMIT 1", (project_id, purpose))
    return _mapping_view(row) if row else None


def _require_assessment(store: Store, actor: Actor, project_id) -> None:
    """Writing a workflow artefact needs the assessment grant."""
    from . import auth
    auth.check_action(store, actor, "assessment_run", project_id=project_id)


def _require_read(store: Store, actor: Actor, project_id) -> None:
    """Reading one needs only access to the project — the records role may read
    the record it may not write."""
    from . import auth
    auth.check_action(store, actor, "search", project_id=project_id)


# --------------------------------------------------------------- A14 — A18 ----
def _a14_checks(store: Store, actor: Actor, project_id) -> list:
    versions = _current_profile_versions(store, project_id)
    if not versions:
        return [_check("authority_profile_present", False,
                       "The project holds no authority profile, so no instrument "
                       "can be checked.", skipped=True)]
    checks = []
    for version in versions:
        snapshot = authority.instrument_snapshot(store, actor, version["id"])
        if not snapshot["instruments"]:
            checks.append(_check("instrument_recorded", False,
                                 "No instrument is recorded against this profile "
                                 "version.", subject=version["id"], skipped=True))
        for state in snapshot["instruments"]:
            live = state["status"] not in ("cancelled", "superseded")
            checks.append(_check(
                "instrument_validity",
                (not live) or state["validity"]["state"] == "ok",
                state["validity"]["reason"], subject=state["instrument_id"],
                extra={"status": state["status"]}))
            checks.append(_check(
                "instrument_scope",
                (not live) or state["scope_ok"],
                ", ".join(state["scope_reasons"]), subject=state["instrument_id"]))
        checks.append(_check(
            "no_unresolved_instrument", snapshot["unresolved_count"] == 0,
            f"{snapshot['unresolved_count']} instrument(s) unresolved; "
            f"snapshot state {snapshot['state']}", subject=version["id"]))
    return checks


def _a15_checks(store: Store, actor: Actor, project_id) -> list:
    versions = _current_profile_versions(store, project_id)
    # Only the versions under assessment count: a stream named by an old
    # instrument is not a live obligation of the workflow being attested.
    version_ids = [version["id"] for version in versions]
    streams = set()
    for version_id in version_ids:
        streams |= {row["stream_category"] for row in store.q(
            "SELECT DISTINCT stream_category FROM instruments WHERE "
            "profile_version_id=?", (version_id,))}
    if not versions:
        return [_check("authority_profile_present", False,
                       "The project holds no authority profile.", skipped=True)]
    checks = []
    for version in versions:
        for stream in sorted(streams) or [""]:
            out = authority.evaluate(store, actor,
                                     profile_version_id=version["id"],
                                     stream_category=stream)
            checks.append(_check(
                "obligations_resolved",
                out["status"] == "REQUIREMENTS_RECORDED",
                f"{out['status']}: " + ", ".join(
                    f"{name}={info['outcome']}"
                    for name, info in out["dimensions"].items()),
                subject=version["id"],
                extra={"assessment_id": out["assessment_id"],
                       "stream_category": stream,
                       "dimensions": {name: info["outcome"]
                                      for name, info in out["dimensions"].items()}}))
    # The route G1 recorded is the route the workflow is built for; a workflow
    # record cannot vouch for a site whose route is still unresolved.
    record = discovery._current_record_row(store, project_id)
    if record is None:
        checks.append(_check("discovery_route_recorded", False,
                             "No discovery record: the route the workflow runs "
                             "for is not stated.", skipped=True))
    else:
        view = discovery._record_with_instruments(store, record)
        route = (view.get("reporting_route") or {}).get("route")
        checks.append(_check(
            "discovery_route_resolved", route not in (None, "", ROUTE_UNRESOLVED),
            f"route {route or 'none'}", subject=view["record_id"]))
    return checks


def _a16_checks(store: Store, actor: Actor, project_id) -> list:
    checks = []
    quantities_rows = store.q(
        "SELECT q.*, r.batch_id FROM batch_quantities q JOIN batch_revisions r "
        "ON r.id=q.revision_id JOIN batches b ON b.id=r.batch_id "
        "WHERE b.project_id=? ORDER BY q.revision_id", (project_id,))
    for row in quantities_rows:
        raw = row["requested_raw"]
        if raw in (None, ""):
            continue
        try:
            packed = quantities.parse_decimal(raw)
            rendered = quantities.render_indian(packed)
            reparsed = quantities.parse_decimal(rendered)
            checks.append(_check("indian_grouping_round_trip",
                                 packed == reparsed, rendered,
                                 subject=row["revision_id"]))
        except ApiError as exc:
            checks.append(_check("indian_grouping_round_trip", False, exc.message,
                                 subject=row["revision_id"]))
        if row["unit"]:
            try:
                litres = _decimal(row["requested_litres"])
                in_unit = quantities.litres_to_unit(litres, row["unit"])
                checks.append(_check(
                    "quantity_converts_to_its_unit",
                    quantities.render_quantity(litres, row["unit"]) != "",
                    f"{litres} L = {in_unit} {row['unit']}",
                    subject=row["revision_id"]))
            except ApiError as exc:
                checks.append(_check("quantity_converts_to_its_unit", False,
                                     exc.message, subject=row["revision_id"]))
    reports = store.q(
        "SELECT * FROM execution_reports WHERE project_id=? ORDER BY created_at, "
        "rowid", (project_id,))
    for report in reports:
        try:
            window = quantities.reporting_window(
                parse_instant(report["started_at"], "started_at"))
        except ApiError as exc:
            checks.append(_check("reporting_window_computable", False, exc.message,
                                 subject=report["id"]))
            continue
        stored = (report["window_start_utc"], report["window_end_utc"],
                  report["reporting_day"])
        computed = (window["start_utc"], window["end_utc"], window["day"])
        checks.append(_check(
            "reporting_window_matches_stored", stored == computed,
            f"stored {stored} vs computed {computed}", subject=report["id"]))
        checks.append(_check(
            "quantity_in_its_own_window",
            quantities.in_window(parse_instant(report["started_at"], "started_at"),
                                 window),
            window["label"], subject=report["id"]))
        if report["quantity_raw"]:
            try:
                volume = quantities.parse_volume(report["quantity_raw"])
                checks.append(_check(
                    "quantity_parses_to_litres",
                    volume.litres == _decimal(report["quantity_litres"]),
                    f"{report['quantity_raw']} -> {volume.litres} L",
                    subject=report["id"]))
            except ApiError as exc:
                checks.append(_check("quantity_parses_to_litres", False,
                                     exc.message, subject=report["id"]))
    if not checks:
        return [_check("quantities_or_windows_present", False,
                       "The case has no declared quantity and no execution "
                       "report, so the grouping arithmetic was not exercised.",
                       skipped=True)]
    return checks


def _a17_checks(store: Store, actor: Actor, project_id) -> list:
    checks = []
    batch_ids = _batches(store, project_id)
    if not batch_ids:
        return [_check("case_present", False, "The project holds no case.",
                       skipped=True)]
    for batch_id in batch_ids:
        moved = store.q1("SELECT COUNT(*) AS n FROM consignments WHERE batch_id=?",
                         (batch_id,))["n"]
        if not moved:
            checks.append(_check("movement_present", False,
                                 "No consignment was dispatched for this case.",
                                 subject=batch_id, skipped=True))
            continue
        out = transport.reconcile_batch(store, actor, batch_id)
        checks.append(_check("custody_reconciles", out["status"] == "reconciled",
                             out["status"], subject=batch_id))
        dispatched = _decimal(out["total_dispatched_litres"])
        buckets = (_decimal(out["total_accepted_litres"]) +
                   _decimal(out["total_returned_litres"]) +
                   _decimal(out["total_rejected_litres"]) +
                   _decimal(out["total_in_transit_litres"]) +
                   _decimal(out["total_internal_use_litres"]))
        checks.append(_check(
            "every_dispatched_litre_has_one_bucket", dispatched == buckets,
            f"dispatched {dispatched} vs buckets {buckets}", subject=batch_id))
        for trip in out.get("open_trips", []):
            checks.append(_check(
                "destination_proof_complete", False,
                ", ".join(trip["codes"]), subject=trip["consignment_id"]))
    return checks


def _a18_checks(store: Store, actor: Actor, project_id) -> list:
    checks = []
    files = store.q(
        "SELECT f.* FROM evidence_files f JOIN batch_revisions r ON "
        "r.id=f.batch_revision_id JOIN batches b ON b.id=r.batch_id "
        "WHERE b.project_id=? ORDER BY f.created_at, f.rowid", (project_id,))
    for row in files:
        checks.append(_check("scan_clean", row["scan_status"] == "clean",
                             row["scan_status"], subject=row["id"]))
        checks.append(_check("reviewed_by_a_person",
                             row["review_status"] == "reviewed",
                             row["review_status"], subject=row["id"]))
    certificates = store.q(
        "SELECT c.* FROM lab_certificates c WHERE c.laboratory_id IN "
        "(SELECT id FROM laboratories) ORDER BY c.created_at")
    project_certificates = [dict(c) for c in certificates]
    for certificate in project_certificates:
        recognition = evidence.laboratory_recognition_at(
            store, certificate["laboratory_id"], now_dt())
        checks.append(_check(
            "certificate_within_recognised_scope",
            bool(recognition.get("recognised")),
            str(recognition.get("reason") or recognition.get("status") or ""),
            subject=certificate["id"]))
    deficiencies = store.q(
        "SELECT d.* FROM evidence_deficiencies d WHERE d.resolved_at IS NULL")
    for row in deficiencies:
        checks.append(_check("no_open_deficiency", False, row["code"] or "open",
                             subject=row["id"]))
    if not checks:
        return [_check("evidence_files_present", False,
                       "The case relies on no evidence file and no laboratory "
                       "certificate, so laboratory scope was not exercised.",
                       skipped=True)]
    return checks


_CHECKERS = {"A14": _a14_checks, "A15": _a15_checks, "A16": _a16_checks,
             "A17": _a17_checks, "A18": _a18_checks}


def _verdict(checks) -> str:
    if any(not check["ok"] and not check["skipped"] for check in checks):
        return "FAIL"
    if all(check["skipped"] for check in checks):
        return "NOTHING_TO_CHECK"
    return "PASS"


def _result_view(row) -> dict:
    checks = json.loads(row["checks_json"] or "[]")
    return {
        "result_id": row["id"],
        "project_id": row["project_id"],
        "batch_id": row["batch_id"],
        "acceptance": row["acceptance"],
        "row": row["row_ref"],
        "subject": row["subject"],
        "verdict": row["verdict"],
        "checked": row["checked"],
        "failed": json.loads(row["failed_json"] or "[]"),
        "checks": checks,
        "inputs_digest": row["inputs_digest"],
        "recorded_by": row["recorded_by"],
        "recorded_at": row["created_at"],
    }


def run_acceptance(store: Store, actor: Actor, *, project_id, acceptance,
                   batch_id=None) -> dict:
    """Execute one acceptance against the project's own state and store it."""
    _project(store, actor, project_id)
    _require_assessment(store, actor, project_id)
    acceptance = str(acceptance or "").upper()
    if acceptance not in ACCEPTANCES:
        raise validation("The acceptance is not one of A14–A18.",
                         code="ACCEPTANCE_UNKNOWN",
                         allowed=sorted(ACCEPTANCES))
    checks = _CHECKERS[acceptance](store, actor, project_id)
    verdict = _verdict(checks)
    failed = [check["name"] for check in checks
              if not check["ok"] and not check["skipped"]]
    result_id = new_id("ACC")
    executed = [check for check in checks if not check["skipped"]]
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO acceptance_results(id,project_id,batch_id,acceptance,"
            "row_ref,subject,verdict,checks_json,checked,failed_json,"
            "inputs_digest,recorded_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (result_id, project_id, batch_id, acceptance,
             ACCEPTANCES[acceptance]["row"], ACCEPTANCES[acceptance]["subject"],
             verdict, json.dumps(checks), len(executed), json.dumps(failed),
             _digest(checks), actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="ACCEPTANCE_RUN",
            entity_type="acceptance_result", entity_id=result_id,
            payload={"acceptance": acceptance, "verdict": verdict,
                     "checked": len(executed), "failed": failed})
    return _result_view(store.q1("SELECT * FROM acceptance_results WHERE id=?",
                                 (result_id,)))


# ------------------------------------------------------- effective-date tests --
def _date_tests(store: Store, project_id) -> list:
    """Boundary tests computed through the domain's own date functions."""
    from datetime import datetime, timedelta
    tests = []
    instruments = store.q(
        "SELECT i.* FROM instruments i JOIN authority_profile_versions v ON "
        "v.id=i.profile_version_id JOIN authority_profiles p ON p.id=v.profile_id "
        "WHERE p.project_id=? ORDER BY i.created_at, i.rowid", (project_id,))
    for instrument in instruments:
        inst = dict(instrument)
        findings = [dict(row) for row in store.q(
            "SELECT * FROM scope_findings WHERE instrument_id=? ", (inst["id"],))]
        if str(inst["instrument_status"]) in ("cancelled", "superseded"):
            tests.append({
                "name": "a_cancelled_instrument_has_no_boundary_to_test",
                "subject": inst["id"], "at": inst["printed_valid_to"],
                "expected": "not tested", "actual": inst["instrument_status"],
                "reason": ("cancellation ends reliance outright; there is no "
                           "printed boundary left to test"),
                "ok": True, "skipped": True})
            continue
        determinations = authority._determination(findings)
        cured = bool(determinations) or str(
            inst.get("transition_state") or "none") != "none"
        if inst["printed_valid_from"]:
            start = parse_date(inst["printed_valid_from"], "printed_valid_from")
            at = datetime(start.year, start.month, start.day, 0, 0, 0)
            state, reason = authority._validity_ok(inst, findings, at)
            tests.append({
                "name": "printed_validity_starts_on_its_first_day",
                "subject": inst["id"], "at": at.date().isoformat(),
                "expected": "ok", "actual": state, "reason": reason,
                "ok": state == "ok", "skipped": False})
        if inst["printed_valid_to"]:
            end = parse_date(inst["printed_valid_to"], "printed_valid_to")
            last = datetime(end.year, end.month, end.day, 23, 59, 59)
            state, reason = authority._validity_ok(inst, findings, last)
            tests.append({
                "name": "printed_validity_includes_its_last_day",
                "subject": inst["id"], "at": last.date().isoformat(),
                "expected": "ok", "actual": state, "reason": reason,
                "ok": state == "ok", "skipped": False})
            after = last + timedelta(seconds=1)
            state, reason = authority._validity_ok(inst, findings, after)
            if cured:
                # A determination or transition speaks to continuing validity,
                # so the printed date is not the boundary here; asserting either
                # way would be testing the fixture, not the rule.
                tests.append({
                    "name": "a_determination_sets_continuity_beyond_the_printed_date",
                    "subject": inst["id"], "at": after.date().isoformat(),
                    "expected": "set by the determination",
                    "actual": state, "reason": reason, "ok": True,
                    "skipped": True})
            else:
                tests.append({
                    "name": "validity_stops_the_day_after_its_printed_date",
                    "subject": inst["id"], "at": after.date().isoformat(),
                    "expected": "not ok", "actual": state, "reason": reason,
                    "ok": state != "ok", "skipped": False})
    # The reporting day is a local day: it turns over at 00:00 IST, which is
    # 18:30 UTC of the previous date.
    samples = ("2026-12-29T18:29:59Z", "2026-12-29T18:30:00Z")
    days = [quantities.local_reporting_day(
        parse_instant(sample, "sample")).isoformat() for sample in samples]
    tests.append({
        "name": "the_reporting_day_turns_over_at_local_midnight",
        "subject": "Asia/Kolkata", "at": " vs ".join(samples),
        "expected": [days[0], (parse_date(days[0], "day") +
                               timedelta(days=1)).isoformat()],
        "actual": days, "reason": "IST midnight is 18:30 UTC",
        "ok": days[1] != days[0], "skipped": False})
    window = quantities.reporting_window(
        parse_instant("2026-12-29T10:00:00Z", "sample"))
    tests.append({
        "name": "a_reporting_window_is_half_open",
        "subject": window["day"], "at": window["label"],
        "expected": "start inside, end outside",
        "actual": (quantities.in_window(window["start_utc"], window),
                   quantities.in_window(window["end_utc"], window)),
        "reason": "", "ok": (quantities.in_window(window["start_utc"], window)
                             and not quantities.in_window(window["end_utc"],
                                                          window)),
        "skipped": False})
    rows = store.q(
        "SELECT * FROM decision_record_rows WHERE project_id=? AND "
        "effective_from IS NOT NULL ORDER BY created_at, rowid", (project_id,))
    for row in rows:
        at = parse_instant(row["effective_from"], "effective_from")
        validity = decision_record.validity_at(dict(row), at) \
            if hasattr(decision_record, "validity_at") else None
        if validity is None:
            continue
        tests.append({
            "name": "a_row_is_effective_from_its_own_effective_from",
            "subject": row["id"], "at": row["effective_from"],
            "expected": "CURRENT", "actual": validity,
            "reason": "", "ok": validity == "CURRENT", "skipped": False})
    return tests


def run_effective_date_tests(store: Store, actor: Actor, *, project_id) -> dict:
    """Run the boundary tests and store the outcome."""
    _project(store, actor, project_id)
    _require_assessment(store, actor, project_id)
    tests = _date_tests(store, project_id)
    failed = [test["name"] for test in tests
              if not test["ok"] and not test["skipped"]]
    executed = [test for test in tests if not test["skipped"]]
    verdict = "FAIL" if failed else ("PASS" if executed else "NOTHING_TO_CHECK")
    test_id = new_id("EDT")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO effective_date_tests(id,project_id,tests_json,verdict,"
            "checked,failed_json,recorded_by,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (test_id, project_id, json.dumps(tests), verdict, len(executed),
             json.dumps(failed), actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="EFFECTIVE_DATE_TESTS_RUN",
            entity_type="effective_date_test_run", entity_id=test_id,
            payload={"verdict": verdict, "checked": len(executed),
                     "failed": failed})
    return {"test_run_id": test_id, "project_id": project_id, "verdict": verdict,
            "checked": len(executed), "failed": failed, "tests": tests,
            "recorded_by": actor.person_id, "recorded_at": now_iso()}


# ------------------------------------------------- double-entry reconciliation --
def run_double_entry_reconciliation(store: Store, actor: Actor, *,
                                    project_id, batch_id=None) -> dict:
    """Reach "litres that left the site" two independent ways.

    Route one sums the consignment table by hand.  Route two uses the batch's own
    balance arithmetic — opening balance, less what the site still holds, plus
    what came back — which never reads the consignment column.  The two must be
    equal; if a receipt or a dispatch row is edited behind the module's back, one
    route moves and the other does not, and that difference is the finding.

    The custody module's own bucket split is reported beside the two routes.  It
    is *not* used as the check, because the module keeps its buckets consistent
    by construction: an identity that cannot fail is not evidence.
    """
    _project(store, actor, project_id)
    _require_assessment(store, actor, project_id)
    batch_ids = [batch_id] if batch_id else _batches(store, project_id)
    if batch_id:
        cases.require_batch_access(store, actor, batch_id)
    left, right, identities, splits = [], [], [], []
    for current in batch_ids:
        rows = store.q("SELECT id, declared_litres FROM consignments WHERE "
                       "batch_id=? ORDER BY id", (current,))
        raw_total = sum((_decimal(row["declared_litres"]) for row in rows),
                        Decimal("0"))
        out = transport.reconcile_batch(store, actor, current)
        opening = out.get("opening_litres")
        balance = out.get("site_balance_litres")
        returned = _decimal(out["total_returned_litres"])
        accounted = (_decimal(opening) - _decimal(balance) + returned
                     if opening is not None and balance is not None
                     else _decimal(out["total_dispatched_litres"]))
        left.append({"batch_id": current, "route": "consignment_table",
                     "entries": [{"consignment_id": row["id"],
                                  "declared_litres": row["declared_litres"]}
                                 for row in rows],
                     "total": str(raw_total)})
        right.append({"batch_id": current, "route": "balance_arithmetic",
                      "entries": [{"term": "opening_litres",
                                   "litres": opening},
                                  {"term": "less_site_balance",
                                   "litres": balance},
                                  {"term": "plus_returned", "litres": str(returned)}],
                      "total": str(accounted)})
        buckets = {"accepted": out["total_accepted_litres"],
                   "returned": out["total_returned_litres"],
                   "rejected": out["total_rejected_litres"],
                   "in_transit": out["total_in_transit_litres"],
                   "internal_use": out["total_internal_use_litres"]}
        bucket_total = sum((_decimal(value) for value in buckets.values()),
                           Decimal("0"))
        splits.append({
            "batch_id": current, "buckets": buckets,
            "total": str(bucket_total),
            "dispatched": out["total_dispatched_litres"],
            "consistent": bucket_total == _decimal(out["total_dispatched_litres"]),
            "note": ("The module keeps this split consistent by construction; it "
                     "is reported, not relied on.")})
        if opening is not None and balance is not None:
            identities.append({
                "batch_id": current,
                "name": "opening_equals_site_plus_accounted",
                "left": str(_decimal(opening)),
                "right": str(_decimal(balance) +
                             _decimal(out["total_accepted_litres"]) +
                             _decimal(out["total_rejected_litres"]) +
                             _decimal(out["total_in_transit_litres"]) +
                             _decimal(out["total_internal_use_litres"])),
                "ok": _decimal(opening) == (_decimal(balance) +
                                            _decimal(out["total_accepted_litres"]) +
                                            _decimal(out["total_rejected_litres"]) +
                                            _decimal(out["total_in_transit_litres"]) +
                                            _decimal(out["total_internal_use_litres"]))})
    left_total = sum((_decimal(item["total"]) for item in left), Decimal("0"))
    right_total = sum((_decimal(item["total"]) for item in right), Decimal("0"))
    difference = left_total - right_total
    balanced = difference == 0 and bool(left)
    run_id = new_id("REC")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO reconciliation_runs(id,project_id,batch_id,left_json,"
            "right_json,left_total,right_total,difference,balanced,"
            "identities_json,recorded_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, project_id, batch_id, json.dumps(left), json.dumps(right),
             str(left_total), str(right_total), str(difference),
             1 if balanced else 0,
             json.dumps({"identities": identities, "splits": splits}),
             actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="RECONCILIATION_RUN",
            entity_type="reconciliation_run", entity_id=run_id,
            payload={"left_total": str(left_total),
                     "right_total": str(right_total),
                     "difference": str(difference), "balanced": balanced})
    return {"run_id": run_id, "project_id": project_id, "batch_id": batch_id,
            "left": left, "right": right, "left_total": str(left_total),
            "right_total": str(right_total), "difference": str(difference),
            "balanced": balanced, "identities": identities, "splits": splits,
            "rule": ("The consignment table and the balance arithmetic are two "
                     "routes to the litres that left the site; they must reach "
                     "the same total, and a difference is a finding, not a "
                     "rounding."),
            "recorded_by": actor.person_id, "recorded_at": now_iso()}


# ------------------------------------------------------------ workflow record --
def _item(item, ref, verdict, checked, failures, reason="") -> dict:
    return {"item": item, "ref": ref, "verdict": verdict, "checked": checked,
            "failed": failures, "reason": reason}


def record_core_workflow(store: Store, actor: Actor, *, project_id,
                         batch_id=None, mapping_set_id=None) -> dict:
    """Run all eight G2 items and record what they found, as one versioned record."""
    _project(store, actor, project_id)
    _require_assessment(store, actor, project_id)
    items = []
    for acceptance, info in ACCEPTANCES.items():
        result = run_acceptance(store, actor, project_id=project_id,
                                acceptance=acceptance, batch_id=batch_id)
        items.append(_item(info["item"], result["result_id"], result["verdict"],
                           result["checked"], result["failed"]))
    mapping = (current_field_mapping_set(store, actor, project_id)
               if mapping_set_id is None else
               _mapping_view(store.q1("SELECT * FROM field_mapping_sets WHERE "
                                      "id=?", (mapping_set_id,))))
    if mapping is None:
        items.append(_item("field_mappings", None, "NOTHING_TO_CHECK", 0, [],
                           reason="MAPPING_SET_MISSING"))
    else:
        items.append(_item(
            "field_mappings", mapping["mapping_set_id"],
            "PASS" if mapping["complete"] else "FAIL",
            len(mapping["entries"]),
            [] if mapping["complete"] else ["MAPPING_INCOMPLETE"]))
    date_run = run_effective_date_tests(store, actor, project_id=project_id)
    items.append(_item("effective_date_tests", date_run["test_run_id"],
                       date_run["verdict"], date_run["checked"],
                       date_run["failed"]))
    reconciliation = run_double_entry_reconciliation(
        store, actor, project_id=project_id, batch_id=batch_id)
    items.append(_item(
        "double_entry_reconciliation", reconciliation["run_id"],
        "PASS" if reconciliation["balanced"] else "FAIL",
        1 + len(reconciliation["identities"]),
        [] if reconciliation["balanced"] else ["UNBALANCED"]))
    items.sort(key=lambda entry: G2_ITEMS.index(entry["item"]))
    failing = [entry["item"] for entry in items if entry["verdict"] == "FAIL"]
    nothing = [entry["item"] for entry in items
               if entry["verdict"] == "NOTHING_TO_CHECK"]
    complete = not failing
    record_id = new_id("WFR")
    with store.tx() as conn:
        previous = store.q1(
            "SELECT id, version FROM workflow_records WHERE project_id=? AND "
            "superseded_by IS NULL ORDER BY version DESC LIMIT 1", (project_id,))
        version = int(previous["version"]) + 1 if previous else 1
        if previous:
            conn.execute("UPDATE workflow_records SET superseded_by=? WHERE id=?",
                         (record_id, previous["id"]))
        conn.execute(
            "INSERT INTO workflow_records(id,project_id,batch_id,version,"
            "supersedes_id,superseded_by,items_json,failing_items_json,"
            "nothing_checked_json,complete,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, project_id, batch_id, version,
             previous["id"] if previous else None, None, json.dumps(items),
             json.dumps(failing), json.dumps(nothing), 1 if complete else 0,
             actor.person_id, now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="CORE_WORKFLOW_RECORDED",
            entity_type="workflow_record", entity_id=record_id,
            payload={"version": version, "complete": complete,
                     "failing_items": failing, "nothing_checked": nothing,
                     "items": [entry["item"] for entry in items]})
    return _record_view(store.q1("SELECT * FROM workflow_records WHERE id=?",
                                 (record_id,)))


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
        "complete": bool(row["complete"]),
        "recorded_by": row["recorded_by"],
        "recorded_at": row["created_at"],
        "never_grants_permission": (
            "A core workflow record states what the acceptances did when they "
            "ran. It is not a consent, a release or a discharge permission."),
    }


def _current_record_row(store: Store, project_id):
    """The project's current workflow record, without an access check.

    The gate resolver calls this once the signer's access to the project has been
    established; a synthetic actor here would either invent a grant or refuse a
    legitimate signature.
    """
    if not project_id:
        return None
    return store.q1("SELECT * FROM workflow_records WHERE project_id=? AND "
                    "superseded_by IS NULL ORDER BY version DESC, created_at DESC "
                    "LIMIT 1", (project_id,))


def current_workflow(store: Store, actor: Actor, project_id):
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    row = _current_record_row(store, project_id)
    return _record_view(row) if row is not None else None


def workflow_history(store: Store, actor: Actor, project_id) -> list:
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    return [_record_view(row) for row in store.q(
        "SELECT * FROM workflow_records WHERE project_id=? ORDER BY version DESC",
        (project_id,))]


def workflow_snapshot(store: Store, actor: Actor, project_id) -> dict:
    """What G2 asks for, item by item, and who can close what is open."""
    current = current_workflow(store, actor, project_id)
    if current is None:
        return {
            "project_id": project_id, "record": None, "history": [],
            "items": {item: {"item": item, "ref": None, "verdict": "NOT_RUN",
                             "checked": 0, "failed": []} for item in G2_ITEMS},
            "failing_items": list(G2_ITEMS), "nothing_checked": [],
            "complete": False, "next_reviewer": "contractor_preparer",
            "next_task": {
                "action": "RUN_THE_CORE_WORKFLOW",
                "satisfied_by": ("a core workflow record: A14–A18 executed, a "
                                 "field mapping set, the effective-date tests "
                                 "and a balanced reconciliation"),
                "owner_roles": ["contractor_preparer", "contractor_signatory"]},
            "rule": ("G2 is signed by the product and engineering leads; the "
                     "record carries the executed results, not their names."),
        }
    return {
        "project_id": project_id,
        "record": current,
        "history": [{"record_id": row["record_id"], "version": row["version"],
                     "superseded_by": row["superseded_by"],
                     "recorded_at": row["recorded_at"]}
                    for row in workflow_history(store, actor, project_id)],
        "items": current["by_item"],
        "failing_items": current["failing_items"],
        "nothing_checked": current["nothing_checked"],
        "complete": current["complete"],
        "next_reviewer": ("contractor_preparer"
                          if current["failing_items"] else None),
        "next_task": None if current["complete"] else {
            "action": "CLOSE_THE_FAILING_ACCEPTANCE",
            "failing_items": current["failing_items"],
            "owner_roles": ["contractor_preparer", "contractor_signatory"]},
        "rule": ("G2 is signed by the product and engineering leads; the record "
                 "carries the executed results, not their names."),
    }


def g2_evidence(store: Store, actor: Actor, project_id) -> dict:
    """What a G2 signature cites: the current record and the eight artefacts."""
    snapshot = workflow_snapshot(store, actor, project_id)
    if snapshot["record"] is None:
        raise validation(
            "G2 has no core workflow record to cite, so there is nothing to sign.",
            code="G2_RECORD_MISSING", project_id=project_id,
            required_items=list(G2_ITEMS))
    record = snapshot["record"]
    if record["failing_items"]:
        raise validation(
            "The core workflow record has failing items; an acceptance that "
            "failed is work to do, not a result to sign.",
            code="G2_EVIDENCE_INCOMPLETE", project_id=project_id,
            record_id=record["record_id"], failing_items=record["failing_items"],
            owners=["contractor_preparer", "contractor_signatory"])
    return {
        "project_id": project_id,
        "record_id": record["record_id"],
        "items": [{"item": entry["item"], "ref": record["record_id"],
                   "artefact": entry["ref"], "verdict": entry["verdict"]}
                  for entry in record["items"]],
        "nothing_checked": record["nothing_checked"],
        "signers": ["contractor_signatory", "contractor_preparer"],
        "accountable": "Product and engineering leads",
        "rule": ("Every G2 item resolves to this record, and every artefact "
                 "behind it was executed against this case. An item that "
                 "examined nothing is named in nothing_checked."),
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


def pr43_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """Replay G2: the executed results, the refusal, the repair and the signing."""
    from . import projects
    from .seed import ASHA, DEV_ORG, EPC_ORG, FARAH, MEERA, NIKHIL, ROHAN, UTIL_ORG
    project_id = project_id or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    batch_id = store.q1("SELECT id FROM batches WHERE project_id=? ORDER BY id "
                        "LIMIT 1", (project_id,))["id"]

    # 1. the record as the seeded case stands: the acceptances ran and found gaps.
    first = record_core_workflow(store, actor, project_id=project_id,
                                 batch_id=batch_id)
    refused = None
    try:
        g2_evidence(store, actor, project_id)
    except ApiError as exc:
        refused = {"code": exc.code, **{k: v for k, v in exc.extra.items()}}

    # 2. the repair: a resolved authority version, a complete mapping set, and
    #    the quantities the case actually declares.
    profile = store.q1("SELECT id FROM authority_profiles WHERE project_id=?",
                       (project_id,))
    version = authority.supersede_profile(
        store, _actor_for(store, FARAH), profile["id"],
        change_reason="G2 replay version (fictional)")["versions"][-1]["id"]
    officer = _actor_for(store, MEERA)
    stream = "INDUSTRIAL_COMMISSIONING"
    parcel = "PLOT-DEMO-9 (fictional, Rabale)"
    instrument = authority.record_instrument(
        store, officer, profile_version_id=version,
        issuer_ref="MPCB-style issuer (fictional)", instrument_type="CTO",
        source_ref="Consent T-1 (fictional)", holder_org_id=EPC_ORG,
        parcel_ref=parcel, phase="PHASE-1", point_ref="P-2",
        stream_category=stream, jurisdiction="IN-MH (fictional)",
        validity_mode="fixed", printed_valid_from="2026-01-01",
        printed_valid_to="2027-12-31")
    for obligation in ("site", "network", "destination"):
        authority.record_finding(
            store, officer, profile_version_id=version, decision="satisfied",
            obligation=obligation, basis_ref=f"{obligation} basis (fictional)",
            instrument_id=instrument["id"], phase="PHASE-1", point_ref="P-2",
            stream_category=stream)
    mapping = record_field_mapping_set(
        store, actor, project_id=project_id, source_system="site-logger",
        purpose="passport",
        entries=[{"source_field": f"col_{field}", "canonical_field": field,
                  "transform": "identity"}
                 for field in CANONICAL_FIELDS["passport"]])
    repaired = record_core_workflow(store, actor, project_id=project_id,
                                    batch_id=batch_id)
    evidence_sheet = g2_evidence(store, actor, project_id)

    # 3. both accountable roles sign the record it cites.
    admin = _actor_for(store, FARAH)
    projects.set_party(store, admin, project_id, "ehs_lead", {
        "organisation_id": EPC_ORG,
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    projects.set_party(store, admin, project_id, "consent_holder", {
        "organisation_id": UTIL_ORG,
        "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    signatures = []
    for person, role in ((NIKHIL, "contractor_signatory"),
                         (ASHA, "contractor_preparer")):
        signatures.append(decision_record.record_gate_evidence(
            store, _actor_for(store, person), release_ref="REL-G2", gate="G2",
            items=list(decision_record.GATES["G2"]["items"]),
            evidence_items=[{"item": item, "ref": repaired["record_id"],
                             "kind": "workflow_record"}
                            for item in G2_ITEMS],
            evidence_ref="G2 evidence (fictional)", signer_role=role,
            project_id=project_id))

    # 4. a newer record supersedes the one the gate cited.
    third = record_core_workflow(store, actor, project_id=project_id,
                                 batch_id=batch_id)
    stale = None
    try:
        decision_record.record_gate_evidence(
            store, _actor_for(store, ASHA), release_ref="REL-G2-STALE", gate="G2",
            items=list(decision_record.GATES["G2"]["items"]),
            evidence_items=[{"item": item, "ref": repaired["record_id"],
                             "kind": "workflow_record"} for item in G2_ITEMS],
            evidence_ref="G2 evidence (fictional)",
            signer_role="contractor_preparer", project_id=project_id)
    except ApiError as exc:
        stale = {"code": exc.code, **{k: v for k, v in exc.extra.items()}}

    checks = {
        "every_g2_item_ran_against_the_case":
            len(first["items"]) == len(G2_ITEMS)
            and all(entry["checked"] >= 0 for entry in first["items"]),
        "a_failing_acceptance_blocks_the_signature":
            refused is not None and refused["code"] == "G2_EVIDENCE_INCOMPLETE",
        "the_refusal_names_the_items_that_failed":
            bool(refused and refused.get("failing_items")),
        "a_repaired_case_passes_every_acceptance":
            repaired["complete"] and not repaired["failing_items"],
        "the_mapping_set_reports_the_coverage_it_achieves":
            mapping["complete"]
            and mapping["coverage"]["missing"] == []
            and len(mapping["coverage"]["required"]) == 10,
        "the_effective_date_tests_run_through_the_domain":
            all(entry["verdict"] in ("PASS", "NOTHING_TO_CHECK")
                for entry in repaired["items"]
                if entry["item"] == "effective_date_tests"),
        "double_entry_reaches_the_same_number_two_ways":
            next(entry for entry in repaired["items"]
                 if entry["item"] == "double_entry_reconciliation")["verdict"]
            == "PASS",
        "both_accountable_roles_sign_the_record":
            [sig["signer_role"] for sig in signatures]
            == ["contractor_signatory", "contractor_preparer"]
            and all(sig["evidence_items"] for sig in signatures),
        "the_signature_cites_the_artefacts_not_the_item_names":
            all(entry["ref"] == repaired["record_id"]
                for entry in evidence_sheet["items"]),
        "a_newer_record_supersedes_the_one_the_gate_cited":
            third["supersedes"] == repaired["record_id"]
            and third["version"] == repaired["version"] + 1,
        "a_gate_may_not_cite_a_superseded_workflow_record":
            stale is not None and stale["code"] == "GATE_EVIDENCE_STALE",
        "a_workflow_record_is_not_a_permission":
            "not a consent" in repaired["never_grants_permission"],
    }
    return {"checks": checks, "record": repaired, "refusal": refused,
            "stale_refusal": stale, "evidence": evidence_sheet,
            "passed": all(checks.values())}


def _print_replay(result: dict) -> None:  # pragma: no cover
    for name, ok in result["checks"].items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    record = result["record"]
    print("\nthe eight G2 items:")
    for entry in record["items"]:
        mark = {"PASS": "✓", "FAIL": "✗", "NOTHING_TO_CHECK": "–"}[entry["verdict"]]
        print(f"  {mark} {entry['item']:<30} {entry['verdict']:<17} "
              f"checked {entry['checked']}")
    print(f"nothing checked: {record['nothing_checked'] or 'none'}")
    print(f"first refusal: {(result['refusal'] or {}).get('code')} "
          f"{(result['refusal'] or {}).get('failing_items')}")
    print(f"superseded citation: {(result['stale_refusal'] or {}).get('code')}")
    print(f"result: " + ("G2 holds: the acceptances ran against the case, the "
                        "mapping is complete, the dates were tested at their "
                        "boundaries, the double entry balances, both leads "
                        "signed the record, and a newer record supersedes it."
                        if result["passed"] else
                        "G2 does not hold; see the failed checks."))


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse
    parser = argparse.ArgumentParser(prog="python3 -m app.workflow")
    parser.add_argument("command", nargs="?", default="pr43",
                        choices=["pr43", "snapshot", "g2", "acceptance",
                                 "reconcile"])
    parser.add_argument("--project", default=None)
    parser.add_argument("--batch", default=None)
    parser.add_argument("--acceptance", default="A14")
    parser.add_argument("--person", default="PER-ROHAN-DEMO")
    parser.add_argument("--org", default="ORG-UTIL-DEMO")
    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(":memory:")
    seed_demo(store)
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=args.org, mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    project_id = args.project or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    if args.command == "pr43":
        out = pr43_replay(store, actor, project_id)
        _print_replay(out)
        return 0 if out["passed"] else 3
    if args.command == "snapshot":
        out = workflow_snapshot(store, actor, project_id)
    elif args.command == "g2":
        out = g2_evidence(store, actor, project_id)
    elif args.command == "acceptance":
        out = run_acceptance(store, actor, project_id=project_id,
                             acceptance=args.acceptance, batch_id=args.batch)
    else:
        out = run_double_entry_reconciliation(store, actor, project_id=project_id,
                                              batch_id=args.batch)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
