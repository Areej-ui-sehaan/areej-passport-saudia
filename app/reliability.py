"""PR-29 availability and usability (PRD 11, reliability and usability).

The pilot target is 99.9% availability for core reads and writes, with a 95th
percentile under two seconds for case detail and under three seconds for a
normal commit, measured at 50 concurrent sessions over 100,000 case revisions
during a 30-minute mixed test with file workers active.  External signing is
excluded from the latency targets.

Three things make that a *record* rather than a claim:

* A **window** is opened before the load is applied.  It names the declared
  profile (concurrency, corpus size, write ratio, file workers, duration) and
  the sample floor.  A smaller rehearsal can therefore never be re-labelled as
  the pilot profile afterwards — the report says which profile it measured.
* Every **sample** names its operation class, latency, outcome and session.
  A read also carries the committed sequence it was served at and the head it
  observed.  ``served_seq < head_seq`` is a **stale** response: it is counted
  as stale and can never be counted as a successful live read, whatever the
  client claims — the recorder derives freshness from the sequence evidence,
  never from a boolean.
* A **safety-relevant defect** recorded against the window blocks release even
  when every percentage looks good (``verdict: "blocked"``).

Freshness is also served, not just measured: :func:`read_case_detail` reads the
case inside one lock against a captured committed head, so the watermark it
returns is a fact about that read, and :func:`freshness_state` hides any
indication of current authority once the confirmation is older than 30 seconds
(PRD 11, status freshness objective).
"""
from __future__ import annotations

import json
import math
from datetime import timedelta

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso, parse_instant

# --------------------------------------------------------------- objectives --
AVAILABILITY_TARGET = 0.999
READ_P95_TARGET_MS = 2000.0
WRITE_P95_TARGET_MS = 3000.0
FRESHNESS_CONFIRM_SECONDS = 30

CORE_READ_OPERATIONS = {
    "case_detail": "case detail read",
    "case_search": "case search / list read",
    "retention_obligations": "retention obligation read",
}
CORE_WRITE_OPERATIONS = {
    "case_commit": "normal case commit",
    "revision_add": "revision commit",
}
# PRD 11: the latency targets exclude external signing.  These are named so a
# signing sample is refused with an explanation instead of silently rejected.
EXCLUDED_OPERATIONS = {
    "signing_challenge": "external signing challenge",
    "signing_complete": "external signing completion",
    "signing_refuse": "external signing refusal",
}
OUTCOMES = {"OK", "ERROR", "TIMEOUT"}
DEFECT_SEVERITIES = {"SAFETY_RELEVANT", "NON_SAFETY"}
MAX_SAMPLES_PER_BATCH = 1000


def targets() -> dict:
    return {
        "availability": AVAILABILITY_TARGET,
        "read_p95_ms": READ_P95_TARGET_MS,
        "write_p95_ms": WRITE_P95_TARGET_MS,
        "measurement": {
            "target_concurrency": 50,
            "target_case_revisions": 100000,
            "write_ratio": 0.10,
            "planned_minutes": 30,
            "file_workers": "active",
        },
        "excludes": sorted(EXCLUDED_OPERATIONS.values()),
        "stale_reads_count_as": "NOT_A_SUCCESSFUL_LIVE_READ",
        "safety_defect_effect": "RELEASE_BLOCKED",
    }


# ------------------------------------------------------------------ helpers --
def head_seq(store: Store) -> int:
    """The committed sequence head: the watermark a live read is served at."""
    return int(store.q1("SELECT COALESCE(MAX(seq), 0) AS n FROM audit_events")["n"])


def operation_kind(operation) -> str:
    name = str(operation or "").strip()
    if name in CORE_READ_OPERATIONS:
        return "CORE_READ"
    if name in CORE_WRITE_OPERATIONS:
        return "CORE_WRITE"
    if name in EXCLUDED_OPERATIONS:
        raise validation(
            f"{name} is excluded from the availability targets: PRD 11 excludes "
            "external signing latency.",
            code="NOT_A_CORE_OPERATION", operation=name,
            excluded_operations=sorted(EXCLUDED_OPERATIONS),
            excluded_labels=sorted(EXCLUDED_OPERATIONS.values()))
    raise validation("Operation is not a named core read or write.",
                     code="OPERATION_UNKNOWN", operation=name,
                     core_operations=sorted(CORE_READ_OPERATIONS
                                            | CORE_WRITE_OPERATIONS))


