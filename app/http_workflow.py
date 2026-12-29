"""PR-43 HTTP surface: the core workflow record G2 is signed against.

The surface follows the same two-call shape as G1: ``POST …/workflow`` executes
A14–A18 against the project's own state (with the field mapping set, the
effective-date tests and the reconciliation) and records the result, while
``GET …/workflow/g2`` returns the references a signature should cite — or refuses,
naming the items that failed.
"""
from __future__ import annotations

from . import workflow
from .auth import Actor
from .db import Store


class WorkflowHandlers:
    def __init__(self, store: Store):
        self.store = store

    # ------------------------------------------------------ field mappings ---
    def record_field_mapping_set(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, workflow.record_field_mapping_set(
            self.store, actor, project_id=params["project_id"],
            source_system=body.get("source_system") or "",
            purpose=body.get("purpose") or "passport",
            entries=body.get("entries") or [])

    def current_field_mapping_set(self, actor: Actor, params, query, body):
        mapping = workflow.current_field_mapping_set(
            self.store, actor, params["project_id"],
            purpose=(query or {}).get("purpose") or "passport",
            source_system=(query or {}).get("source_system") or None)
        return 200, {"mapping": mapping}

    # --------------------------------------------------------- acceptances ---
    def run_acceptance(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, workflow.run_acceptance(
            self.store, actor, project_id=params["project_id"],
            acceptance=params["acceptance"],
            batch_id=body.get("batch_id") or (query or {}).get("batch_id") or None)

    def run_reconciliation(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, workflow.run_double_entry_reconciliation(
            self.store, actor, project_id=params["project_id"],
            batch_id=body.get("batch_id") or None)

    def run_effective_date_tests(self, actor: Actor, params, query, body):
        return 201, workflow.run_effective_date_tests(
            self.store, actor, project_id=params["project_id"])

    # ------------------------------------------------------ workflow record ---
    def record_core_workflow(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, workflow.record_core_workflow(
            self.store, actor, project_id=params["project_id"],
            batch_id=body.get("batch_id") or None,
            mapping_set_id=body.get("mapping_set_id") or None)

    def workflow_snapshot(self, actor: Actor, params, query, body):
        return 200, workflow.workflow_snapshot(self.store, actor,
                                               params["project_id"])

    def workflow_g2_evidence(self, actor: Actor, params, query, body):
        return 200, workflow.g2_evidence(self.store, actor, params["project_id"])
