"""PR-47 HTTP surface: the release acceptance record and the tests behind it.

``POST …/tests`` records one acceptance test — three artefacts must agree before
it counts as a pass, and a failure keeps its defect.  ``POST …/waivers`` waives a
*noncritical* failure with a control, an owner and an expiry; Severity 0 is
refused.  ``GET …/trace`` is §30's traceability table, computed.  ``POST
…/acceptance`` records the summary both organisations receive, or refuses and
says which gate, test or field is missing.
"""
from __future__ import annotations

from . import release_acceptance
from .auth import Actor
from .db import Store


class ReleaseAcceptanceHandlers:
    def __init__(self, store: Store):
        self.store = store

    def record_acceptance_test(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, release_acceptance.record_test(
            self.store, actor, release_ref=params["release_ref"],
            test_id=body.get("test_id"), result=body.get("result"),
            fixture=body.get("fixture"),
            starting_version=body.get("starting_version"),
            expected_outcome=body.get("expected_outcome"),
            observed_outcome=body.get("observed_outcome"),
            performer_person=body.get("performer_person"),
            visible_result_ref=body.get("visible_result_ref"),
            events_ref=body.get("events_ref"),
            export_ref=body.get("export_ref"),
            defect=body.get("defect"),
            retest_of=body.get("retest_of"),
            approved_by_person=body.get("approved_by_person"),
            performed_at=body.get("performed_at"))

    def list_acceptance_tests(self, actor: Actor, params, query, body):
        return 200, release_acceptance.tests(self.store, actor,
                                             params["release_ref"])

    def acceptance_state(self, actor: Actor, params, query, body):
        return 200, release_acceptance.acceptance_state(
            self.store, actor, params["release_ref"])

    def acceptance_record(self, actor: Actor, params, query, body):
        return 200, release_acceptance.acceptance_record(
            self.store, actor, params["release_ref"])

    def acceptance_summary(self, actor: Actor, params, query, body):
        return 200, release_acceptance.signed_summary(
            self.store, actor, params["release_ref"])

    def acceptance_traceability(self, actor: Actor, params, query, body):
        return 200, release_acceptance.traceability(
            self.store, actor, params["release_ref"])

    def grant_acceptance_waiver(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, release_acceptance.grant_waiver(
            self.store, actor, release_ref=params["release_ref"],
            test_id=body.get("test_id"),
            noncritical_reason=body.get("noncritical_reason"),
            compensating_control=body.get("compensating_control"),
            accountable_person=body.get("accountable_person"),
            accountable_role=body.get("accountable_role"),
            expires_at=body.get("expires_at"))

    def list_acceptance_waivers(self, actor: Actor, params, query, body):
        include = str((query or {}).get("include_withdrawn") or "").lower() in {
            "1", "true"}
        return 200, release_acceptance.waivers(
            self.store, actor, params["release_ref"],
            include_withdrawn=include)

    def withdraw_acceptance_waiver(self, actor: Actor, params, query, body):
        body = body or {}
        return 200, release_acceptance.withdraw_waiver(
            self.store, actor, release_ref=params["release_ref"],
            waiver_id=params["waiver_id"], reason=body.get("reason"))

    def record_acceptance(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, release_acceptance.record_acceptance(
            self.store, actor, release_ref=params["release_ref"],
            build_identifier=body.get("build_identifier"),
            policy_version_id=body.get("policy_version_id"),
            jurisdiction=body.get("jurisdiction"),
            approvers=body.get("approvers"),
            test_artefacts=body.get("test_artefacts"),
            known_limitations=body.get("known_limitations"),
            fallback_plan=body.get("fallback_plan"),
            next_review_at=body.get("next_review_at"),
            acceptance_date=body.get("acceptance_date"))