def percentiles(values) -> dict:
    """Nearest-rank percentiles over the measured latencies.

    Reported with the sample size, because a percentile without ``n`` says
    nothing (PRD 11 asks for the percentiles, errors and sample sizes).
    """
    ordered = sorted(float(v) for v in values)
    n = len(ordered)

    def at(pct):
        if not n:
            return None
        rank = int(math.ceil(pct / 100.0 * n)) - 1
        return ordered[min(max(rank, 0), n - 1)]

    return {"samples": n, "p50_ms": at(50), "p95_ms": at(95),
            "p99_ms": at(99), "max_ms": (ordered[-1] if n else None)}


def freshness_state(freshness: dict, *, at=None) -> str:
    """``LIVE`` / ``STALE`` / ``UNCONFIRMED`` for a served freshness block.

    PRD 11: after 30 seconds without confirmation, hide any indication of
    current authority.  ``UNCONFIRMED`` means exactly that — not "live", and
    not "stale" either: the view simply may not claim to be current.
    """
    if not isinstance(freshness, dict):
        return "UNCONFIRMED"
    served = freshness.get("served_seq")
    head = freshness.get("head_seq")
    if served is None or head is None:
        return "UNCONFIRMED"
    if int(served) < int(head):
        return "STALE"
    confirmed = freshness.get("confirmed_at")
    if not confirmed:
        return "UNCONFIRMED"
    moment = parse_instant(at or now_iso(), "confirmed_at")
    confirmed_at = parse_instant(str(confirmed), "confirmed_at")
    if moment - confirmed_at > timedelta(seconds=FRESHNESS_CONFIRM_SECONDS):
        return "UNCONFIRMED"
    return "LIVE"


def _window_or_404(store: Store, window_id) -> dict:
    row = store.q1("SELECT * FROM reliability_windows WHERE id=?", (window_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _require_open(window: dict) -> None:
    if window["status"] != "open":
        raise validation(
            "This measurement window is closed; its report is final.",
            code="WINDOW_CLOSED", window_id=window["id"], verdict=window["verdict"])


def _defects(store: Store, window_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM reliability_defects WHERE window_id=? "
        "ORDER BY recorded_at, id", (window_id,))]


def _samples(store: Store, window_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM reliability_samples WHERE window_id=? ORDER BY id",
        (window_id,))]


def _corpus_revisions(store: Store, project_id) -> int | None:
    if not project_id:
        return None
    row = store.q1(
        "SELECT COUNT(*) AS n FROM batch_revisions r JOIN batches b "
        "ON b.id = r.batch_id WHERE b.project_id=?", (project_id,))
    return int(row["n"]) if row else 0


