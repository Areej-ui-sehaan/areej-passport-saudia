"""PR-63 HTTP surface: the case as the counted unit (Delivery Plan §03).

Four routes, and the report carries the counting decision made visible: every case in the
project with its lineage group and whether it already carries a count (``case_units``). Counting is a
write gated on ``case_count`` (an MFA-verified action, because the count is what a client
is charged for); withdrawal is a second write with its own basis, never a delete.

Routes:

* ``GET  /v1/projects/{project_id}/case-counts`` — the report: units, packages, outcomes.
* ``POST /v1/projects/{project_id}/case-counts`` — count one case, once.
* ``GET  /v1/case-counts/{count_id}`` — one count.
* ``POST /v1/case-counts/{count_id}/withdraw`` — withdraw it, with a basis.
"""
from __future__ import annotations

from . import counting, projects
from .auth import Actor
from .db import Store


class CountingHandlers:
    def __init__(self, store: Store):
        self.store = store

    def case_count_report(self, actor: Actor, params, query, body):
        return 200, counting.case_count_report(self.store, actor,
                                               params["project_id"])

    def count_case(self, actor: Actor, params, query, body):
        projects.get_project(self.store, actor, params["project_id"])
        return 201, counting.count_case(
            self.store, actor, params["project_id"],
            batch_id=body.get("case_id") or body.get("batch_id"),
            basis_ref=body.get("basis_ref"),
            package_ref=body.get("package_ref") or "",
            route_decision_ids=body.get("route_decision_ids") or [])

    def get_count(self, actor: Actor, params, query, body):
        return 200, counting.get_count(self.store, actor, params["count_id"])

    def withdraw_count(self, actor: Actor, params, query, body):
        return 200, counting.withdraw_count(
            self.store, actor, params["count_id"],
            basis_ref=body.get("basis_ref"),
            reason=body.get("reason") or "")
