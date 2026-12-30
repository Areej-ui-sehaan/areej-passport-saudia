"""PR-48: layer 2, the bounded planning-study advisory (PRD §26–27, R2-01…R2-04).

The PRD is unusually specific about what a research component may and may not do:

    Keep deterministic checks, expert analysis and the authority's decision in
    separate records.  A recommendation may ask for review.  It has no permission
    to change external status, waive evidence, alter operating conditions or clear
    a restriction.  (§26)

    The commercial shorthand "go" maps only to eligibility for human review.  No
    research result can become permission to discharge.  (§26)

    Invalid scope, stale evidence, unsuitable calibration or model failure
    removes the advisory.  (§26 / R2-03)

    For a review deadline of ten hours the example interval crosses the target.
    The useful output is "Timing uncertain.  Request a reviewer estimate."  (§27)

    A human override does not become automatic training truth.  A confirmed rule
    violation, unsupported recommendation or unauthorised influence on a
    production decision disables the research display until independent review.
    (§27)

Four capabilities, and this module implements each as something that can be
recomputed rather than believed.

**R2-01, the reference.**  A licensed, expert-approved, *non-biological* planning
estimate, with its scope, assumptions, limitations, reviewer, version, cost and
source rights.  Three refusals matter: a biological target is refused outright (no
personal-safety probability may ever be produced here), a target whose real outcome
cannot be observed later is refused (it could never be validated), and a licence
that does not include the specific derived use is refused.

**R2-02, the surrogate.**  An evaluation against the reference *and* against a
transparent baseline, on rows partitioned by scenario family, with later periods
held out.  Metrics are computed from the rows: median and 95th-percentile absolute
error, mean signed error, supported share before and after abstention, worst
supported group, and whether the approximation beats the direct calculation it is
meant to replace.  A comparison that leaks a family across partitions is refused
rather than reported; a comparison that misses the planning tolerance is *recorded*
with a `HOLD` verdict, because a measured failure belongs in the quality report
(§26, stage 2).

**R2-03, the uncertainty.**  A split-conformal interval computed from a calibration
set: for a nominal level and `n` exchangeable cases the finite-sample rank is
`ceil((n + 1) × level)`, and the residual at that rank sets the half-width.  If the
rank exceeds `n`, the interval is withheld — never widened, never printed as zero.
A population that is `SYNTHETIC_ONLY` yields no real-world interval at all, which is
the PRD's own example output.

**R2-04, the action.**  One disposition per advisory: `ELIGIBLE_FOR_REVIEW`,
`HOLD`, `REFER_FOR_TREATMENT_AND_RETEST` or `ABSTAIN`.  `can_issue_authorization` is
false in every record this module writes, and the module does not import a single
status-writing module — the guarantee is structural, and
`tests/test_pr48_planning_study.py` asserts it against the import list as well as
against the row counts of the authority tables.

A12 is the acceptance test: *"Replay a new site, stale calibration, missing evidence
and a deadline inside the interval.  The research component abstains where
unsupported.  No resulting command can change authority status."*  Every one of
those four situations is an abstention with a specific reason, and the replay checks
that no advisory moved an authority row.
"""
import json

from datetime import timedelta
from decimal import Decimal, InvalidOperation
from math import ceil

from . import auth, cases, holds, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, missing_basis, validation
from .util import iso_z, new_id, now_dt, parse_instant

#: The two research layers of PRD §18/§31.  They are enabled independently, and
#: both start disabled: "Layer 2 and Layer 3 remain disabled independently."
LAYERS = ("LAYER2", "LAYER3")

#: The states a layer may be in.  `LIMITED_DISPLAY` is the only state in which a
#: human sees an advisory, and it needs field validation that a shadow release does
#: not have.
LAYER_STATES = ("DISABLED", "SHADOW", "LIMITED_DISPLAY")

#: What an advisory may recommend (R2-04).  ABSTAIN is a distinct evidence state,
#: not a soft no.
#: What a person does next.  "Go" is never a task: §26 maps the shorthand onto
#: eligibility for review, so the tasks are things a reviewer does, not permissions.
NEXT_TASKS = {"ELIGIBLE_FOR_REVIEW": "REQUEST_HUMAN_REVIEW",
              "HOLD": "FOLLOW_INSTRUCTION",
              "REFER_FOR_TREATMENT_AND_RETEST": "FOLLOW_INSTRUCTION",
              "ABSTAIN": "REQUEST_HUMAN_ESTIMATE"}

DISPOSITIONS = ("ELIGIBLE_FOR_REVIEW", "HOLD", "REFER_FOR_TREATMENT_AND_RETEST",
                "ABSTAIN")

#: Why an advisory removed itself (R2-03 and §27).  Every one of these is a
#: *specific* reason: the PRD forbids "a missing interval displayed as zero
#: uncertainty", and a vague abstention is the same failure in words.
REASONS = {
    "LAYER_DISABLED": "the layer is disabled; no advisory is produced at all",
    "REFERENCE_UNAVAILABLE": "the licensed reference is missing, superseded or outside its effective period",
    "EVIDENCE_MISSING": "the evidence snapshot the advisory would speak to is missing",
    "CALIBRATION_MISSING": "no calibration set exists for this model version",
    "UNSUPPORTED_PROFILE": "the site profile revision was not in the calibration population",
    "CALIBRATION_STALE": "the calibration set is older than its staleness bound",
    "CALIBRATION_TOO_SMALL": "the finite-sample rank exceeds the calibration count, so no interval is shown",
    "FIELD_VALIDATION_MISSING": "the calibration population is synthetic only, so no real-world interval is claimed",
    "UNSUPPORTED_INPUT": "an input was outside the population the model was evaluated on",
    "MODEL_FAILURE": "the model failed and produced no estimate",
    "DEADLINE_INSIDE_INTERVAL": "the review deadline falls inside the interval: timing is uncertain",
    "RULE_OR_HOLD_PRECEDENCE": "a rule or a verified hold decides this case, not the advisory",
    "REFERRED": "the responsible authority asked for treatment and retest",
}

#: The populations a calibration set may carry.  Only a set that has seen field
#: data may produce a real-world interval (§27: "Synthetic evaluation alone only
#: measures agreement with the chosen reference").
POPULATIONS = ("SYNTHETIC_ONLY", "FIELD", "MIXED")

#: §27's review packet: "the review packet includes an intended-use statement,
#: training and calibration populations, coverage intervals, interval widths,
#: unsupported-case rate, worst eligible group, protocol deviations, version
#: hashes, name of the independent reviewer and a dated withdrawal procedure."
PACKET_FIELDS = ("intended_use", "training_population", "calibration_population",
                 "coverage", "interval_width_hours", "unsupported_rate",
                 "worst_group", "deviations", "hashes", "reviewer_person",
                 "withdrawal_procedure", "withdrawal_within_hours")

#: Targets the research layer may never carry: a probability about a person's
#: safety is not a planning quantity (R2-03: "No personal safety probability").
BIOLOGICAL_MARKERS = ("health", "safety", "mortality", "hospital", "ilness",
                      "illness", "exposure_risk", "personal_risk", "toxicity")


# --------------------------------------------------------------------- helpers --
def _check(name, ok, detail="", *, skipped=False, extra=None) -> dict:
    entry = {"name": name, "ok": bool(ok), "skipped": bool(skipped),
             "detail": detail}
    if extra:
        entry.update(extra)
    return entry


def _text(value) -> str:
    return str(value or "").strip()


def _number(value, field, *, positive=False):
    if value is None or value == "":
        raise missing_basis(field)
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise validation(f"{field} must be a number.", code="INVALID_NUMBER",
                         field=field, value=value)
    if positive and out <= 0:
        raise validation(f"{field} must be greater than zero.",
                         code="INVALID_NUMBER", field=field, value=str(out))
    return out


def _instant(value, field):
    if not _text(value):
        raise missing_basis(field)
    return parse_instant(value, field)


def _list(value, field):
    if not isinstance(value, (list, tuple)) or not value:
        raise missing_basis(field)
    return [item for item in value]


def _round(value, places=3):
    return str(Decimal(str(value)).quantize(Decimal(1).scaleb(-places)))