# ------------------------------------------------------------------ windows --
def open_window(store: Store, actor: Actor, *, project_id=None,
                purpose="MIXED_TEST", target_concurrency=50,
                target_case_revisions=100000, write_ratio=0.10,
                file_workers=0, planned_minutes=30.0, min_samples=None,
                sample_cap=None, corpus_ref="") -> dict:
    auth.check_action(store, actor, "availability_admin")
    if project_id:
        auth.accessible_project_or_404(store, actor, project_id)
    try:
        concurrency = int(target_concurrency)
        revisions = int(target_case_revisions)
        workers = int(file_workers or 0)
    except (TypeError, ValueError):
        raise validation("Concurrency, corpus size and file workers must be "
                         "whole numbers.", code="INVALID_PROFILE")
    if concurrency < 1:
        raise validation("A measurement needs at least one concurrent session.",
                         code="INVALID_PROFILE", target_concurrency=concurrency)
    if revisions < 0 or workers < 0:
        raise validation("Corpus size and file workers cannot be negative.",
                         code="INVALID_PROFILE")
    try:
        ratio = float(write_ratio)
        minutes = float(planned_minutes)
    except (TypeError, ValueError):
        raise validation("Write ratio and duration must be numbers.",
                         code="INVALID_PROFILE")
    if not 0 < ratio < 1:
        raise validation("The write ratio is a fraction of the mixed load, "
                         "exclusive of 0 and 1.",
                         code="INVALID_WRITE_RATIO", write_ratio=ratio)
    if minutes <= 0:
        raise validation("A measurement needs a positive planned duration.",
                         code="INVALID_PROFILE", planned_minutes=minutes)
    floor = int(min_samples) if min_samples else max(20, concurrency * 2)
    if floor < 1:
        raise validation("The sample floor must be positive.",
                         code="INVALID_PROFILE", min_samples=floor)
    cap = int(sample_cap) if sample_cap else None
    existing = store.q1(
        "SELECT * FROM reliability_windows WHERE status='open' AND "
        "COALESCE(project_id,'')=COALESCE(?,'')", (project_id,))
    if existing:
        raise validation(
            "A measurement window is already open for this scope; close it "
            "before opening another.", code="WINDOW_ALREADY_OPEN",
            window_id=existing["id"], opened_at=existing["opened_at"])
    pilot_profile = (concurrency >= 50 and revisions >= 100000
                     and minutes >= 30)
    window_id = new_id("AVW")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO reliability_windows(id,project_id,purpose,"
            "target_concurrency,target_case_revisions,write_ratio,file_workers,"
            "planned_minutes,sample_cap,min_samples,pilot_profile,corpus_ref,"
            "status,verdict,opened_at,opened_by_person,opened_by_org) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'open','PENDING',?,?,?)",
            (window_id, project_id, str(purpose or "MIXED_TEST"), concurrency,
             revisions, ratio, workers, minutes, cap, floor,
             1 if pilot_profile else 0, str(corpus_ref or ""), now,
             actor.person_id, actor.acting_org_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="AVAILABILITY_WINDOW_OPENED",
                           entity_type="reliability_window", entity_id=window_id,
                           payload={"target_concurrency": concurrency,
                                    "target_case_revisions": revisions,
                                    "write_ratio": ratio,
                                    "file_workers": workers,
                                    "planned_minutes": minutes,
                                    "pilot_profile": pilot_profile})
    return get_window(store, actor, window_id)


def get_window(store: Store, actor: Actor, window_id) -> dict:
    auth.check_action(store, actor, "search")
    window = _window_or_404(store, window_id)
    if window["status"] == "closed" and window["report_json"]:
        report = json.loads(window["report_json"])
        report["status"] = "closed"
        return report
    samples = _samples(store, window_id)
    defects = _defects(store, window_id)
    safety = [d for d in defects if d["severity"] == "SAFETY_RELEVANT"]
    return {
        "window_id": window["id"],
        "project_id": window["project_id"],
        "status": "open",
        "verdict": "BLOCKED" if safety else "PENDING",
        "release_blocked": bool(safety),
        "opened_at": window["opened_at"],
        "declared_profile": _declared_profile(window),
        "sample_size": len(samples),
        "samples_remaining": max(window["min_samples"] - len(samples), 0),
        "stale_reads": sum(1 for s in samples if s["fresh"] == 0),
        "errors": sum(1 for s in samples if s["outcome"] != "OK"),
        "defects": len(defects),
        "targets": targets(),
        "next_actions": (["CLEAR_SAFETY_DEFECT_BEFORE_RELEASE"] if safety
                         else ["RECORD_SAMPLES", "CLOSE_WINDOW"]),
    }


def list_windows(store: Store, actor: Actor, *, project_id=None) -> list:
    auth.check_action(store, actor, "search")
    sql = "SELECT * FROM reliability_windows"
    params: list = []
    if project_id:
        sql += " WHERE project_id=?"
        params.append(project_id)
    sql += " ORDER BY opened_at DESC, id"
    rows = store.q(sql, tuple(params))
    return [{"window_id": r["id"], "project_id": r["project_id"],
             "status": r["status"], "verdict": r["verdict"],
             "pilot_profile": bool(r["pilot_profile"]),
             "opened_at": r["opened_at"], "closed_at": r["closed_at"]}
            for r in rows]


# ------------------------------------------------------------------ samples --
def _freshness_error(code, message, index, **extra) -> ApiError:
    return ApiError(422, code, message,
                    next_actions=["SEND_SERVED_SEQ_AND_HEAD_SEQ"],
                    sample_index=index, **extra)


def _normalise_sample(store: Store, sample, index) -> dict:
    if not isinstance(sample, dict):
        raise validation("Each sample must be an object.",
                         code="INVALID_SAMPLE", sample_index=index)
    operation = str(sample.get("operation") or "").strip()
    try:
        kind = operation_kind(operation)
    except ApiError as exc:
        exc.extra["sample_index"] = index
        raise
    session_ref = str(sample.get("session_ref") or "").strip()
    if not session_ref:
        raise validation("Each sample names the session it was served on.",
                         code="SESSION_REQUIRED", sample_index=index)
    try:
        latency = float(sample.get("latency_ms"))
    except (TypeError, ValueError):
        raise validation("Each sample records its latency in milliseconds.",
                         code="INVALID_LATENCY", sample_index=index)
    if not math.isfinite(latency) or latency < 0:
        raise validation("Latency must be a finite, non-negative number of "
                         "milliseconds.", code="INVALID_LATENCY",
                         sample_index=index, latency_ms=latency)
    outcome = str(sample.get("outcome") or "").upper()
    if outcome not in OUTCOMES:
        raise validation("Outcome must be stated as OK, ERROR or TIMEOUT.",
                         code="INVALID_OUTCOME", sample_index=index,
                         allowed=sorted(OUTCOMES))
    fresh = None
    served = head = None
    if kind == "CORE_READ":
        served = sample.get("served_seq")
        head = sample.get("head_seq")
        if served is None or head is None:
            # PRD 11: a stale response cannot count as a successful live read.
            # Without sequence evidence there is nothing to prove either way.
            raise _freshness_error(
                "FRESHNESS_UNRECORDED",
                "A live read records the committed sequence it was served at "
                "and the head it observed; without them it cannot count as a "
                "successful live read.", index)
        try:
            served = int(served)
            head = int(head)
        except (TypeError, ValueError):
            raise _freshness_error(
                "FRESHNESS_UNRECORDED",
                "Sequence watermarks must be whole numbers.", index)
        if served < 0 or head < 0:
            raise _freshness_error(
                "FRESHNESS_UNRECORDED",
                "Sequence watermarks cannot be negative.", index)
        if served > head:
            raise _freshness_error(
                "IMPOSSIBLE_FRESHNESS",
                "A read cannot be served ahead of the committed head.",
                index, served_seq=served, head_seq=head)
        fresh = 1 if served == head else 0
        claimed = sample.get("fresh", sample.get("live"))
        if claimed is not None and bool(claimed) != bool(fresh):
            raise _freshness_error(
                "FRESHNESS_CONTRADICTED",
                "The freshness claim contradicts the sequence evidence; the "
                "evidence decides.", index, served_seq=served, head_seq=head,
                claimed=bool(claimed),
                derived="LIVE" if fresh else "STALE")
    return {
        "id": new_id("AVS"),
        "window_id": None,
        "operation": operation,
        "operation_kind": kind,
        "session_ref": session_ref,
        "latency_ms": latency,
        "outcome": outcome,
        "error_code": str(sample.get("error_code") or "")[:120],
        "served_seq": served,
        "head_seq": head,
        "fresh": fresh,
        "recorded_at": now_iso(),
    }


def record_samples(store: Store, actor: Actor, window_id, samples) -> dict:
    """Record observed operations.  Freshness is derived, never trusted."""
    auth.check_action(store, actor, "availability_admin")
    window = _window_or_404(store, window_id)
    _require_open(window)
    if not isinstance(samples, list) or not samples:
        raise validation("At least one sample is required.",
                         code="SAMPLES_REQUIRED")
    if len(samples) > MAX_SAMPLES_PER_BATCH:
        raise validation("Samples are recorded in batches.",
                         code="SAMPLE_BATCH_TOO_LARGE",
                         max_samples=MAX_SAMPLES_PER_BATCH, received=len(samples))
    cleaned = []
    for index, sample in enumerate(samples):
        row = _normalise_sample(store, sample, index)
        row["window_id"] = window_id
        cleaned.append(row)
    with store.tx() as conn:
        conn.executemany(
            "INSERT INTO reliability_samples(id,window_id,operation,"
            "operation_kind,session_ref,latency_ms,outcome,error_code,"
            "served_seq,head_seq,fresh,recorded_at) "
            "VALUES(:id,:window_id,:operation,:operation_kind,:session_ref,"
            ":latency_ms,:outcome,:error_code,:served_seq,:head_seq,:fresh,"
            ":recorded_at)", cleaned)
        stale = sum(1 for row in cleaned if row["fresh"] == 0)
        errors = sum(1 for row in cleaned if row["outcome"] != "OK")
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=window["project_id"],
                           actor_person_id=actor.person_id,
                           action="AVAILABILITY_SAMPLES_RECORDED",
                           entity_type="reliability_window", entity_id=window_id,
                           payload={"recorded": len(cleaned),
                                    "stale_reads": stale,
                                    "errors": errors,
                                    "operations": sorted({r["operation"]
                                                          for r in cleaned})})
    return {"window_id": window_id, "recorded": len(cleaned),
            "stale_reads": stale, "errors": errors}


