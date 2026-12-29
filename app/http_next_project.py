"""PR-46 HTTP surface: the next-project record G5 is signed against, and the two
kinds of measurement it observes.

``POST …/next-project/terms`` declares the commercial basis — the next project,
its approved policy, the agreed price and (where one is declared) today's effort
as the baseline.  ``POST …/burden`` records one organisation's measured effort on
one case.  ``POST …/next-project`` observes both, the case counts and the next
project's inheritance, and records the version.  ``GET …/next-project/g5`` returns
the references a signature should cite, or refuses and names the failing items and
the owners who can close them.
"""
from __future__ import annotations

from . import next_project
from .auth import Actor
from .db import Store


class NextProjectHandlers:
    def __init__(self, store: Store):
        self.store = store

    def declare_next_project_terms(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, next_project.declare_terms(
            self.store, actor, project_id=params["project_id"],
            next_project_id=body.get("next_project_id"),
            policy_version_id=body.get("policy_version_id"),
            price_basis=body.get("price_basis"),
            price_amount_inr=body.get("price_amount_inr"),
            price_basis_ref=body.get("price_basis_ref"),
            receiver_mode=body.get("receiver_mode"),
            baselines=body.get("baselines") or [],
            baseline_ref=body.get("baseline_ref") or "")

    def record_burden(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, next_project.record_burden(
            self.store, actor, project_id=params["project_id"],
            batch_id=body.get("batch_id"),
            organisation_id=body.get("organisation_id"),
            role=body.get("role"),
            active_minutes=body.get("active_minutes"),
            waiting_minutes=body.get("waiting_minutes", 0),
            revisions=body.get("revisions", 1),
            basis_ref=body.get("basis_ref"),
            note=body.get("note") or "")

    def list_burden(self, actor: Actor, params, query, body):
        return 200, {"project_id": params["project_id"],
                     "measurements": next_project.burden_measurements(
                         self.store, actor, params["project_id"])}

    def record_next_project(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, next_project.record_next_project(
            self.store, actor, project_id=params["project_id"],
            batch_id=body.get("batch_id")
            or (query or {}).get("batch_id") or None)

    def next_project_snapshot(self, actor: Actor, params, query, body):
        return 200, next_project.next_project_snapshot(
            self.store, actor, params["project_id"])

    def next_project_g5_evidence(self, actor: Actor, params, query, body):
        return 200, next_project.g5_evidence(self.store, actor,
                                             params["project_id"])