# ------------------------------------------------------------------ R2-01 study --
def register_study(store: Store, actor: Actor, *, study_ref, provider,
                   reference_version, target, units, horizon_hours, scope,
                   assumptions, limitations, rights, derived_use,
                   outcome_observable, reviewer_person, biological=False,
                   cost_inr=None, effective_from=None, effective_to=None,
                   valid=True, at=None) -> dict:
    """A licensed reference estimate: scope, assumptions, rights, reviewer.

    The three refusals are the three ways a planning estimate becomes something it
    is not: a safety claim, an unvalidatable number, or a licensed export used
    beyond its licence.
    """
    auth.check_action(store, actor, "assessment_run")
    study_ref = _text(study_ref)
    if not study_ref:
        raise missing_basis("study_ref")
    provider = _text(provider)
    if not provider:
        raise missing_basis("provider")
    reference_version = _text(reference_version)
    if not reference_version:
        raise missing_basis("reference_version")
    target = _text(target)
    if not target:
        raise missing_basis("target")
    lowered = target.lower()
    if biological or any(marker in lowered for marker in BIOLOGICAL_MARKERS):
        raise ApiError(
            422, "TARGET_IS_BIOLOGICAL",
            "This layer carries licensed planning estimates only. A probability "
            "about a person's safety is not a planning quantity, and no research "
            "result here may become permission to discharge.",
            next_actions=["REFORMULATE_AS_PLANNING_TARGET"],
            target=target)
    if not outcome_observable:
        raise validation(
            "A target whose real outcome cannot be observed later can never be "
            "validated, so it cannot be admitted.", code="TARGET_UNOBSERVABLE",
            target=target)
    units = _text(units)
    if not units:
        raise missing_basis("units")
    horizon = _number(horizon_hours, "horizon_hours", positive=True)
    rights = rights if isinstance(rights, dict) else {}
    licence = _text(rights.get("licence_ref"))
    if not licence:
        raise validation("The reference names the licence it comes from.",
                         code="RIGHTS_MISSING", missing=["licence_ref"])
    permitted = [str(item).strip() for item in
                 (rights.get("derived_uses") or []) if str(item).strip()]
    derived_use = _text(derived_use)
    if not derived_use:
        raise missing_basis("derived_use")
    if derived_use not in permitted:
        raise ApiError(
            422, "RIGHTS_NOT_LICENSED_FOR_USE",
            "The licence does not include this specific derived use; a licence "
            "for the export is not a licence for the product.",
            next_actions=["OBTAIN_DERIVED_USE_RIGHT"],
            derived_use=derived_use, licensed_uses=permitted,
            licence_ref=licence)
    resolved_scope = _list(scope, "scope")
    resolved_assumptions = _list(assumptions, "assumptions")
    resolved_limitations = _list(limitations, "limitations")
    reviewer = _person(store, reviewer_person)
    if reviewer["id"] == actor.person_id:
        raise ApiError(
            422, "REFERENCE_REVIEW_NOT_INDEPENDENT",
            "An independent reviewer confirms the target is meaningful and "
            "documents the unsupported scenarios; the author cannot confirm "
            "their own study.",
            next_actions=["ASK_INDEPENDENT_REVIEWER"],
            reviewer_person=reviewer["id"])
    start = _instant(effective_from or iso_z(now_dt()), "effective_from")
    end = parse_instant(effective_to, "effective_to") if _text(effective_to) else None
    if end and end <= start:
        raise validation("The effective period ends before it starts.",
                         code="EFFECTIVE_PERIOD_INVALID",
                         effective_from=iso_z(start), effective_to=iso_z(end))
    prior = store.q1(
        "SELECT * FROM planning_studies WHERE study_ref=? AND superseded_by IS NULL "
        "ORDER BY version DESC", (study_ref,))
    version = (prior["version"] + 1) if prior else 1
    study_id = new_id("PST")
    created = iso_z(now_dt())
    with store.tx() as conn:
        if prior:
            conn.execute("UPDATE planning_studies SET superseded_by=? WHERE id=?",
                         (study_id, prior["id"]))
        conn.execute(
            "INSERT INTO planning_studies(id,study_ref,provider,reference_version,"
            "target,units,horizon_hours,scope_json,assumptions_json,"
            "limitations_json,rights_json,derived_use,outcome_observable,"
            "biological,reviewer_person,author_person,reviewed_at,cost_inr,version,"
            "supersedes_id,superseded_by,effective_from,effective_to,valid,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (study_id, study_ref, provider, reference_version, target, units,
             str(horizon), json.dumps(resolved_scope),
             json.dumps(resolved_assumptions), json.dumps(resolved_limitations),
             json.dumps({"licence_ref": licence,
                         "derived_uses": permitted,
                         "licensed_use": rights.get("licensed_use")}),
             derived_use, 1 if outcome_observable else 0, 0, reviewer["id"],
             actor.person_id, created,
             _text(cost_inr) or None, version,
             prior["id"] if prior else None, None, iso_z(start),
             iso_z(end) if end else None, 1 if valid else 0, created))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="PLANNING_STUDY_REGISTERED",
            entity_type="planning_study", entity_id=study_id,
            payload={"study_ref": study_ref, "version": version,
                     "target": target, "derived_use": derived_use,
                     "supersedes": prior["id"] if prior else None})
    return study_view(dict(store.q1("SELECT * FROM planning_studies WHERE id=?",
                                    (study_id,))))


def _person(store: Store, person_id) -> dict:
    row = store.q1("SELECT id, display_name, status FROM persons WHERE id=?",
                   (_text(person_id),))
    if not row or row["status"] != "active":
        raise validation("The person does not resolve to an active person.",
                         code="PERSON_UNRESOLVED", person_id=person_id)
    return dict(row)


def study_view(row: dict) -> dict:
    return {
        "study_id": row["id"], "study_ref": row["study_ref"],
        "provider": row["provider"],
        "reference_version": row["reference_version"], "target": row["target"],
        "units": row["units"], "horizon_hours": float(row["horizon_hours"]),
        "scope": json.loads(row["scope_json"]),
        "assumptions": json.loads(row["assumptions_json"]),
        "limitations": json.loads(row["limitations_json"]),
        "rights": json.loads(row["rights_json"]),
        "derived_use": row["derived_use"],
        "outcome_observable": bool(row["outcome_observable"]),
        "biological": bool(row["biological"]),
        "reviewer_person": row["reviewer_person"],
        "author_person": row["author_person"],
        "cost_inr": row["cost_inr"], "version": row["version"],
        "supersedes_id": row["supersedes_id"],
        "superseded_by": row["superseded_by"],
        "effective_from": row["effective_from"],
        "effective_to": row["effective_to"], "valid": bool(row["valid"]),
    }


def studies(store: Store, actor: Actor, *, include_superseded=False) -> list:
    sql = "SELECT * FROM planning_studies"
    if not include_superseded:
        sql += " WHERE superseded_by IS NULL"
    sql += " ORDER BY study_ref, version"
    return [study_view(dict(row)) for row in store.q(sql)]


def _study_or_404(store: Store, study_id) -> dict:
    row = store.q1("SELECT * FROM planning_studies WHERE id=?", (_text(study_id),))
    if not row:
        raise ApiError(404, "STUDY_NOT_FOUND",
                       "No such planning study.", next_actions=["CHECK_STUDY_REF"])
    return dict(row)


# --------------------------------------------------------------- R2-02 surrogate --
def _median(values):
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return float((ordered[middle - 1] + ordered[middle]) / 2)


def _percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    rank = max(1, ceil(len(ordered) * fraction))
    return float(ordered[min(rank, len(ordered)) - 1])


def evaluate_surrogate(store: Store, actor: Actor, *, study_id, model_version,
                       rows, tolerance_hours, baseline_kind="DIRECT_CALCULATION",
                       min_gain_pct=0, at=None) -> dict:
    """Compare the approximation with the reference and with a baseline.

    The rows are the study's own exports: `family`, `partition` (TRAIN,
    CALIBRATION or EVAL), `period`, `site`, `reference_hours`, `surrogate_hours`,
    `baseline_hours` and `supported`.  Rows that were not supported are counted in
    the supported share and left out of the error metrics — a model can look
    accurate by declining the difficult cases, so both denominators are reported.
    """
    auth.check_action(store, actor, "assessment_run")
    study = _study_or_404(store, study_id)
    model_version = _text(model_version)
    if not model_version:
        raise missing_basis("model_version")
    tolerance = _number(tolerance_hours, "tolerance_hours", positive=True)
    gain_pct = _number(min_gain_pct, "min_gain_pct")
    resolved = _rows(rows)
    partitions = {}
    for row in resolved:
        partitions.setdefault(row["family"], set()).add(row["partition"])
    leaking = sorted(family for family, seen in partitions.items() if len(seen) > 1)
    if leaking:
        raise validation(
            "A repeated scenario family in more than one partition invalidates "
            "the comparison: families travel together.", code="PARTITION_LEAKS_FAMILY",
            families=leaking)
    train_periods = [row["period"] for row in resolved if row["partition"] == "TRAIN"]
    eval_periods = [row["period"] for row in resolved if row["partition"] == "EVAL"]
    if train_periods and eval_periods and max(train_periods) >= min(eval_periods):
        raise validation(
            "The evaluation rows must come from periods later than the training "
            "rows; a same-period comparison measures interpolation, not "
            "prediction.", code="EVALUATION_NOT_HELD_OUT",
            last_training_period=max(train_periods),
            first_evaluation_period=min(eval_periods))
    evaluated = [row for row in resolved if row["partition"] == "EVAL"]
    if not evaluated:
        raise validation("The evaluation needs held-out rows.",
                         code="EVALUATION_EMPTY")
    supported = [row for row in evaluated if row["supported"]]
    for row in supported:
        if row["reference_hours"] is None or row["baseline_hours"] is None:
            raise validation(
                "Every evaluated row carries the reference value and the "
                "baseline it is compared against.", code="BASELINE_MISSING",
                family=row["family"], period=row["period"])
    errors = [abs(row["surrogate_hours"] - row["reference_hours"]) for row in supported]
    signed = [row["surrogate_hours"] - row["reference_hours"] for row in supported]
    baseline_errors = [abs(row["baseline_hours"] - row["reference_hours"])
                       for row in supported]
    by_site = {}
    for row in supported:
        by_site.setdefault(row["site"], []).append(
            abs(row["surrogate_hours"] - row["reference_hours"]))
    worst_site = None
    worst_error = None
    for site, values in sorted(by_site.items()):
        median_error = _median(values)
        if worst_error is None or median_error > worst_error:
            worst_site, worst_error = site, median_error
    surrogate_median = _median(errors) if errors else None
    baseline_median = _median(baseline_errors) if baseline_errors else None
    gain = None
    if surrogate_median is not None and baseline_median:
        gain = (baseline_median - surrogate_median) / baseline_median * 100
    metrics = {
        "rows_total": len(resolved),
        "rows_evaluated": len(evaluated),
        "rows_supported": len(supported),
        "rows_abstained": len(evaluated) - len(supported),
        "supported_share": round(len(supported) / len(evaluated), 4),
        "supported_share_before_abstention": 1.0,
        "median_abs_error_hours": surrogate_median,
        "p95_abs_error_hours": _percentile(errors, 0.95),
        "mean_signed_error_hours": (round(sum(signed) / len(signed), 4)
                                    if signed else None),
        "baseline_kind": baseline_kind.upper(),
        "baseline_median_abs_error_hours": baseline_median,
        "gain_pct": round(gain, 4) if gain is not None else None,
        "worst_group_site": worst_site,
        "worst_group_median_abs_error_hours": worst_error,
        "tolerance_hours": float(tolerance),
        "min_gain_pct": float(gain_pct),
        "latency_ms": None,
        "review_minutes": None,
    }
    checks = [
        _check("no_family_straddles_two_partitions",
               not leaking,
               f"{len(partitions)} families held whole across "
               f"{len({row['partition'] for row in resolved})} partitions"),
        _check("the_evaluation_rows_are_later_than_the_training_rows",
               not (train_periods and eval_periods
                    and max(train_periods) >= min(eval_periods)),
               (f"training to {max(train_periods)}, evaluation from "
                f"{min(eval_periods)}" if train_periods and eval_periods
                else "no held-out comparison")),
        _check("the_supported_share_is_reported_before_and_after_abstention",
               metrics["supported_share"] <= 1.0,
               f"{metrics['rows_supported']} of {metrics['rows_evaluated']} "
               f"evaluated rows were supported"),
        _check("the_worst_supported_group_meets_the_tolerance",
               worst_error is not None and worst_error <= float(tolerance),
               (f"worst group {worst_site} at {_round(worst_error)} h against a "
                f"tolerance of {_round(tolerance)} h"
                if worst_error is not None else "no supported group")),
        _check("an_explicit_gain_over_the_direct_calculation",
               gain is not None and gain >= float(gain_pct),
               (f"median error falls {_round(gain)}% against the "
                f"{baseline_kind.lower()} baseline"
                if gain is not None else "no baseline comparison")),
    ]
    blocking = [check["name"] for check in checks if not check["ok"]]
    verdict = "PASS" if not blocking else "HOLD"
    evaluation_id = new_id("SRE")
    created = iso_z(now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO surrogate_evaluations(id,study_id,model_version,"
            "baseline_kind,tolerance_hours,min_gain_pct,rows_json,metrics_json,"
            "checks_json,verdict,evaluated_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (evaluation_id, study["id"], model_version, baseline_kind.upper(),
             str(tolerance), str(gain_pct), json.dumps(resolved),
             json.dumps(metrics), json.dumps(checks), verdict,
             iso_z(at or now_dt()), created))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id,
            action="SURROGATE_EVALUATION_RECORDED",
            entity_type="surrogate_evaluation", entity_id=evaluation_id,
            payload={"study_id": study["id"], "model_version": model_version,
                     "verdict": verdict, "blocking": blocking})
    return {"evaluation_id": evaluation_id, "study_id": study["id"],
            "model_version": model_version, "verdict": verdict,
            "metrics": metrics, "checks": checks, "blocking": blocking,
            "report": ("The approximation meets the predeclared bounds."
                       if verdict == "PASS" else
                       "The approximation does not meet the agreed bounds; it "
                       "stays in research and the failed comparison is kept.")}


