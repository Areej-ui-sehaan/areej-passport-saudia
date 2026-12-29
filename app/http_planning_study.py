"""PR-48 HTTP surface: layer 2, the bounded planning-study advisory.

``POST /v1/planning-studies`` registers the licensed reference; ``…/evaluations``
and ``…/calibrations`` record the surrogate comparison and the interval's
calibration.  ``POST /v1/cases/{id}/planning-advisory`` returns one advisory — or
an abstention with a named reason — and ``POST /v1/cases/{id}/planning-advisory``
is the only place a reviewer ever sees one.  ``POST /v1/research/layers/{layer}``
promotes or disables a layer; both start disabled and are enabled independently.
"""
from __future__ import annotations

from . import planning_study
from .auth import Actor
from .db import Store


class PlanningStudyHandlers:
    def __init__(self, store: Store):
        self.store = store

    # -- the layer ---------------------------------------------------------
    def research_layers(self, actor: Actor, params, query, body):
        return 200, planning_study.layer_state(self.store, actor)

    def promote_research_layer(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, planning_study.promote_layer(
            self.store, actor, layer=params.get("layer", "LAYER2"),
            study_id=body.get("study_id"),
            model_version=body.get("model_version"),
            intended_use=body.get("intended_use"),
            training_population=body.get("training_population"),
            calibration_population=body.get("calibration_population"),
            coverage=body.get("coverage"),
            interval_width_hours=body.get("interval_width_hours"),
            unsupported_rate=body.get("unsupported_rate"),
            worst_group=body.get("worst_group"),
            deviations=body.get("deviations"),
            hashes=body.get("hashes"),
            reviewer_person=body.get("reviewer_person"),
            withdrawal_procedure=body.get("withdrawal_procedure"),
            withdrawal_within_hours=body.get("withdrawal_within_hours"),
            field_validation_ref=body.get("field_validation_ref"),
            state=body.get("state") or "SHADOW")

    def disable_research_layer(self, actor: Actor, params, query, body):
        body = body or {}
        return 200, planning_study.disable_layer(
            self.store, actor, layer=params.get("layer", "LAYER2"),
            reason=body.get("reason"))

    # -- R2-01 -------------------------------------------------------------
    def register_planning_study(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, planning_study.register_study(
            self.store, actor, study_ref=body.get("study_ref"),
            provider=body.get("provider"),
            reference_version=body.get("reference_version"),
            target=body.get("target"), units=body.get("units"),
            horizon_hours=body.get("horizon_hours"), scope=body.get("scope"),
            assumptions=body.get("assumptions"),
            limitations=body.get("limitations"), rights=body.get("rights"),
            derived_use=body.get("derived_use"),
            outcome_observable=body.get("outcome_observable"),
            reviewer_person=body.get("reviewer_person"),
            biological=bool(body.get("biological")),
            cost_inr=body.get("cost_inr"),
            effective_from=body.get("effective_from"),
            effective_to=body.get("effective_to"))

    def list_planning_studies(self, actor: Actor, params, query, body):
        include = str((query or {}).get("include_superseded") or "").lower() in {
            "1", "true"}
        return 200, {"studies": planning_study.studies(
            self.store, actor, include_superseded=include)}

    # -- R2-02 -------------------------------------------------------------
    def record_surrogate_evaluation(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, planning_study.evaluate_surrogate(
            self.store, actor, study_id=params["study_id"],
            model_version=body.get("model_version"), rows=body.get("rows"),
            tolerance_hours=body.get("tolerance_hours"),
            baseline_kind=body.get("baseline_kind") or "DIRECT_CALCULATION",
            min_gain_pct=body.get("min_gain_pct") or 0)

    def list_surrogate_evaluations(self, actor: Actor, params, query, body):
        return 200, {"study_id": params["study_id"],
                     "evaluations": planning_study.evaluations(
                         self.store, actor, params["study_id"])}

    # -- R2-03 -------------------------------------------------------------
    def record_calibration_set(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, planning_study.record_calibration(
            self.store, actor, study_id=params["study_id"],
            model_version=body.get("model_version"),
            population=body.get("population"), level=body.get("level"),
            residuals=body.get("residuals"),
            calibrated_at=body.get("calibrated_at"),
            profile_revisions=body.get("profile_revisions"),
            stale_after_hours=body.get("stale_after_hours", 24),
            field_validation_ref=body.get("field_validation_ref"))

    # -- R2-04 -------------------------------------------------------------
    def planning_advisory(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, planning_study.advisory(
            self.store, actor, batch_id=params["batch_id"],
            study_id=body.get("study_id"),
            model_version=body.get("model_version"),
            predicted_hours=body.get("predicted_hours"),
            profile_revision=body.get("profile_revision") or "",
            policy_revision=body.get("policy_revision") or "",
            evidence_snapshot=body.get("evidence_snapshot") or "",
            deadline_at=body.get("deadline_at"))

    def list_planning_advisories(self, actor: Actor, params, query, body):
        return 200, {"batch_id": params["batch_id"],
                     "advisories": planning_study.advisories(
                         self.store, actor, params["batch_id"])}

    def record_advisory_referral(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, planning_study.record_referral(
            self.store, actor, advisory_id=params["advisory_id"],
            instruction_ref=body.get("instruction_ref"),
            required_evidence=body.get("required_evidence"),
            successor_review_id=body.get("successor_review_id"),
            deadline_at=body.get("deadline_at"))

    def record_advisory_disagreement(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, planning_study.record_disagreement(
            self.store, actor, advisory_id=params["advisory_id"],
            reviewer_person=body.get("reviewer_person"),
            reviewer_reason=body.get("reviewer_reason"),
            actual_decision=body.get("actual_decision"),
            confirmed_rule_violation=bool(body.get("confirmed_rule_violation")))

    def rare_event_bound(self, actor: Actor, params, query, body):
        try:
            observations = int((query or {}).get("cases") or 30)
        except (TypeError, ValueError):
            observations = 30
        return 200, planning_study.rare_event_upper_bound(observations)
