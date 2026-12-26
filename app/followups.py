"""PR-22 Follow-up observation windows.

Assignments bind a utility-approved definition.  Outcomes are immutable
rows; a correction supersedes its predecessor without editing it.  Derived
outcome rules are conservative: a declined case with no execution is
“No exposure under proposed route.”, while a missing report is “Unknown” —
never “No impact”.
"""
from __future__ import annotations

from datetime import timedelta

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .util import new_id, now_iso, now_dt, parse_instant, iso_z

OUTCOME_LABELS = {
    "NO_IMPACT": "No impact reported",
    "IMPACT_OBSERVED": "Impact observed",
    "NO_EXPOSURE": "No exposure under proposed route.",
    "UNKNOWN": "Unknown",
    "NOT_APPLICABLE": "Not applicable",
}
NO_EXPOSURE_LABEL = "No exposure under proposed route."
UNKNOWN_LABEL = "Unknown"


def _definition_or_404(store: Store, definition_id) -> dict:
    row = store.q1("SELECT * FROM followup_definitions WHERE id=?", (definition_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _assignment_or_404(store: Store, assignment_id) -> dict:
    row = store.q1("SELECT * FROM followup_assignments WHERE id=?", (assignment_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def create_definition(store: Store, actor: Actor, *, project_id, code, title="",
                      definition_ref="", window_days=None, window_start=None,
                      window_end=None, approved_by_person=None,
                      approved_by_org=None) -> dict:
    auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "followup_admin", project_id=project_id)
    if not code or not str(code).strip():
        raise missing_basis("code")
    if window_days is None and not (window_start and window_end):
        raise missing_basis("window_days or window_start/window_end")
    days = None
    if window_days is not None:
        try:
            days = int(window_days)
        except Exception:
            raise validation("window_days must be an integer.")
        if days <= 0:
            raise validation("window_days must be positive.")
    ws = iso_z(parse_instant(window_start, "window_start")) if window_start else None
    we = iso_z(parse_instant(window_end, "window_end")) if window_end else None
    if ws and we and we <= ws:
        raise validation("window_end must follow window_start.")
    existing = store.q1("SELECT id FROM followup_definitions WHERE project_id=? AND code=?",
                        (project_id, str(code).strip()))
    if existing:
        return get_definition(store, actor, existing["id"])
    def_id = new_id("FLD")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO followup_definitions(id,project_id,code,title,definition_ref,"
            "window_days,window_start,window_end,approved_by_person,approved_by_org,"
            "approved_at,created_by_person,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (def_id, project_id, str(code).strip(), title or "", definition_ref or "",
             days, ws, we, approved_by_person or actor.person_id,
             approved_by_org or actor.acting_org_id, now, actor.person_id, now))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=project_id,
                           actor_person_id=actor.person_id,
                           action="FOLLOWUP_DEFINITION_APPROVED",
                           entity_type="followup_definition", entity_id=def_id,
                           payload={"code": str(code).strip(),
                                    "definition_ref": definition_ref or ""})
    return get_definition(store, actor, def_id)


def get_definition(store: Store, actor: Actor, definition_id) -> dict:
    definition = _definition_or_404(store, definition_id)
    auth.accessible_project_or_404(store, actor, definition["project_id"])
    return definition


def list_definitions(store: Store, actor: Actor, project_id) -> list:
    auth.accessible_project_or_404(store, actor, project_id)
    return [dict(r) for r in store.q(
        "SELECT * FROM followup_definitions WHERE project_id=? ORDER BY code", (project_id,))]


def assign_followup(store: Store, actor: Actor, *, batch_id, definition_id,
                    revision_id=None, window_start=None, window_end=None,
                    assignee_person_id=None, assignee_org_id=None) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    definition = _definition_or_404(store, definition_id)
    if definition["project_id"] != batch["project_id"]:
        raise validation("The follow-up definition belongs to another project.",
                         code="DEFINITION_PROJECT_MISMATCH")
    auth.check_action(store, actor, "followup_assign", project_id=batch["project_id"])
    start = parse_instant(window_start, "window_start") if window_start else now_dt()
    if window_end:
        end = parse_instant(window_end, "window_end")
    elif definition.get("window_days"):
        end = start + timedelta(days=int(definition["window_days"]))
    elif definition.get("window_end"):
        end = parse_instant(definition["window_end"], "window_end")
    else:
        raise missing_basis("window_end")
    if end <= start:
        raise validation("window_end must follow window_start.")
    assign_id = new_id("FLA")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO followup_assignments(id,batch_id,revision_id,project_id,"
            "definition_id,definition_ref,window_start,window_end,assignee_person_id,"
            "assignee_org_id,status,created_by_person,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (assign_id, batch_id, revision_id, batch["project_id"], definition_id,
             definition.get("definition_ref") or definition["code"],
             iso_z(start), iso_z(end), assignee_person_id, assignee_org_id,
             "assigned", actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="FOLLOWUP_ASSIGNED", entity_type="followup_assignment",
                           entity_id=assign_id,
                           payload={"definition_id": definition_id,
                                    "window_end": iso_z(end)})
    return get_assignment(store, actor, assign_id)


def record_outcome(store: Store, actor: Actor, assignment_id, *, outcome_code,
                   coverage_text="", source_ref="", uncertainty_text="",
                   competing_events="", reviewer_person_id=None, reported_at=None,
                   correction_of_id=None) -> dict:
    assignment = _assignment_or_404(store, assignment_id)
    cases.require_batch_access(store, actor, assignment["batch_id"])
    auth.check_action(store, actor, "followup_report", project_id=assignment["project_id"])
    code = (outcome_code or "").strip().upper()
    if code not in OUTCOME_LABELS:
        raise validation("outcome_code is not recognised.", allowed=sorted(OUTCOME_LABELS))
    if correction_of_id:
        prev = store.q1("SELECT * FROM followup_outcomes WHERE id=? AND assignment_id=?",
                        (correction_of_id, assignment_id))
        if not prev:
            raise validation("correction_of_id does not belong to this assignment.",
                             code="CORRECTION_TARGET_MISMATCH")
    when = parse_instant(reported_at, "reported_at") if reported_at else now_dt()
    outcome_id = new_id("FLO")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO followup_outcomes(id,assignment_id,correction_of_id,"
            "reported_by_person,reported_by_org,reported_at,coverage_text,source_ref,"
            "outcome_code,outcome_label,uncertainty_text,competing_events,"
            "reviewer_person_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (outcome_id, assignment_id, correction_of_id or None, actor.person_id,
             actor.acting_org_id, iso_z(when), coverage_text or "", source_ref or "",
             code, OUTCOME_LABELS[code], uncertainty_text or "", competing_events or "",
             reviewer_person_id or actor.person_id, now_iso()))
        conn.execute("UPDATE followup_assignments SET status='outcome_recorded' WHERE id=?",
                     (assignment_id,))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=assignment["project_id"], actor_person_id=actor.person_id,
                           action="FOLLOWUP_OUTCOME_RECORDED", entity_type="followup_assignment",
                           entity_id=assignment_id,
                           payload={"outcome_id": outcome_id, "outcome_code": code,
                                    "correction_of_id": correction_of_id or None})
    return get_assignment(store, actor, assignment_id)