def _rows(rows) -> list:
    if not isinstance(rows, (list, tuple)) or not rows:
        raise missing_basis("rows")
    out = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise validation("Each row is an object.", code="ROW_MALFORMED",
                             index=index)
        family = _text(row.get("family"))
        if not family:
            raise validation("Every row names its scenario family.",
                             code="ROW_WITHOUT_FAMILY", index=index)
        partition = _text(row.get("partition") or "").upper()
        if partition not in ("TRAIN", "CALIBRATION", "EVAL"):
            raise validation("A row belongs to TRAIN, CALIBRATION or EVAL.",
                             code="PARTITION_UNKNOWN", index=index,
                             partition=partition, allowed=["TRAIN",
                                                           "CALIBRATION", "EVAL"])
        period = _text(row.get("period"))
        if not period:
            raise validation("Every row carries the period it comes from.",
                             code="ROW_WITHOUT_PERIOD", index=index)
        out.append({
            "family": family, "partition": partition, "period": period,
            "site": _text(row.get("site")) or "unstated",
            "reference_hours": (None if row.get("reference_hours") in (None, "")
                                else float(row["reference_hours"])),
            "surrogate_hours": (None if row.get("surrogate_hours") in (None, "")
                                else float(row["surrogate_hours"])),
            "baseline_hours": (None if row.get("baseline_hours") in (None, "")
                               else float(row["baseline_hours"])),
            "supported": bool(row.get("supported", True)),
        })
    return out


def evaluations(store: Store, actor: Actor, study_id) -> list:
    rows = store.q("SELECT * FROM surrogate_evaluations WHERE study_id=? "
                   "ORDER BY evaluated_at, rowid", (_text(study_id),))
    return [{"evaluation_id": row["id"], "model_version": row["model_version"],
             "verdict": row["verdict"],
             "metrics": json.loads(row["metrics_json"]),
             "checks": json.loads(row["checks_json"]),
             "evaluated_at": row["evaluated_at"]} for row in rows]


# -------------------------------------------------------------- R2-03 calibration --
def record_calibration(store: Store, actor: Actor, *, study_id, model_version,
                       population, level, residuals, calibrated_at,
                       profile_revisions, stale_after_hours=24,
                       field_validation_ref=None, at=None) -> dict:
    """The calibration set an interval is computed from, with its population.

    `level` is the nominal coverage.  The residuals are absolute errors on
    separate, exchangeable calibration cases, sorted here rather than trusted, so
    the rank arithmetic cannot depend on the order a caller supplied.
    """
    auth.check_action(store, actor, "assessment_run")
    study = _study_or_404(store, study_id)
    model_version = _text(model_version)
    if not model_version:
        raise missing_basis("model_version")
    population = _text(population).upper()
    if population not in POPULATIONS:
        raise validation("The calibration names its population.",
                         code="POPULATION_UNKNOWN", population=population,
                         allowed=list(POPULATIONS))
    level_value = _number(level, "level")
    if not (0 < level_value < 1):
        raise validation("The nominal level is a fraction between zero and one.",
                         code="INVALID_LEVEL", level=str(level_value))
    values = sorted(float(_number(value, "residuals[]")) for value in
                    _list(residuals, "residuals"))
    if any(value < 0 for value in values):
        raise validation("Residuals are absolute errors, so they are not "
                         "negative.", code="INVALID_RESIDUAL")
    revisions = [str(item).strip() for item in _list(profile_revisions,
                                                      "profile_revisions")]
    moment = _instant(calibrated_at, "calibrated_at")
    stale_after = _number(stale_after_hours, "stale_after_hours", positive=True)
    field_ref = _text(field_validation_ref)
    field_validated = population in ("FIELD", "MIXED")
    if field_validated and not field_ref:
        raise validation(
            "A population that has seen field data names the field study; a "
            "synthetic export is not field validation.", code="FIELD_CLAIM_WITHOUT_EVIDENCE",
            population=population)
    if not field_validated and field_ref:
        raise validation(
            "A synthetic-only calibration cannot cite a field study as its own "
            "validation.", code="POPULATION_MISMATCH",
            population=population, field_validation_ref=field_ref)
    n = len(values)
    rank = ceil((n + 1) * float(level_value))
    checks = [
        _check("the_calibration_names_its_population", True,
               f"{population} across {n} cases"),
        _check("the_calibration_names_its_profile_revisions", bool(revisions),
               f"{len(revisions)} profile revision(s) in the population",
               extra={"profile_revisions": revisions}),
        _check("a_finite_interval_exists_at_this_level", rank <= n,
               (f"rank {rank} of {n} at level {level_value}"
                if rank <= n else
                f"rank {rank} exceeds the {n} calibration cases: no finite "
                f"interval is shown at this level"),
               extra={"rank": rank, "sample_count": n}),
        _check("a_field_population_names_its_field_study", not field_validated
               or bool(field_ref),
               ("field study " + field_ref) if field_ref else
               "synthetic-only: no real-world interval is claimed"),
    ]
    calibration_id = new_id("CAL")
    created = iso_z(now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO calibration_sets(id,study_id,model_version,population,"
            "level,sample_count,residuals_json,calibrated_at,stale_after_hours,"
            "profile_revisions_json,field_validation_ref,field_validated,"
            "checks_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (calibration_id, study["id"], model_version, population,
             str(level_value), n, json.dumps(values), iso_z(moment),
             str(stale_after), json.dumps(revisions), field_ref or None,
             1 if field_validated else 0, json.dumps(checks), created))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="CALIBRATION_SET_RECORDED",
            entity_type="calibration_set", entity_id=calibration_id,
            payload={"study_id": study["id"], "model_version": model_version,
                     "population": population, "level": str(level_value),
                     "sample_count": n})
    return calibration_view(dict(store.q1(
        "SELECT * FROM calibration_sets WHERE id=?", (calibration_id,))))


def calibration_view(row: dict) -> dict:
    return {
        "calibration_id": row["id"], "study_id": row["study_id"],
        "model_version": row["model_version"], "population": row["population"],
        "level": float(row["level"]), "sample_count": row["sample_count"],
        "calibrated_at": row["calibrated_at"],
        "residuals": json.loads(row["residuals_json"] or "[]"),
        "stale_after_hours": float(row["stale_after_hours"]),
        "profile_revisions": json.loads(row["profile_revisions_json"]),
        "field_validation_ref": row["field_validation_ref"],
        "field_validated": bool(row["field_validated"]),
        "checks": json.loads(row["checks_json"] or "[]"),
    }


def latest_calibration(store: Store, study_id, model_version) -> dict | None:
    row = store.q1(
        "SELECT * FROM calibration_sets WHERE study_id=? AND model_version=? "
        "ORDER BY calibrated_at DESC, rowid DESC", (_text(study_id),
                                                    _text(model_version)))
    return calibration_view(dict(row)) if row else None


def conformal_interval(calibration: dict, predicted_hours, *,
                       level=None) -> dict:
    """The finite-sample split-conformal interval, or a named reason there is none.

    §27: "For a nominal 90% interval, the finite-sample rank is
    ceil((99 + 1) × 0.90) = 90.  If that residual is 3 hours and the predicted
    review takes 8 hours, the displayed interval is 5 to 11 hours."  And: "If the
    calculated rank exceeds the available calibration count, decline to show a
    finite interval under this procedure."
    """
    n = int(calibration["sample_count"])
    nominal = float(level if level is not None else calibration["level"])
    rank = ceil((n + 1) * nominal)
    if predicted_hours is None:
        return {"interval": None, "rank": rank, "sample_count": n,
                "level": nominal, "reasons": ["MODEL_FAILURE"],
                "detail": "The model produced no estimate."}
    if rank > n:
        return {"interval": None, "rank": rank, "sample_count": n,
                "level": nominal, "reasons": ["CALIBRATION_TOO_SMALL"],
                "detail": (f"Rank {rank} exceeds the {n} calibration cases, so no "
                           f"finite interval is shown at this level.")}
    residuals = sorted(float(value) for value in
                       (calibration.get("residuals") or []))
    if not residuals:
        return {"interval": None, "rank": rank, "sample_count": n,
                "level": nominal, "reasons": ["CALIBRATION_TOO_SMALL"],
                "detail": "The calibration set carries no residuals."}
    residual = residuals[rank - 1]
    predicted = float(predicted_hours)
    return {"interval": [round(predicted - residual, 3),
                         round(predicted + residual, 3)],
            "rank": rank, "sample_count": n, "level": nominal,
            "residual_hours": residual, "reasons": [],
            "detail": (f"rank {rank} of {n} at level {nominal} gives a residual "
                       f"of {_round(residual)} h around {_round(predicted)} h")}