def record_defect(store: Store, actor: Actor, window_id, *, severity,
                  summary, reference="") -> dict:
    auth.check_action(store, actor, "availability_admin")
    window = _window_or_404(store, window_id)
    _require_open(window)
    severity = str(severity or "").upper()
    if severity not in DEFECT_SEVERITIES:
        raise validation("Defect severity is SAFETY_RELEVANT or NON_SAFETY.",
                         code="DEFECT_SEVERITY_UNKNOWN", severity=severity,
                         allowed=sorted(DEFECT_SEVERITIES))
    summary = str(summary or "").strip()
    if not summary:
        raise missing_basis("summary (what happened, in one sentence)")
    defect_id = new_id("AVD")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO reliability_defects(id,window_id,severity,summary,"
            "reference,recorded_at,recorded_by_person,recorded_by_org) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (defect_id, window_id, severity, summary, str(reference or ""),
             now, actor.person_id, actor.acting_org_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=window["project_id"],
                           actor_person_id=actor.person_id,
                           action="AVAILABILITY_DEFECT_RECORDED",
                           entity_type="reliability_window", entity_id=window_id,
                           payload={"severity": severity, "summary": summary,
                                    "reference": str(reference or ""),
                                    "release_blocked": severity == "SAFETY_RELEVANT"})
    return {"id": defect_id, "window_id": window_id, "severity": severity,
            "summary": summary, "reference": str(reference or ""),
            "recorded_at": now,
            "release_blocked": severity == "SAFETY_RELEVANT"}


