"""PR-57 HTTP surface: a change of plan as a first-class outcome (§01).

Recording a change of plan is an amendment to the case's own stated intent, so it
uses the case-editing action (``batch_save``) rather than the decision surface: the
party that *decided* the change is named on the record and resolved where the product
can resolve it, but the act of recording is the case owner's.  Nothing here decides
anything, and no route changes a status.

Routes:

* ``POST /v1/batches/{batch_id}/plan-changes`` — record a change.  Body:
  ``{kind, reason, decided_by_org, new_destination?/new_route?/new_receiving_point?,
  new_quantity?/quantity?, date?/new_on?, planned_on?, decided_by_person?,
  decided_at?, authority_ref?, change_ref?, note?}``.
* ``GET  /v1/batches/{batch_id}/plan-changes`` — the case's changes, newest last,
  with the effective one named.
* ``GET  /v1/plan-changes/{change_id}`` — one change with its citation, activity and
  flags.
* ``GET  /v1/batches/{batch_id}/plan`` — the plan in force and how the case may be
  presented because of it.
* ``GET  /v1/projects/{id}/plan-changes`` — the project's changes and the counts of
  cases that are no longer evidence for the plan they were sealed under.
"""
from __future__ import annotations

from . import plan_changes
from .auth import Actor
from .db import Store
from .errors import validation


class PlanChangeHandlers:
    def __init__(self, store: Store):
        self.store = store

    def record_plan_change(self, actor: Actor, params, query, body):
        body = body or {}
        for field in ("kind", "reason", "decided_by_org"):
            if not str(body.get(field) or "").strip():
                raise validation(
                    f"{field} is required to record a change of plan.",
                    code="PLAN_CHANGE_FIELD_MISSING", missing_field=field)
        out = plan_changes.record_change(
            self.store, actor, batch_id=params["batch_id"],
            kind=body["kind"], reason=body["reason"],
            new_destination=body.get("new_destination") or "",
            new_route=body.get("new_route") or "",
            new_receiving_point=body.get("new_receiving_point") or "",
            new_quantity_raw=(body.get("new_quantity")
                              or body.get("new_quantity_raw")
                              or body.get("quantity") or None),
            new_on=body.get("new_on") or body.get("date") or "",
            planned_on=body.get("planned_on") or "",
            decided_by_org=body["decided_by_org"],
            decided_by_person=body.get("decided_by_person") or None,
            decided_at=body.get("decided_at") or None,
            authority_ref=body.get("authority_ref") or "",
            change_ref=body.get("change_ref") or "",
            note=body.get("note") or "")
        return (200 if out.get("duplicate") else 201), out

    def list_plan_changes(self, actor: Actor, params, query, body):
        return 200, plan_changes.list_changes(self.store, actor,
                                              params["batch_id"])

    def get_plan_change(self, actor: Actor, params, query, body):
        return 200, plan_changes.get_change(self.store, actor,
                                            params["change_id"])

    def case_plan(self, actor: Actor, params, query, body):
        return 200, plan_changes.effective_plan(self.store, actor,
                                                params["batch_id"])

    def list_project_plan_changes(self, actor: Actor, params, query, body):
        return 200, plan_changes.project_changes(self.store, actor,
                                                 params["project_id"])