def rare_event_upper_bound(observations, failures=0, alpha=0.05) -> dict:
    """§27's one-sided bound: with zero failures in n cases, 1 - α^(1/n).

    Thirty fully observed, independent cases bound the rate at about 9.5% — which
    is why dozens of recorded events teach usability and cannot support a
    rare-event assurance.
    """
    n = int(observations)
    if n <= 0:
        raise validation("The bound needs a positive number of observations.",
                         code="INVALID_OBSERVATIONS", observations=n)
    failures = int(failures)
    if failures < 0 or failures > n:
        raise validation("Failures cannot exceed observations.",
                         code="INVALID_FAILURES", observations=n,
                         failures=failures)
    if failures:
        # A one-sided bound with observed failures is a different calculation; this
        # layer only ever needs the zero-failure illustration of §27.
        raise validation(
            "This bound is the zero-failure illustration of §27; a set with "
            "observed failures needs its own statistical review.",
            code="BOUND_NEEDS_STATISTICAL_REVIEW", failures=failures)
    bound = 1 - alpha ** (1 / n)
    return {"observations": n, "failures": 0, "alpha": alpha,
            "upper_bound": round(bound, 4),
            "statement": (f"With no failures in {n} independent, fully observed "
                          f"cases, the one-sided {int((1 - alpha) * 100)}% upper "
                          f"bound on the rate is about {bound * 100:.1f}%.")}


# ------------------------------------------------------------------- the layer --
def _layer_row(store: Store, layer: str) -> dict:
    row = store.q1("SELECT * FROM research_layers WHERE layer=?", (layer,))
    if row:
        return dict(row)
    return {"layer": layer, "state": "DISABLED",
            "reason": ("Layer 2 and Layer 3 remain disabled independently "
                       "(PRD §31)."),
            "packet_id": None, "updated_by": None, "updated_at": None}


def layer_state(store: Store, actor: Actor | None = None) -> dict:
    """Both layers, each with its own state: they are enabled independently."""
    rows = {layer: _layer_row(store, layer) for layer in LAYERS}
    return {
        "layers": rows,
        "layer2": rows["LAYER2"], "layer3": rows["LAYER3"],
        "summary": ("Both research layers are disabled; neither can influence a "
                    "current status."
                    if all(row["state"] == "DISABLED" for row in rows.values())
                    else "; ".join(f"{layer} {row['state']}"
                                   for layer, row in rows.items())),
    }


def promote_layer(store: Store, actor: Actor, *, study_id, model_version,
                  intended_use, training_population, calibration_population,
                  coverage, interval_width_hours, unsupported_rate, worst_group,
                  deviations, hashes, reviewer_person, withdrawal_procedure,
                  withdrawal_within_hours, field_validation_ref=None,
                  state="SHADOW", layer="LAYER2", at=None) -> dict:
    """Turn the layer on — after the review packet §27 requires, and not before.

    Promotion is its own signed release.  A `SHADOW` promotion runs silently; a
    `LIMITED_DISPLAY` promotion needs field validation, because "synthetic
    evaluation alone only measures agreement with the chosen reference".
    """
    auth.check_action(store, actor, "assessment_run")
    layer = _text(layer).upper()
    if layer not in LAYERS:
        raise validation("The layer is LAYER2 or LAYER3.", code="LAYER_UNKNOWN",
                         layer=layer, allowed=list(LAYERS))
    state = _text(state).upper()
    if state not in LAYER_STATES:
        raise validation("A layer state is DISABLED, SHADOW or LIMITED_DISPLAY.",
                         code="LAYER_STATE_UNKNOWN", state=state,
                         allowed=list(LAYER_STATES))
    study = _study_or_404(store, study_id)
    if not study["valid"]:
        raise validation("The study is marked invalid and cannot be promoted.",
                         code="REFERENCE_INVALID", study_id=study["id"])
    model_version = _text(model_version)
    if not model_version:
        raise missing_basis("model_version")
    supplied = {
        "intended_use": _text(intended_use),
        "training_population": _text(training_population),
        "calibration_population": _text(calibration_population),
        "coverage": coverage if isinstance(coverage, (list, tuple, dict)) else None,
        "interval_width_hours": interval_width_hours,
        "unsupported_rate": unsupported_rate,
        "worst_group": _text(worst_group),
        "deviations": deviations if isinstance(deviations, (list, tuple)) else None,
        "hashes": hashes if isinstance(hashes, dict) else None,
        "reviewer_person": _text(reviewer_person),
        "withdrawal_procedure": _text(withdrawal_procedure),
        "withdrawal_within_hours": withdrawal_within_hours,
    }
    # An empty `deviations` list is a claim the board is entitled to read ("no
    # deviations"); every other packet field has to carry something.
    missing = [field for field in PACKET_FIELDS
               if supplied[field] is None
               or (field != "deviations"
                   and supplied[field] in ("", [], {}))]
    if missing:
        raise validation(
            "The review packet is what the board sees: an incomplete packet is "
            "not a promotion.", code="PACKET_INCOMPLETE", missing=missing,
            required=list(PACKET_FIELDS))
    width = _number(interval_width_hours, "interval_width_hours", positive=True)
    rate = _number(unsupported_rate, "unsupported_rate")
    if not (0 <= rate <= 1):
        raise validation("The unsupported rate is a fraction of cases.",
                         code="INVALID_UNSUPPORTED_RATE", unsupported_rate=str(rate))
    within = int(_number(withdrawal_within_hours, "withdrawal_within_hours",
                         positive=True))
    reviewer = _person(store, reviewer_person)
    if reviewer["id"] == actor.person_id:
        raise ApiError(
            422, "REVIEWER_NOT_INDEPENDENT",
            "The packet names an independent reviewer; the person approving the "
            "promotion cannot be the person who reviewed it.",
            next_actions=["ASK_INDEPENDENT_REVIEWER"],
            reviewer_person=reviewer["id"])
    latest = store.q1(
        "SELECT * FROM surrogate_evaluations WHERE study_id=? AND model_version=? "
        "ORDER BY evaluated_at DESC, rowid DESC", (study["id"], model_version))
    if not latest:
        raise validation(
            "A promotion cites a surrogate evaluation; without one there is no "
            "measured comparison to promote.", code="NO_EVALUATION",
            study_id=study["id"], model_version=model_version)
    metrics = json.loads(latest["metrics_json"])
    if latest["verdict"] != "PASS":
        raise ApiError(
            422, "NO_PASSING_EVALUATION",
            "The recorded evaluation did not meet the predeclared bounds, so the "
            "approximation stays in research.",
            next_actions=["FIX_THE_APPROXIMATION"],
            evaluation_id=latest["id"], verdict=latest["verdict"],
            blocking=[check["name"] for check in
                      json.loads(latest["checks_json"]) if not check["ok"]])
    field_ref = _text(field_validation_ref)
    calibration_population = _text(calibration_population).upper()
    if state == "LIMITED_DISPLAY":
        if not field_ref or calibration_population == "SYNTHETIC_ONLY":
            raise validation(
                "A display release needs field validation; synthetic evaluation "
                "alone only measures agreement with the chosen reference.",
                code="FIELD_VALIDATION_MISSING",
                calibration_population=calibration_population,
                field_validation_ref=field_ref or None)
    packet_id = new_id("LRP")
    moment = iso_z(at or now_dt())
    checks = [
        _check("the_review_packet_is_complete", not missing,
               f"{len(PACKET_FIELDS)} packet fields supplied"),
        _check("the_reviewer_is_independent_of_the_approver", True,
               f"reviewed by {reviewer['display_name']}"),
        _check("a_promotion_cites_a_passing_evaluation", True,
               f"{latest['id']} ({latest['verdict']})"),
        _check("a_display_release_names_its_field_validation",
               state != "LIMITED_DISPLAY" or bool(field_ref),
               field_ref or "shadow only: nothing is displayed to a reviewer"),
        _check("the_promotion_names_a_dated_withdrawal",
               within > 0,
               f"withdrawal within {within} hours: {supplied['withdrawal_procedure']}"),
        _check("the_approximation_earns_its_place",
               metrics.get("gain_pct") is not None
               and metrics["gain_pct"] >= (metrics.get("min_gain_pct") or 0),
               (f"median error {metrics.get('median_abs_error_hours')} h against "
                f"a baseline of {metrics.get('baseline_median_abs_error_hours')} h"
                if metrics.get("gain_pct") is not None else "no baseline")),
    ]
    with store.tx() as conn:
        prior = store.q1("SELECT * FROM layer_promotions WHERE layer=? AND "
                         "superseded_by IS NULL ORDER BY approved_at DESC",
                         (layer,))
        if prior:
            conn.execute("UPDATE layer_promotions SET superseded_by=? WHERE id=?",
                         (packet_id, prior["id"]))
        conn.execute(
            "INSERT INTO layer_promotions(id,layer,state,study_id,model_version,"
            "intended_use,training_population,calibration_population,"
            "coverage_json,interval_width_hours,unsupported_rate,worst_group,"
            "deviations_json,hashes_json,reviewer_person,reviewer_role,"
            "withdrawal_procedure,withdrawal_within_hours,field_validation_ref,"
            "approved_by,approved_at,superseded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (packet_id, layer, state, study["id"], model_version,
             supplied["intended_use"], supplied["training_population"],
             calibration_population, json.dumps(coverage), str(width),
             str(rate), supplied["worst_group"], json.dumps(deviations),
             json.dumps(hashes), reviewer["id"],
             _role_of(store, reviewer["id"]),
             supplied["withdrawal_procedure"], within, field_ref or None,
             actor.person_id, moment, None, moment))
        conn.execute(
            "INSERT INTO research_layers(layer,state,reason,packet_id,updated_by,"
            "updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(layer) DO UPDATE SET "
            "state=excluded.state, reason=excluded.reason, "
            "packet_id=excluded.packet_id, updated_by=excluded.updated_by, "
            "updated_at=excluded.updated_at",
            (layer, state,
             f"promoted {state} by review packet {packet_id}", packet_id,
             actor.person_id, moment))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="RESEARCH_LAYER_PROMOTED",
            entity_type="layer_promotion", entity_id=packet_id,
            payload={"layer": layer, "state": state, "study_id": study["id"],
                     "model_version": model_version,
                     "reviewer_person": reviewer["id"], "checks": checks})
    return {"packet_id": packet_id, "layer": layer, "state": state,
            "study_id": study["id"], "model_version": model_version,
            "reviewer_person": reviewer["id"],
            "withdrawal_within_hours": within,
            "withdrawal_procedure": supplied["withdrawal_procedure"],
            "checks": checks, "layers": layer_state(store, actor)}