def accept_profile(store: Store, actor: Actor, window_id, *, basis,
                    confirmed_with="") -> dict:
    """Accept a profile below the pilot targets, with the basis on record.

    PRD 11 calls the pilot targets *proposed* and asks that hosting, traffic
    and support assumptions be confirmed with the partner.  A rehearsal that
    measured a smaller profile can therefore support a release only if that
    confirmation is recorded against the window — never by relabelling the
    rehearsal as the pilot profile.
    """
    auth.check_action(store, actor, "availability_admin")
    window = _window_or_404(store, window_id)
    if window["status"] != "open":
        raise validation("The profile acceptance is recorded before the "
                         "window closes; this report is final.",
                         code="WINDOW_NOT_OPEN", window_id=window["id"])
    if window["pilot_profile"]:
        raise validation(
            "This window already declares the pilot profile; no acceptance of "
            "a lesser profile is needed.", code="PROFILE_ACCEPTANCE_NOT_NEEDED",
            window_id=window["id"])
    basis = str(basis or "").strip()
    if not basis:
        raise missing_basis("basis (who confirmed hosting, traffic and support "
                            "assumptions for this lesser profile)")
    record = {"basis": basis,
              "confirmed_with": str(confirmed_with or "").strip(),
              "accepted_by_person": actor.person_id,
              "accepted_by_org": actor.acting_org_id,
              "accepted_at": now_iso()}
    with store.tx() as conn:
        conn.execute(
            "UPDATE reliability_windows SET profile_accepted_json=? WHERE id=?",
            (json.dumps(record, sort_keys=True), window_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=window["project_id"],
                           actor_person_id=actor.person_id,
                           action="AVAILABILITY_PROFILE_ACCEPTED",
                           entity_type="reliability_window", entity_id=window_id,
                           payload=record)
    return {"window_id": window_id, **record,
            "pilot_profile": False,
            "note": "The release gate accepts this window's PASS for its "
                    "declared profile only."}


# ------------------------------------------------------------------- report --
def _declared_profile(window: dict) -> dict:
    return {
        "target_concurrency": window["target_concurrency"],
        "target_case_revisions": window["target_case_revisions"],
        "write_ratio": window["write_ratio"],
        "file_workers": window["file_workers"],
        "planned_minutes": window["planned_minutes"],
        "pilot_profile": bool(window["pilot_profile"]),
        "min_samples": window["min_samples"],
        "profile_accepted": (json.loads(window["profile_accepted_json"])
                             if window.get("profile_accepted_json") else None),
    }


def _operation_block(rows, budget_ms) -> dict:
    stats = percentiles([r["latency_ms"] for r in rows])
    successes = 0
    stale = 0
    errors = 0
    timeouts = 0
    for row in rows:
        if row["outcome"] == "TIMEOUT":
            timeouts += 1
        elif row["outcome"] == "ERROR":
            errors += 1
        elif row["operation_kind"] == "CORE_READ" and row["fresh"] == 0:
            stale += 1
        else:
            successes += 1
    stats.update({
        "successes": successes, "stale": stale, "errors": errors,
        "timeouts": timeouts,
        "budget_ms": budget_ms,
        "within_budget": (stats["p95_ms"] is not None
                          and stats["p95_ms"] <= budget_ms),
    })
    return stats


def _build_report(store: Store, window: dict, *, actual_minutes=None) -> dict:
    samples = _samples(store, window["id"])
    defects = _defects(store, window["id"])
    safety = [d for d in defects if d["severity"] == "SAFETY_RELEVANT"]
    read_rows = [s for s in samples if s["operation_kind"] == "CORE_READ"]
    write_rows = [s for s in samples if s["operation_kind"] == "CORE_WRITE"]
    errors = sum(1 for s in samples if s["outcome"] != "OK")
    stale = sum(1 for s in read_rows if s["fresh"] == 0)
    successes = sum(
        1 for s in samples
        if s["outcome"] == "OK"
        and not (s["operation_kind"] == "CORE_READ" and s["fresh"] == 0))
    total = len(samples)
    operations = {}
    for name in sorted({s["operation"] for s in samples}):
        rows = [s for s in samples if s["operation"] == name]
        kind = rows[0]["operation_kind"]
        budget = (READ_P95_TARGET_MS if kind == "CORE_READ"
                  else WRITE_P95_TARGET_MS)
        operations[name] = {"kind": kind, **_operation_block(rows, budget)}
    declared = _declared_profile(window)
    observed_sessions = len({s["session_ref"] for s in samples})
    observed_revisions = _corpus_revisions(store, window["project_id"])
    minutes = (actual_minutes if actual_minutes is not None
               else window["actual_minutes"])
    if minutes is None:
        closed = parse_instant(now_iso(), "now")
        minutes = round((closed - parse_instant(window["opened_at"],
                                               "opened_at")).total_seconds() / 60.0, 3)

    reasons: list[str] = []
    next_actions: list[str] = []
    if safety:
        verdict = "BLOCKED"
        reasons.append("SAFETY_RELEVANT_DEFECT")
        next_actions.append("CLEAR_SAFETY_DEFECT_BEFORE_RELEASE")
    else:
        measured_reads = bool(read_rows)
        measured_writes = bool(write_rows)
        enough = total >= window["min_samples"] and measured_reads and measured_writes
        if not enough:
            verdict = "INSUFFICIENT_DATA"
            if not measured_reads:
                reasons.append("CORE_READ_NOT_MEASURED")
            if not measured_writes:
                reasons.append("CORE_WRITE_NOT_MEASURED")
            if total < window["min_samples"]:
                reasons.append("SAMPLE_SIZE_BELOW_MINIMUM")
            next_actions.append("RECORD_MORE_SAMPLES")
        else:
            verdict = "PASS"
            availability = successes / total
            if availability < AVAILABILITY_TARGET:
                reasons.append("AVAILABILITY_BELOW_TARGET")
            for name, block in operations.items():
                if not block["within_budget"]:
                    reasons.append(
                        "READ_LATENCY_ABOVE_TARGET" if block["kind"] == "CORE_READ"
                        else "WRITE_LATENCY_ABOVE_TARGET")
                    next_actions.append("PROFILE_THE_SLOW_PATH")
            if observed_sessions < window["target_concurrency"]:
                reasons.append("CONCURRENCY_NOT_REACHED")
            if (observed_revisions is not None and
                    observed_revisions < window["target_case_revisions"]):
                reasons.append("CORPUS_BELOW_DECLARED_SIZE")
            if minutes < window["planned_minutes"] * 0.95:
                reasons.append("RUNTIME_BELOW_DECLARED")
            if window["sample_cap"] is not None and total >= window["sample_cap"]:
                reasons.append("SAMPLE_CAP_REACHED")
            if reasons:
                verdict = "FAIL"
                next_actions.append("RERUN_AT_DECLARED_PROFILE")

    notes = [
        "Latency is measured in-process against the pilot store; hosting, "
        "network, identity-provider and file-transfer time are outside this "
        "measurement.",
        "A stale read is counted as stale and never as a successful live read "
        "(PRD 11).",
        "External signing is excluded from the latency targets (PRD 11).",
    ]
    if not declared["pilot_profile"]:
        notes.append(
            "This window did not declare the pilot profile (50 concurrent "
            "sessions, 100,000 case revisions, 30 minutes); its verdict applies "
            "only to the profile recorded here.")
        if declared["profile_accepted"]:
            notes.append("A lesser profile was accepted with a recorded basis: "
                         + declared["profile_accepted"]["basis"])
    if window["sample_cap"] is not None and total >= window["sample_cap"]:
        notes.append(f"The run stopped at the recorded sample cap of "
                     f"{window['sample_cap']} samples.")
    if not safety:
        notes.append("A safety-relevant defect blocks release even when the "
                     "percentages look good (PRD 11).")

    return {
        "window_id": window["id"],
        "project_id": window["project_id"],
        "purpose": window["purpose"],
        "status": "closed",
        "verdict": verdict,
        "verdict_label": {
            "PASS": "targets met for the declared profile",
            "FAIL": "one or more targets missed",
            "BLOCKED": "safety-relevant defect blocks release",
            "INSUFFICIENT_DATA": "not enough evidence to claim the target",
        }[verdict],
        "release_blocked": verdict != "PASS",
        "blocking_reasons": reasons,
        "next_actions": sorted(set(next_actions)),
        "opened_at": window["opened_at"],
        "closed_at": now_iso(),
        "observed_minutes": round(float(minutes or 0.0), 3),
        "declared_profile": declared,
        "observed": {
            "concurrency": observed_sessions,
            "case_revisions": observed_revisions,
            "file_workers": window["file_workers"],
        },
        "sample_size": total,
        "successes": successes,
        "stale_reads": stale,
        "errors": errors,
        "timeouts": sum(1 for s in samples if s["outcome"] == "TIMEOUT"),
        "availability": (round(successes / total, 6) if total else None),
        "error_rate": (round(errors / total, 6) if total else None),
        "stale_rate": (round(stale / total, 6) if total else None),
        "operations": operations,
        "defects": {
            "safety_relevant": len(safety),
            "non_safety": len(defects) - len(safety),
            "items": [{k: d[k] for k in ("id", "severity", "summary",
                                          "reference", "recorded_at")}
                      for d in defects],
        },
        "targets": targets(),
        "notes": notes,
    }


def close_window(store: Store, actor: Actor, window_id, *,
                 actual_minutes=None) -> dict:
    auth.check_action(store, actor, "availability_admin")
    window = _window_or_404(store, window_id)
    if window["status"] != "open":
        raise validation("This measurement window is already closed.",
                         code="WINDOW_NOT_OPEN", window_id=window["id"],
                         verdict=window["verdict"])
    report = _build_report(store, window, actual_minutes=actual_minutes)
    with store.tx() as conn:
        conn.execute(
            "UPDATE reliability_windows SET status='closed', verdict=?, "
            "closed_at=?, actual_minutes=?, report_json=?, "
            "blocking_reasons_json=? WHERE id=?",
            (report["verdict"], report["closed_at"],
             report["observed_minutes"],
             json.dumps(report, sort_keys=True),
             json.dumps(report["blocking_reasons"]), window_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=window["project_id"],
                           actor_person_id=actor.person_id,
                           action="AVAILABILITY_WINDOW_CLOSED",
                           entity_type="reliability_window", entity_id=window_id,
                           payload={"verdict": report["verdict"],
                                    "availability": report["availability"],
                                    "stale_reads": report["stale_reads"],
                                    "sample_size": report["sample_size"],
                                    "blocking_reasons": report["blocking_reasons"],
                                    "safety_relevant_defects":
                                        report["defects"]["safety_relevant"]})
    return report


def status(store: Store, actor: Actor, *, project_id=None) -> dict:
    """The release gate: what the last closed measurement actually supports."""
    auth.check_action(store, actor, "search")
    sql = "SELECT * FROM reliability_windows"
    params: list = []
    if project_id:
        sql += " WHERE project_id=?"
        params.append(project_id)
    sql += " ORDER BY opened_at DESC, id DESC"
    rows = store.q(sql, tuple(params))
    closed = next((dict(r) for r in rows if r["status"] == "closed"), None)
    opened = next((dict(r) for r in rows if r["status"] == "open"), None)
    blocking: list[str] = []
    next_actions: list[str] = []
    latest = None
    if closed:
        report = json.loads(closed["report_json"] or "{}")
        latest = {
            "window_id": closed["id"],
            "verdict": closed["verdict"],
            "availability": report.get("availability"),
            "stale_reads": report.get("stale_reads"),
            "sample_size": report.get("sample_size"),
            "operations": {name: {"p50_ms": b["p50_ms"], "p95_ms": b["p95_ms"],
                                  "p99_ms": b["p99_ms"], "samples": b["samples"],
                                  "budget_ms": b["budget_ms"]}
                           for name, b in (report.get("operations") or {}).items()},
            "pilot_profile": (report.get("declared_profile") or {}).get(
                "pilot_profile"),
            "declared_profile": report.get("declared_profile") or {},
            "profile_accepted": (report.get("declared_profile") or {}).get(
                "profile_accepted"),
            "closed_at": closed["closed_at"],
            "blocking_reasons": report.get("blocking_reasons") or [],
        }
        accepted = (report.get("declared_profile") or {}).get("profile_accepted")
        if closed["verdict"] == "PASS" and not latest["pilot_profile"] and \
                not accepted:
            # A rehearsal PASS is evidence about the rehearsal.  PRD 11's
            # targets are the pilot profile, so the gate needs either that or
            # a recorded acceptance of the lesser profile.
            blocking.append("NO_PILOT_PROFILE_MEASUREMENT")
            next_actions.append("RUN_PILOT_PROFILE_TEST")
        if closed["verdict"] != "PASS":
            blocking.extend(latest["blocking_reasons"]
                            or [f"VERDICT_{closed['verdict']}"])
            next_actions.extend(report.get("next_actions") or [])
    else:
        blocking.append("NO_CLOSED_MEASUREMENT")
        next_actions.append("RUN_MIXED_TEST")
    if opened:
        safety = [d for d in _defects(store, opened["id"])
                  if d["severity"] == "SAFETY_RELEVANT"]
        if safety:
            blocking.append("SAFETY_RELEVANT_DEFECT")
            next_actions.append("CLEAR_SAFETY_DEFECT_BEFORE_RELEASE")
    if latest and latest["verdict"] == "PASS" and not blocking:
        gate_basis = ("PILOT_PROFILE_PASS" if latest["pilot_profile"]
                      else "ACCEPTED_PROFILE_PASS")
    else:
        gate_basis = "NO_PASSING_MEASUREMENT"
    return {
        "targets": targets(),
        "gate_basis": gate_basis,
        "latest_closed": latest,
        "open_window": ({"window_id": opened["id"],
                         "opened_at": opened["opened_at"],
                         "samples": len(_samples(store, opened["id"]))}
                        if opened else None),
        "release_blocked": bool(blocking),
        "blocking_reasons": sorted(set(blocking)),
        "next_actions": sorted(set(next_actions)),
    }


# ------------------------------------------------------------------ live read --
def read_case_detail(store: Store, actor: Actor, batch_id) -> dict:
    """A core read that states the watermark it was served at.

    The head is captured and the case assembled under the same lock, so
    ``served_seq == head_seq`` is a property of this read rather than a claim
    about it.  A reader served from anything older reports the older sequence
    and is measured as stale.
    """
    started = now_iso()
    with store.tx() as conn:
        head = int(conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS n FROM audit_events").fetchone()["n"])
        detail = cases.get_batch(store, actor, batch_id)
    freshness = {
        "served_seq": head,
        "head_seq": head,
        "live": True,
        "state": "LIVE",
        "source": "primary",
        "confirmed_at": now_iso(),
        "confirmed_from": started,
        "stale_after_seconds": FRESHNESS_CONFIRM_SECONDS,
    }
    return {"batch": detail, "freshness": freshness}