def _derived_outcome(store: Store, assignment) -> dict:
    outcomes = [dict(r) for r in store.q(
        "SELECT * FROM followup_outcomes WHERE assignment_id=? ORDER BY created_at, rowid",
        (assignment["id"],))]
    exec_count = store.q1("SELECT COUNT(*) AS n FROM execution_reports WHERE batch_id=?",
                          (assignment["batch_id"],))["n"]
    if exec_count == 0:
        rev_clause = "AND revision_id=?" if assignment.get("revision_id") else ""
        params = [assignment["batch_id"]]
        if assignment.get("revision_id"):
            params.append(assignment["revision_id"])
        declined = store.q1(
            f"SELECT id, intent FROM decisions WHERE verification_status='verified' "
            f"AND intent IN ('REFUSAL','DIVERSION') AND revision_id IN "
            f"(SELECT id FROM batch_revisions WHERE batch_id=?) {rev_clause} "
            f"ORDER BY verified_at DESC, id DESC LIMIT 1", params)
        if declined:
            return {"outcome_code": "NO_EXPOSURE",
                    "outcome_label": NO_EXPOSURE_LABEL,
                    "basis": "verified_declined_decision_and_zero_executions",
                    "decision_id": declined["id"]}
    if outcomes:
        current = outcomes[-1]
        return {"outcome_code": current["outcome_code"],
                "outcome_label": current["outcome_label"],
                "basis": "latest_reported_outcome",
                "outcome_id": current["id"]}
    return {"outcome_code": "UNKNOWN", "outcome_label": UNKNOWN_LABEL,
            "basis": "missing_report"}


def _public_assignment(store: Store, row: dict) -> dict:
    out = dict(row)
    outcomes = [dict(r) for r in store.q(
        "SELECT * FROM followup_outcomes WHERE assignment_id=? ORDER BY created_at, rowid",
        (out["id"],))]
    current_id = outcomes[-1]["id"] if outcomes else None
    for o in outcomes:
        o["is_current"] = o["id"] == current_id
    out["outcomes"] = outcomes
    out["correction_history"] = outcomes
    derived = _derived_outcome(store, out)
    out["derived_outcome"] = derived
    out["derived_outcome_label"] = derived["outcome_label"]
    out["derived_outcome_code"] = derived["outcome_code"]
    try:
        overdue = derived["outcome_code"] == "UNKNOWN" and \
            parse_instant(out["window_end"], "window_end") < now_dt()
    except Exception:
        overdue = False
    out["overdue_missing_report"] = bool(overdue)
    return out


def get_assignment(store: Store, actor: Actor, assignment_id) -> dict:
    assignment = _assignment_or_404(store, assignment_id)
    cases.require_batch_access(store, actor, assignment["batch_id"])
    return _public_assignment(store, assignment)


def list_assignments(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    return [_public_assignment(store, dict(r)) for r in store.q(
        "SELECT * FROM followup_assignments WHERE batch_id=? ORDER BY created_at, rowid",
        (batch_id,))]