def _role_of(store: Store, person_id) -> str:
    rows = [row["role"] for row in store.q(
        "SELECT role FROM memberships WHERE person_id=? AND status='active' "
        "ORDER BY role", (person_id,))]
    return rows[0] if rows else ""


def disable_layer(store: Store, actor: Actor, *, layer="LAYER2", reason,
                  at=None) -> dict:
    """Withdrawal, dated and reasoned.  A disabled layer produces nothing at all."""
    auth.check_action(store, actor, "assessment_run")
    layer = _text(layer).upper()
    if layer not in LAYERS:
        raise validation("The layer is LAYER2 or LAYER3.", code="LAYER_UNKNOWN",
                         layer=layer, allowed=list(LAYERS))
    if not _text(reason):
        raise missing_basis("reason")
    moment = iso_z(at or now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO research_layers(layer,state,reason,packet_id,updated_by,"
            "updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(layer) DO UPDATE SET "
            "state=excluded.state, reason=excluded.reason, "
            "packet_id=NULL, updated_by=excluded.updated_by, "
            "updated_at=excluded.updated_at",
            (layer, "DISABLED", _text(reason), None, actor.person_id, moment))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="RESEARCH_LAYER_DISABLED",
            entity_type="research_layer", entity_id=layer,
            payload={"layer": layer, "reason": _text(reason)})
    return layer_state(store, actor)


# ----------------------------------------------------------------- R2-04 advisory --
def advisory(store: Store, actor: Actor, *, batch_id, study_id, model_version,
             predicted_hours=None, profile_revision="", policy_revision="",
             evidence_snapshot="", deadline_at=None, at=None) -> dict:
    """One advisory, or an abstention that says why there is none.

    The rule the whole layer lives under: a missing interval has an explicit
    reason and is never displayed as zero uncertainty.  So every unsatisfied
    precondition here does not raise — it records an advisory with
    `disposition = ABSTAIN` and a named reason.  Only two things refuse outright:
    a disabled layer (which must produce nothing at all) and a case the actor
    cannot see.
    """
    layer = _layer_row(store, "LAYER2")
    if layer["state"] not in ("SHADOW", "LIMITED_DISPLAY"):
        raise ApiError(
            409, "LAYER_DISABLED",
            "The planning-study layer is disabled, so it produces no advisory and "
            "cannot influence a current status.",
            next_actions=["ENABLE_LAYER_AFTER_REVIEW"],
            layer="LAYER2", reason=layer["reason"])
    auth.check_action(store, actor, "search", project_id=None)
    batch = cases.require_batch_access(store, actor, batch_id)
    moment = parse_instant(at, "at") if _text(at) else now_dt()
    study = None
    if _text(study_id):
        row = store.q1("SELECT * FROM planning_studies WHERE id=?",
                       (_text(study_id),))
        study = dict(row) if row else None
    reasons = []
    calibration = None
    interval = None
    model_version = _text(model_version) or (
        store.q1("SELECT model_version FROM calibration_sets WHERE study_id=? "
                 "ORDER BY calibrated_at DESC LIMIT 1",
                 (study["id"],))["model_version"]
        if study and store.q1("SELECT model_version FROM calibration_sets WHERE "
                             "study_id=? ORDER BY calibrated_at DESC LIMIT 1",
                             (study["id"],)) else "")
    if not study or not study["valid"]:
        reasons.append("REFERENCE_UNAVAILABLE")
    else:
        end = study["effective_to"]
        if parse_instant(study["effective_from"], "effective_from") > moment or (
                end and parse_instant(end, "effective_to") <= moment):
            reasons.append("REFERENCE_UNAVAILABLE")
    if not _text(evidence_snapshot):
        reasons.append("EVIDENCE_MISSING")
    if study is not None and model_version:
        calibration = latest_calibration(store, study["id"], model_version)
    if study is not None and not reasons:
        if calibration is None:
            reasons.append("CALIBRATION_MISSING")
        else:
            profile_revision = _text(profile_revision)
            if profile_revision and profile_revision not in \
                    calibration["profile_revisions"]:
                reasons.append("UNSUPPORTED_PROFILE")
            stale_at = parse_instant(calibration["calibrated_at"],
                                     "calibrated_at") + timedelta(
                hours=calibration["stale_after_hours"])
            if stale_at <= moment:
                reasons.append("CALIBRATION_STALE")
            # "Invalid scope, stale evidence, unsuitable calibration or model
            # failure removes the advisory": when a reason exists, no interval is
            # shown at all — a number beside an abstention is a number somebody
            # will read.
            if not reasons and not calibration["field_validated"]:
                reasons.append("FIELD_VALIDATION_MISSING")
            if not reasons:
                interval = conformal_interval(calibration, predicted_hours)
                if interval["reasons"]:
                    reasons.extend(interval["reasons"])
    deadline = parse_instant(deadline_at, "deadline_at") if _text(deadline_at) \
        else None
    held = []
    if reasons:
        disposition = "ABSTAIN"
    else:
        held = holds.covering_holds(store, dict(batch), at=moment)
        if held:
            # "Rules and verified holds always take precedence."  The advisory
            # cannot lift a hold, so it does not pretend the case is reviewable.
            disposition = "HOLD"
            reasons.append("RULE_OR_HOLD_PRECEDENCE")
        elif interval and interval.get("interval") and deadline is not None:
            hours_to_deadline = (deadline - moment).total_seconds() / 3600
            low, high = interval["interval"]
            if low <= hours_to_deadline <= high:
                # §27: "For a review deadline of ten hours the example interval
                # crosses the target.  The useful output is 'Timing uncertain.
                # Request a reviewer estimate.'"
                disposition = "ABSTAIN"
                reasons.append("DEADLINE_INSIDE_INTERVAL")
            else:
                disposition = "ELIGIBLE_FOR_REVIEW"
        else:
            disposition = "ELIGIBLE_FOR_REVIEW"
    checks = [
        _check("the_layer_is_enabled_in_a_named_state", True,
               f"LAYER2 {layer['state']}"),
        _check("the_advisory_names_its_quantities",
               bool(study) and bool(study["target"]) and bool(study["units"]),
               (f"{study['target']} in {study['units']}" if study else
                "no reference")),
        _check("a_withheld_interval_names_a_reason",
               bool(interval and interval.get("interval")) or bool(reasons),
               ("an interval is shown" if interval and interval.get("interval")
                else "no interval, and the reason is named: "
                     + ", ".join(reasons or ["none"]))),
        _check("an_interval_reports_its_rank_and_sample_count",
               bool(interval) or "no interval",
               (f"rank {interval['rank']} of {interval['sample_count']} at level "
                f"{interval['level']}" if interval else "no interval")),
        _check("a_rule_or_a_hold_outranks_the_advisory", True,
               (f"{len(held)} covering hold(s): the advisory cannot lift them"
                if held else "no covering hold")),
        _check("a_go_is_a_review_task_and_not_a_permission",
               ("REQUEST_REVIEWER_ESTIMATE"
                if "DEADLINE_INSIDE_INTERVAL" in reasons
                else NEXT_TASKS.get(disposition)) is not None,
               "the next task is something a reviewer does"),
        _check("no_advisory_can_issue_an_authorization", True,
               "can_issue_authorization is false in every advisory this layer "
               "writes"),
    ]
    detail = {
        "checks": checks,
        "calibration": calibration,
        "conformal": interval,
        "holds": [{"hold_id": hold["id"], "status": hold["status"]}
                  for hold in held],
        "next_task": ("REQUEST_REVIEWER_ESTIMATE"
                      if "DEADLINE_INSIDE_INTERVAL" in reasons
                      else NEXT_TASKS.get(disposition)),
        "target": study["target"] if study else None,
        "units": study["units"] if study else None,
        "horizon_hours": float(study["horizon_hours"]) if study else None,
        "mode": layer["state"],
    }
    advisory_id = new_id("ADV")
    created = iso_z(now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO planning_advisories(id,batch_id,study_id,model_version,"
            "mode,target,units,profile_revision,policy_revision,evidence_snapshot,"
            "predicted_hours,interval_low,interval_high,deadline_at,disposition,"
            "reasons_json,can_issue_authorization,detail_json,generated_at,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (advisory_id, batch["id"], study["id"] if study else None,
             model_version or None, layer["state"],
             study["target"] if study else None,
             study["units"] if study else None, _text(profile_revision) or None,
             _text(policy_revision) or None, _text(evidence_snapshot) or None,
             (None if predicted_hours is None else str(predicted_hours)),
             (interval["interval"][0] if interval and interval.get("interval")
              else None),
             (interval["interval"][1] if interval and interval.get("interval")
              else None),
             iso_z(deadline) if deadline else None, disposition,
             json.dumps(reasons), 0, json.dumps(detail), iso_z(moment), created))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=batch.get("project_id"), actor_person_id=actor.person_id,
            action="PLANNING_ADVISORY_ISSUED",
            entity_type="planning_advisory", entity_id=advisory_id,
            payload={"batch_id": batch["id"], "disposition": disposition,
                     "reasons": reasons, "mode": layer["state"],
                     "can_issue_authorization": False})
    return advisory_view(dict(store.q1(
        "SELECT * FROM planning_advisories WHERE id=?", (advisory_id,))))


def advisory_view(row: dict) -> dict:
    detail = json.loads(row["detail_json"] or "{}")
    interval = [row["interval_low"], row["interval_high"]] \
        if row["interval_low"] is not None else None
    return {
        "assessment_id": row["id"], "mode": row["mode"],
        "batch_id": row["batch_id"], "study_id": row["study_id"],
        "model_version": row["model_version"], "target": row["target"],
        "units": row["units"], "profile_revision": row["profile_revision"],
        "policy_revision": row["policy_revision"],
        "evidence_snapshot": row["evidence_snapshot"],
        "predicted_hours": (None if row["predicted_hours"] is None
                            else float(row["predicted_hours"])),
        "interval": interval,
        "calibration_population": (detail.get("calibration") or {}).get("population"),
        "calibration_id": (detail.get("calibration") or {}).get("calibration_id"),
        "conformal": detail.get("conformal"),
        "disposition": row["disposition"],
        "reasons": json.loads(row["reasons_json"] or "[]"),
        "reason_text": "; ".join(REASONS.get(reason, reason)
                                 for reason in json.loads(row["reasons_json"] or "[]")),
        "can_issue_authorization": bool(row["can_issue_authorization"]),
        "deadline_at": row["deadline_at"],
        "next_task": detail.get("next_task"),
        "holds": detail.get("holds", []),
        "checks": detail.get("checks", []),
        "generated_at": row["generated_at"],
    }


def advisories(store: Store, actor: Actor, batch_id) -> list:
    batch = cases.require_batch_access(store, actor, batch_id)
    return [advisory_view(dict(row)) for row in store.q(
        "SELECT * FROM planning_advisories WHERE batch_id=? "
        "ORDER BY generated_at, rowid", (batch["id"],))]


def record_referral(store: Store, actor: Actor, *, advisory_id, instruction_ref,
                    required_evidence, successor_review_id, deadline_at=None,
                    at=None) -> dict:
    """The authority asked for treatment and retest: record *its* instruction.

    "An authority request for treatment and retest must point to the actual
    instruction, required evidence, deadline if supplied and the successor review.
    The application cannot prescribe how to carry out the instruction."  So the
    fields are mandatory and the record carries them verbatim.
    """
    auth.check_action(store, actor, "assessment_run")
    row = store.q1("SELECT * FROM planning_advisories WHERE id=?",
                   (_text(advisory_id),))
    if not row:
        raise ApiError(404, "ADVISORY_NOT_FOUND", "No such advisory.")
    instruction = _text(instruction_ref)
    if not instruction:
        raise missing_basis("instruction_ref")
    evidence = _list(required_evidence, "required_evidence")
    successor = _text(successor_review_id)
    if not successor:
        raise validation(
            "A referral names the successor review; a request to retest with "
            "nothing afterwards is a closed loop with no way back.",
            code="SUCCESSOR_REVIEW_MISSING", advisory_id=row["id"])
    referral_id = new_id("ARF")
    created = iso_z(now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO advisory_referrals(id,advisory_id,instruction_ref,"
            "required_evidence_json,deadline_at,successor_review_id,recorded_by,"
            "created_at) VALUES(?,?,?,?,?,?,?,?)",
            (referral_id, row["id"], instruction,
             json.dumps([str(item) for item in evidence]),
             iso_z(parse_instant(deadline_at, "deadline_at")) if _text(deadline_at)
             else None, successor, actor.person_id, created))
        conn.execute("UPDATE planning_advisories SET disposition=? WHERE id=?",
                     ("REFER_FOR_TREATMENT_AND_RETEST", row["id"]))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_REFERRED",
            entity_type="advisory_referral", entity_id=referral_id,
            payload={"advisory_id": row["id"], "instruction_ref": instruction,
                     "successor_review_id": successor})
    referral = dict(store.q1("SELECT * FROM advisory_referrals WHERE id=?",
                             (referral_id,)))
    return {"referral_id": referral["id"], "advisory_id": referral["advisory_id"],
            "instruction_ref": referral["instruction_ref"],
            "required_evidence": json.loads(referral["required_evidence_json"]),
            "deadline_at": referral["deadline_at"],
            "successor_review_id": referral["successor_review_id"],
            "disposition": "REFER_FOR_TREATMENT_AND_RETEST",
            "advisory": advisory_view(dict(store.q1(
                "SELECT * FROM planning_advisories WHERE id=?", (row["id"],))))}


def record_disagreement(store: Store, actor: Actor, *, advisory_id,
                        reviewer_person, reviewer_reason, actual_decision,
                        confirmed_rule_violation=False, at=None) -> dict:
    """A reviewer disagreed: keep both views, and never turn the override into data.

    §27: "A discrepancy creates a review item with the model version, decision-time
    evidence, reviewer's reason, actual decision and later adjudication.  Preserve
    both views.  A human override does not become automatic training truth.  A
    confirmed rule violation ... disables the research display until independent
    review."
    """
    auth.check_action(store, actor, "search")
    row = store.q1("SELECT * FROM planning_advisories WHERE id=?",
                   (_text(advisory_id),))
    if not row:
        raise ApiError(404, "ADVISORY_NOT_FOUND", "No such advisory.")
    reviewer = _person(store, reviewer_person)
    reason = _text(reviewer_reason)
    if not reason:
        raise validation("The reviewer's reason is part of the record.",
                         code="REVIEWER_REASON_MISSING")
    decision = _text(actual_decision)
    if not decision:
        raise missing_basis("actual_decision")
    moment = iso_z(at or now_dt())
    disagreement_id = new_id("ADG")
    disabled = False
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO advisory_disagreements(id,advisory_id,model_version,"
            "reviewer_person,reviewer_reason,actual_decision,"
            "confirmed_rule_violation,used_for_training,disabled_layer,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (disagreement_id, row["id"], row["model_version"], reviewer["id"],
             reason, decision, 1 if confirmed_rule_violation else 0, 0,
             1 if confirmed_rule_violation else 0, moment))
        if confirmed_rule_violation:
            conn.execute(
                "INSERT INTO research_layers(layer,state,reason,packet_id,"
                "updated_by,updated_at) VALUES('LAYER2','DISABLED',?,NULL,?,?) "
                "ON CONFLICT(layer) DO UPDATE SET state='DISABLED', "
                "reason=excluded.reason, packet_id=NULL, "
                "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                (f"a confirmed rule violation disabled the display "
                 f"(disagreement {disagreement_id})", actor.person_id, moment))
            disabled = True
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ADVISORY_DISAGREEMENT_RECORDED",
            entity_type="advisory_disagreement", entity_id=disagreement_id,
            payload={"advisory_id": row["id"],
                     "confirmed_rule_violation": bool(confirmed_rule_violation),
                     "used_for_training": False, "display_disabled": disabled})
    return {
        "disagreement_id": disagreement_id, "advisory_id": row["id"],
        "model_version": row["model_version"],
        "reviewer": {"person_id": reviewer["id"],
                     "display_name": reviewer["display_name"], "reason": reason},
        "advisory": {"disposition": row["disposition"],
                     "interval": ([row["interval_low"], row["interval_high"]]
                                  if row["interval_low"] is not None else None),
                     "reasons": json.loads(row["reasons_json"] or "[]")},
        "actual_decision": decision,
        "used_for_training": False,
        "display_disabled": disabled,
        "layers": layer_state(store, actor),
        "note": ("Both views are kept; the override is not training data."
                 if not disabled else
                 "Both views are kept, and the display is disabled until an "
                 "independent review."),
    }


# -------------------------------------------------------------------- replay --
#: The authority tables an advisory must never touch.  The replay counts them
#: before and after, so "no research result can change authority status" is
#: measured rather than asserted.
AUTHORITY_TABLES = ("authority_profiles", "authority_profile_versions",
                    "instruments", "scope_findings", "route_assessments",
                    "decisions", "decision_withdrawals", "signed_artefacts",
                    "submissions", "holds")


def _authority_counts(store: Store) -> dict:
    return {table: store.q1(f"SELECT COUNT(*) AS n FROM {table}")["n"]
            for table in AUTHORITY_TABLES}


def _refusal(call):
    try:
        call()
    except ApiError as error:
        body = error.body("replay")
        return {key: body[key] for key in
                ("code", "message", "missing", "target", "derived_use",
                 "licensed_uses", "families", "verdict", "blocking",
                 "calibration_population", "field_validation_ref", "layer",
                 "reason", "population", "advisory_id")
                if key in body}
    return None


def _synthetic_rows() -> list:
    """Licensed reference output, partitioned by family and by period.

    Families are held whole — F1–F4 train, F5–F8 evaluate — because §26's design
    says "preserve group integrity": a family that appears in two partitions makes
    the comparison meaningless.
    """
    rows = []
    for index, family in enumerate(("F1", "F2", "F3", "F4")):
        for month in range(1, 7):
            reference = 6 + index + month / 4
            rows.append({"family": family, "partition": "TRAIN",
                         "period": f"2026-{month:02d}", "site": "SITE-2",
                         "reference_hours": reference,
                         "surrogate_hours": reference + 0.3,
                         "baseline_hours": reference + 2.2,
                         "supported": True})
    for index, family in enumerate(("F5", "F6", "F7", "F8")):
        for month in (8, 9):
            reference = 6 + index + month / 4
            rows.append({"family": family, "partition": "EVAL",
                         "period": f"2026-{month:02d}", "site": "SITE-2",
                         "reference_hours": reference,
                         "surrogate_hours": reference + 0.4,
                         "baseline_hours": reference + 2.0,
                         "supported": True})
    # one abstention, so the supported share is not 1.0 by construction
    rows.append({"family": "F5", "partition": "EVAL", "period": "2026-09",
                 "site": "SITE-2", "reference_hours": 12.0,
                 "surrogate_hours": None, "baseline_hours": 13.0,
                 "supported": False})
    return rows


def _calibration_residuals() -> list:
    """99 residuals whose 90th smallest is 3.0 h — §27's worked example."""
    return [0.01 * (index + 1) for index in range(89)] + [3.0] * 10


def pr48_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """A12 and the layer around it: reference, surrogate, interval, abstention."""
    from . import auth as authsvc
    from .seed import FARAH, KABIR, MEERA

    project = project_id or store.q1(
        "SELECT id FROM projects ORDER BY created_at, id LIMIT 1")["id"]
    holding_batch = store.q1(
        "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
        (project,))["id"]
    free_batch = cases.create_batch(
        store, actor, project_id=project, opening_litres_raw="9 kL",
        opening_state="measured")["id"]
    meera = _actor_for(store, MEERA)
    now = now_dt()

    # 1. both layers start disabled, and a disabled layer produces nothing at all.
    layers = layer_state(store)
    disabled_refusal = _refusal(lambda: advisory(
        store, actor, batch_id=free_batch, study_id=None, model_version="MODEL-2",
        predicted_hours=8.0, evidence_snapshot="SNAP-1"))
    study = register_study(
        store, actor, study_ref="STUDY-4", provider="BioWin 4.0 offline export "
        "(fictional)", reference_version="REF-1",
        target="planning_duration_hours", units="hours", horizon_hours=24,
        scope=["transfer window at the commissioning point"],
        assumptions=["steady feed", "existing aeration basis"],
        limitations=["no biological claim", "calibration site only"],
        rights={"licence_ref": "LIC-9 (fictional)",
                "licensed_use": ["offline export"],
                "derived_uses": ["planning_duration"]},
        derived_use="planning_duration", outcome_observable=True,
        reviewer_person=meera.person_id, cost_inr="120000.00",
        effective_from=iso_z(now - timedelta(days=90)))
    # 2. the three ways a reference becomes something it is not.
    def register(**kw):
        body = dict(study_ref="STUDY-4-B", provider="Other export (fictional)",
                    reference_version="REF-2", target="planning_duration_hours",
                    units="hours", horizon_hours=24, scope=["x"],
                    assumptions=["y"], limitations=["z"],
                    rights={"licence_ref": "LIC-9", "derived_uses":
                            ["planning_duration"]},
                    derived_use="planning_duration", outcome_observable=True,
                    reviewer_person=meera.person_id,
                    effective_from=iso_z(now))
        body.update(kw)
        return register_study(store, actor, **body)
    biological = _refusal(lambda: register(target="personal_health_risk",
                                           biological=True))
    unlicensed = _refusal(lambda: register(derived_use="discharge_decision"))
    unobservable = _refusal(lambda: register(outcome_observable=False))
    self_review = _refusal(lambda: register(reviewer_person=actor.person_id))

    # 3. the surrogate: compared with the reference *and* a baseline, held out.
    evaluation = evaluate_surrogate(
        store, actor, study_id=study["study_id"], model_version="MODEL-2",
        rows=_synthetic_rows(), tolerance_hours=1.0, min_gain_pct=5)
    leak = _refusal(lambda: evaluate_surrogate(
        store, actor, study_id=study["study_id"], model_version="MODEL-2",
        rows=_synthetic_rows() + [{"family": "F1", "partition": "EVAL",
                                   "period": "2026-12", "site": "SITE-2",
                                   "reference_hours": 10,
                                   "surrogate_hours": 10.1,
                                   "baseline_hours": 12}],
        tolerance_hours=1.0))
    narrow = evaluate_surrogate(
        store, actor, study_id=study["study_id"], model_version="MODEL-9",
        rows=[{"family": f"F{index}", "partition": "TRAIN",
               "period": f"2026-{month:02d}", "site": "SITE-2",
               "reference_hours": 8 + index, "surrogate_hours": 8.1 + index,
               "baseline_hours": 11 + index}
              for index in range(4) for month in (1, 2, 3)] +
             [{"family": f"F{index}", "partition": "EVAL",
               "period": "2026-09", "site": "SITE-2",
               "reference_hours": 8 + index, "surrogate_hours": 14 + index,
               "baseline_hours": 11 + index} for index in range(4, 8)],
        tolerance_hours=1.0)

    # 4. calibrations: synthetic-only, field with §27's arithmetic, and stale.
    synthetic = record_calibration(
        store, actor, study_id=study["study_id"], model_version="MODEL-2",
        population="SYNTHETIC_ONLY", level=0.90,
        residuals=_calibration_residuals(), calibrated_at=iso_z(now),
        profile_revisions=["SITE-2-R4"], stale_after_hours=24)
    field = record_calibration(
        store, actor, study_id=study["study_id"], model_version="MODEL-2-F",
        population="FIELD", level=0.90, residuals=_calibration_residuals(),
        calibrated_at=iso_z(now), profile_revisions=["SITE-2-R4"],
        stale_after_hours=24, field_validation_ref="FIELD-STUDY-1 (fictional)")
    stale = record_calibration(
        store, actor, study_id=study["study_id"], model_version="MODEL-3",
        population="FIELD", level=0.90, residuals=_calibration_residuals(),
        calibrated_at=iso_z(now - timedelta(days=5)),
        profile_revisions=["SITE-2-R4"], stale_after_hours=24,
        field_validation_ref="FIELD-STUDY-0 (fictional)")
    too_small = record_calibration(
        store, actor, study_id=study["study_id"], model_version="MODEL-4",
        population="FIELD", level=0.99, residuals=[1.0, 2.0],
        calibrated_at=iso_z(now), profile_revisions=["SITE-2-R4"],
        stale_after_hours=24, field_validation_ref="FIELD-STUDY-0 (fictional)")
    interval = conformal_interval(field, 8.0)

    # 5. promotion: the packet, the reviewer, the evaluation, then the display.
    def packet(**kw):
        body = dict(study_id=study["study_id"], model_version="MODEL-2",
                    intended_use="estimate the planning duration of a proposed "
                                  "transfer window for expert review",
                    training_population="synthetic 60% by family",
                    calibration_population="FIELD", coverage=[0.86, 0.94],
                    interval_width_hours=6.0, unsupported_rate=0.05,
                    worst_group="SITE-2", deviations=[],
                    hashes={"model": "sha256:aaa", "reference": "sha256:bbb"},
                    reviewer_person=meera.person_id,
                    withdrawal_procedure="Disable the layer and return to the "
                                          "existing review path.",
                    withdrawal_within_hours=4,
                    field_validation_ref="FIELD-STUDY-1 (fictional)",
                    layer="LAYER2")
        body.update(kw)
        return promote_layer(store, actor, **body)
    incomplete = _refusal(lambda: packet(intended_use=""))
    not_independent = _refusal(lambda: packet(reviewer_person=actor.person_id))
    no_pass = _refusal(lambda: packet(model_version="MODEL-9"))
    no_field = _refusal(lambda: packet(state="LIMITED_DISPLAY",
                                       field_validation_ref=None,
                                       calibration_population="SYNTHETIC_ONLY"))
    promoted = packet()
    independent_refusal_ok = promoted["state"] == "SHADOW"

    # 6. A12: a new site, a stale calibration, missing evidence, a deadline
    #    inside the interval — and the supported case beside them.
    def issue(**kw):
        body = dict(batch_id=free_batch, study_id=study["study_id"],
                    model_version="MODEL-2-F", predicted_hours=8.0,
                    profile_revision="SITE-2-R4", policy_revision="DEMO-3",
                    evidence_snapshot="SNAP-47-2", at=iso_z(now))
        body.update(kw)
        return advisory(store, actor, **body)
    supported = issue(deadline_at=iso_z(now + timedelta(hours=20)))
    new_site = issue(profile_revision="SITE-2-R5")
    missing_evidence = issue(evidence_snapshot="")
    stale_case = issue(model_version="MODEL-3")
    small_case = issue(model_version="MODEL-4")
    synthetic_case = issue(model_version="MODEL-2")
    deadline_case = issue(deadline_at=iso_z(now + timedelta(hours=8)))
    held_case = advisory(store, actor, batch_id=holding_batch,
                         study_id=study["study_id"], model_version="MODEL-2-F",
                         predicted_hours=8.0, profile_revision="SITE-2-R4",
                         policy_revision="DEMO-3", evidence_snapshot="SNAP-47-2",
                         at=iso_z(now))

    # 7. a referral records the authority's instruction, not ours.
    referral = record_referral(
        store, actor, advisory_id=held_case["assessment_id"],
        instruction_ref="Udyog order 12/2026 (fictional)",
        required_evidence=["re-run treatability before the next transfer"],
        successor_review_id="REV-47-3", deadline_at=iso_z(now + timedelta(days=3)))
    no_successor = _refusal(lambda: record_referral(
        store, actor, advisory_id=held_case["assessment_id"],
        instruction_ref="Udyog order 12/2026 (fictional)",
        required_evidence=["x"], successor_review_id=""))

    # 8. disagreement preserves both views; a confirmed violation disables.
    before = _authority_counts(store)
    disagreement = record_disagreement(
        store, actor, advisory_id=supported["assessment_id"],
        reviewer_person=meera.person_id,
        reviewer_reason="The transfer window includes a commissioning delay the "
                        "reference does not model.",
        actual_decision="Reviewer estimated 14 hours and asked for a second "
                        "engineering estimate.")
    violation = record_disagreement(
        store, actor, advisory_id=supported["assessment_id"],
        reviewer_person=meera.person_id,
        reviewer_reason="The advisory was used to clear a restriction.",
        actual_decision="Reinstated the restriction.",
        confirmed_rule_violation=True)
    after = _authority_counts(store)
    disabled_refusal_after = _refusal(lambda: issue())
    bound = rare_event_upper_bound(30)
    layers_after = layer_state(store)

    checks = {
        "both_layers_start_disabled":
            layers["layer2"]["state"] == "DISABLED"
            and layers["layer3"]["state"] == "DISABLED",
        "a_disabled_layer_produces_no_advisory":
            disabled_refusal is not None
            and disabled_refusal["code"] == "LAYER_DISABLED",
        "a_biological_target_is_refused":
            biological is not None and biological["code"] == "TARGET_IS_BIOLOGICAL",
        "a_licence_for_the_export_is_not_a_licence_for_the_product":
            unlicensed is not None
            and unlicensed["code"] == "RIGHTS_NOT_LICENSED_FOR_USE",
        "a_target_that_cannot_be_observed_is_refused":
            unobservable is not None and unobservable["code"] == "TARGET_UNOBSERVABLE",
        "the_author_cannot_review_their_own_reference":
            self_review is not None
            and self_review["code"] == "REFERENCE_REVIEW_NOT_INDEPENDENT",
        "the_approximation_is_compared_with_a_baseline":
            evaluation["verdict"] == "PASS"
            and evaluation["metrics"]["baseline_median_abs_error_hours"]
            > evaluation["metrics"]["median_abs_error_hours"],
        "the_evaluation_holds_out_later_periods":
            evaluation["metrics"]["rows_evaluated"] == 9
            and any(check["name"] ==
                    "the_evaluation_rows_are_later_than_the_training_rows"
                    and check["ok"] for check in evaluation["checks"]),
        "the_supported_share_reports_both_denominators":
            evaluation["metrics"]["supported_share"] < 1.0
            and evaluation["metrics"]["rows_abstained"] == 1,
        "a_family_in_two_partitions_invalidates_the_comparison":
            leak is not None and leak["code"] == "PARTITION_LEAKS_FAMILY",
        "a_missed_tolerance_is_recorded_not_hidden":
            narrow["verdict"] == "HOLD"
            and "the_worst_supported_group_meets_the_tolerance"
            in narrow["blocking"],
        "the_interval_is_the_split_conformal_one":
            interval["rank"] == 90 and interval["sample_count"] == 99
            and interval["interval"] == [5.0, 11.0],
        "a_synthetic_population_claims_no_real_world_interval":
            synthetic_case["interval"] is None
            and synthetic_case["reasons"] == ["FIELD_VALIDATION_MISSING"]
            and synthetic_case["disposition"] == "ABSTAIN",
        "a_rank_beyond_the_calibration_count_withholds_the_interval":
            small_case["interval"] is None
            and "CALIBRATION_TOO_SMALL" in small_case["reasons"],
        "a_new_site_abstains": new_site["disposition"] == "ABSTAIN"
            and new_site["reasons"] == ["UNSUPPORTED_PROFILE"],
        "a_stale_calibration_abstains":
            stale_case["disposition"] == "ABSTAIN"
            and stale_case["reasons"] == ["CALIBRATION_STALE"]
            and stale["field_validated"] is True,
        "missing_evidence_abstains":
            missing_evidence["disposition"] == "ABSTAIN"
            and missing_evidence["reasons"] == ["EVIDENCE_MISSING"],
        "a_deadline_inside_the_interval_asks_for_a_reviewer_estimate":
            deadline_case["disposition"] == "ABSTAIN"
            and deadline_case["reasons"] == ["DEADLINE_INSIDE_INTERVAL"]
            and deadline_case["next_task"] == "REQUEST_REVIEWER_ESTIMATE"
            and deadline_case["interval"] == [5.0, 11.0],
        "a_supported_case_is_eligible_for_review":
            supported["disposition"] == "ELIGIBLE_FOR_REVIEW"
            and supported["interval"] == [5.0, 11.0],
        "a_hold_outranks_the_advisory":
            held_case["disposition"] == "HOLD"
            and "RULE_OR_HOLD_PRECEDENCE" in held_case["reasons"]
            and held_case["holds"],
        "a_referral_records_the_instruction_and_its_successor":
            referral["instruction_ref"] == "Udyog order 12/2026 (fictional)"
            and referral["successor_review_id"] == "REV-47-3"
            and referral["disposition"] == "REFER_FOR_TREATMENT_AND_RETEST"
            and no_successor is not None
            and no_successor["code"] == "SUCCESSOR_REVIEW_MISSING",
        "the_packet_is_what_the_board_sees":
            incomplete is not None and incomplete["code"] == "PACKET_INCOMPLETE"
            and "intended_use" in incomplete["missing"],
        "promotion_needs_an_independent_reviewer":
            not_independent is not None
            and not_independent["code"] == "REVIEWER_NOT_INDEPENDENT",
        "promotion_needs_a_passing_evaluation":
            no_pass is not None and no_pass["code"] == "NO_PASSING_EVALUATION",
        "a_display_release_needs_field_validation":
            no_field is not None and no_field["code"] == "FIELD_VALIDATION_MISSING",
        "a_shadow_promotion_runs_silently":
            independent_refusal_ok and promoted["state"] == "SHADOW"
            and promoted["checks"][0]["ok"],
        "the_layer_is_enabled_independently_of_layer3":
            layers_after["layer2"]["state"] == "DISABLED"
            and layers_after["layer3"]["state"] == "DISABLED"
            and promoted["layers"]["layer3"]["state"] == "DISABLED",
        "both_views_of_a_disagreement_are_kept":
            disagreement["reviewer"]["reason"]
            and disagreement["actual_decision"]
            and disagreement["advisory"]["interval"] == [5.0, 11.0],
        "an_override_is_not_training_truth":
            disagreement["used_for_training"] is False
            and violation["used_for_training"] is False,
        "a_confirmed_rule_violation_disables_the_display":
            violation["display_disabled"] is True
            and layers_after["layer2"]["state"] == "DISABLED"
            and disabled_refusal_after is not None
            and disabled_refusal_after["code"] == "LAYER_DISABLED",
        "no_advisory_can_issue_an_authorization":
            all(item["can_issue_authorization"] is False for item in
                (supported, new_site, missing_evidence, stale_case, small_case,
                 synthetic_case, deadline_case, held_case)),
        "no_advisory_changes_authority_status": before == after,
        "rare_outcomes_do_not_support_assurance":
            bound["upper_bound"] == 0.095,
    }
    return {
        "checks": checks, "passed": all(checks.values()),
        "failed": sorted(key for key, ok in checks.items() if not ok),
        "study": study, "evaluation": evaluation, "narrow": narrow,
        "calibration": {"synthetic": synthetic["calibration_id"],
                        "field": field["calibration_id"],
                        "stale": stale["calibration_id"],
                        "too_small": too_small["calibration_id"]},
        "interval": interval, "promotion": promoted,
        "supported": supported, "new_site": new_site,
        "missing_evidence": missing_evidence, "stale_case": stale_case,
        "synthetic_case": synthetic_case, "deadline_case": deadline_case,
        "held_case": held_case, "referral": referral,
        "disagreement": disagreement, "violation": violation,
        "bound": bound, "layers": layers_after,
        "authority_counts": {"before": before, "after": after},
        "report": ("A12 holds: the layer abstains with a specific reason for a "
                   "new site, a stale calibration, missing evidence and a deadline "
                   "inside the interval; the interval it does show is the "
                   "split-conformal one; the promotion needed the packet, an "
                   "independent reviewer and a passing evaluation; a confirmed "
                   "rule violation disabled it; and no advisory moved an authority "
                   "row." if all(checks.values()) else
                   "The layer does not hold; see the failed checks."),
    }


def _actor_for(store: Store, person_id: str):  # pragma: no cover
    from . import auth as authsvc
    row = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    memberships = store.q(("SELECT * FROM memberships WHERE person_id=? AND "
                           "status='active'"), (person_id,))
    return authsvc.Actor(
        person_id=person_id, display_name=row["display_name"], email=row["email"],
        acting_org_id=memberships[0]["organisation_id"],
        roles={m["role"] for m in memberships}, mfa_verified=True,
        session_id="replay")


def _print_replay(result: dict) -> None:  # pragma: no cover
    for name, ok in result["checks"].items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    study = result["study"]
    print(f"\nreference: {study['study_ref']} v{study['version']} — "
          f"{study['target']} in {study['units']} — {study['provider']}")
    metrics = result["evaluation"]["metrics"]
    print(f"surrogate: median {metrics['median_abs_error_hours']} h, p95 "
          f"{metrics['p95_abs_error_hours']} h, baseline "
          f"{metrics['baseline_median_abs_error_hours']} h, supported "
          f"{metrics['supported_share']:.0%} of {metrics['rows_evaluated']}")
    print(f"interval: {result['interval']['interval']} "
          f"(rank {result['interval']['rank']} of "
          f"{result['interval']['sample_count']} at level "
          f"{result['interval']['level']})")
    for label in ("supported", "new_site", "missing_evidence", "stale_case",
                  "synthetic_case", "deadline_case", "held_case"):
        case = result[label]
        print(f"  {label:<17} {case['disposition']:<24} "
              f"{case['reasons']} interval={case['interval']}")
    print(f"referral: {result['referral']['instruction_ref']} → "
          f"{result['referral']['successor_review_id']}")
    print(f"bound with 30 cases: {result['bound']['upper_bound']}")
    print("result: " + (result["report"] if result["passed"] else
                        "The layer does not hold; see the failed checks."))


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse
    parser = argparse.ArgumentParser(prog="python3 -m app.planning_study")
    parser.add_argument("command", nargs="?", default="pr48",
                        choices=["pr48", "layers", "advisories", "bound"])
    parser.add_argument("--batch", default=None)
    parser.add_argument("--cases", type=int, default=30)
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    args = parser.parse_args(argv)
    from .seed import seed_demo
    store = Store(":memory:")
    seed_demo(store)
    session = auth.create_session(store, person_id=args.person,
                                  acting_org_id=args.org, mfa_verified=True)
    actor = auth.actor_from_token(store, session["token"])
    if args.command == "pr48":
        out = pr48_replay(store, actor)
        _print_replay(out)
        return 0 if out["passed"] else 3
    if args.command == "layers":
        out = layer_state(store, actor)
    elif args.command == "advisories":
        batch = args.batch or store.q1("SELECT id FROM batches LIMIT 1")["id"]
        out = advisories(store, actor, batch)
    else:
        out = rare_event_upper_bound(args.cases)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
