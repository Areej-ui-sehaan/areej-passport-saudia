"""PR-48 HTTP contract: the layers, the reference, the advisory and the packet.

Everything asserted here is HTTP — status codes, bodies and refusal codes.  The
domain behaviour (A12's four abstentions, the conformal arithmetic, the structural
guarantees) is covered in `tests/test_pr48_planning_study.py`.
"""
import unittest

from datetime import timedelta

from app import cases
from app.seed import ASHA, EPC_ORG, FARAH, MEERA
from app.util import iso_z, now_dt
from tests.support import actor, project_id
from tests.test_http_pr24 import Pr24HttpFixture

RIGHTS = {"licence_ref": "LIC-9 (fictional)",
          "licensed_use": ["offline export"],
          "derived_uses": ["planning_duration"]}


def residuals_at_three_hours():
    return [0.01 * (index + 1) for index in range(89)] + [3.0] * 10


class Pr48HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.now = now_dt()
        self.batch = cases.create_batch(
            self.store, actor(self.store, FARAH), project_id=self.pid,
            opening_litres_raw="9 kL", opening_state="measured")["id"]

    def register_study(self, **kw):
        body = {"study_ref": "STUDY-4",
                "provider": "BioWin 4.0 offline export (fictional)",
                "reference_version": "REF-1",
                "target": "planning_duration_hours", "units": "hours",
                "horizon_hours": 24,
                "scope": ["transfer window at the commissioning point"],
                "assumptions": ["steady feed"],
                "limitations": ["no biological claim"], "rights": RIGHTS,
                "derived_use": "planning_duration", "outcome_observable": True,
                "reviewer_person": MEERA, "cost_inr": "120000.00",
                "effective_from": iso_z(self.now - timedelta(days=90))}
        body.update(kw)
        return self.call("POST", "/v1/planning-studies", body,
                         token=self.admin_tok)

    def rows(self):
        out = []
        for index, family in enumerate(("F1", "F2", "F3", "F4")):
            for month in range(1, 4):
                reference = 6 + index + month / 4
                out.append({"family": family, "partition": "TRAIN",
                            "period": f"2026-{month:02d}", "site": "SITE-2",
                            "reference_hours": reference,
                            "surrogate_hours": reference + 0.3,
                            "baseline_hours": reference + 2.2})
        for index, family in enumerate(("F5", "F6", "F7", "F8")):
            for month in (8, 9):
                reference = 6 + index + month / 4
                out.append({"family": family, "partition": "EVAL",
                            "period": f"2026-{month:02d}", "site": "SITE-2",
                            "reference_hours": reference,
                            "surrogate_hours": reference + 0.4,
                            "baseline_hours": reference + 2.0})
        return out

    def evaluate(self, study_id, **kw):
        body = {"model_version": "MODEL-2", "rows": self.rows(),
                "tolerance_hours": 1.0, "min_gain_pct": 5}
        body.update(kw)
        return self.call("POST",
                         f"/v1/planning-studies/{study_id}/evaluations", body,
                         token=self.admin_tok)

    def calibrate(self, study_id, **kw):
        body = {"model_version": "MODEL-2", "population": "FIELD", "level": 0.90,
                "residuals": residuals_at_three_hours(),
                "calibrated_at": iso_z(self.now),
                "profile_revisions": ["SITE-2-R4"], "stale_after_hours": 24,
                "field_validation_ref": "FIELD-STUDY-1 (fictional)"}
        body.update(kw)
        return self.call("POST",
                         f"/v1/planning-studies/{study_id}/calibrations", body,
                         token=self.admin_tok)

    def promote(self, study_id, **kw):
        body = {"model_version": "MODEL-2",
                "intended_use": "estimate the planning duration of a proposed "
                                "transfer window for expert review",
                "training_population": "synthetic 60% by family",
                "calibration_population": "FIELD", "coverage": [0.86, 0.94],
                "interval_width_hours": 6.0, "unsupported_rate": 0.05,
                "worst_group": "SITE-2", "deviations": [],
                "hashes": {"model": "sha256:aaa", "reference": "sha256:bbb"},
                "reviewer_person": MEERA,
                "withdrawal_procedure": "Disable the layer and return to the "
                                        "existing review path.",
                "withdrawal_within_hours": 4,
                "field_validation_ref": "FIELD-STUDY-1 (fictional)",
                "state": "SHADOW", "study_id": study_id}
        body.update(kw)
        return self.call("POST", "/v1/research/layers/LAYER2/promote", body,
                         token=self.admin_tok)

    def advisory(self, **kw):
        body = {"study_id": self.study_id, "model_version": "MODEL-2",
                "predicted_hours": 8.0, "profile_revision": "SITE-2-R4",
                "policy_revision": "DEMO-3", "evidence_snapshot": "SNAP-47-2"}
        body.update(kw)
        return self.call("POST", f"/v1/cases/{self.batch}/planning-advisory",
                         body, token=self.officer_tok)

    def enabled_layer(self):
        status, study = self.register_study()
        self.assertEqual(status, 201, study)
        self.study_id = study["study_id"]
        status, evaluation = self.evaluate(self.study_id)
        self.assertEqual(status, 201, evaluation)
        status, calibration = self.calibrate(self.study_id)
        self.assertEqual(status, 201, calibration)
        status, promoted = self.promote(self.study_id)
        self.assertEqual(status, 201, promoted)
        return promoted


class TestTheLayerSurface(Pr48HttpFixture):
    def test_both_layers_are_served_and_start_disabled(self):
        status, body = self.call("GET", "/v1/research/layers",
                                 token=self.officer_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["layer2"]["state"], "DISABLED")
        self.assertEqual(body["layer3"]["state"], "DISABLED")
        self.assertIn("neither can influence a current status",
                      body["summary"])

    def test_an_advisory_on_a_disabled_layer_is_refused(self):
        status, study = self.register_study()
        self.assertEqual(status, 201, study)
        self.study_id = study["study_id"]
        status, body = self.advisory()
        self.assertEqual(status, 409, body)
        self.assertEqual(body["code"], "LAYER_DISABLED")
        self.assertEqual(body["layer"], "LAYER2")

    def test_a_study_is_registered_and_listed(self):
        status, study = self.register_study()
        self.assertEqual(status, 201, study)
        self.assertEqual(study["target"], "planning_duration_hours")
        self.assertEqual(study["rights"]["licence_ref"], "LIC-9 (fictional)")
        status, listed = self.call("GET", "/v1/planning-studies",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual([item["study_id"] for item in listed["studies"]],
                         [study["study_id"]])

    def test_a_biological_target_is_refused_over_http(self):
        status, body = self.register_study(target="personal_health_risk")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "TARGET_IS_BIOLOGICAL")

    def test_an_unlicensed_derived_use_is_refused_over_http(self):
        status, body = self.register_study(derived_use="discharge_decision")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "RIGHTS_NOT_LICENSED_FOR_USE")

    def test_a_preparer_cannot_register_a_study(self):
        status, study = self.register_study()
        self.assertEqual(status, 201, study)
        status, body = self.call(
            "POST", f"/v1/planning-studies/{study['study_id']}/evaluations",
            {"model_version": "MODEL-2", "rows": self.rows(),
             "tolerance_hours": 1.0}, token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")

    def test_an_evaluation_is_recorded_with_its_metrics(self):
        status, study = self.register_study()
        status, evaluation = self.evaluate(study["study_id"])
        self.assertEqual(status, 201, evaluation)
        self.assertEqual(evaluation["verdict"], "PASS")
        self.assertEqual(evaluation["metrics"]["rows_evaluated"], 8)
        status, listed = self.call(
            "GET", f"/v1/planning-studies/{study['study_id']}/evaluations",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed["evaluations"]), 1)

    def test_a_leaking_partition_is_refused_over_http(self):
        status, study = self.register_study()
        rows = self.rows() + [{"family": "F1", "partition": "EVAL",
                               "period": "2026-12", "site": "SITE-2",
                               "reference_hours": 10, "surrogate_hours": 10.1,
                               "baseline_hours": 12}]
        status, body = self.evaluate(study["study_id"], rows=rows)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "PARTITION_LEAKS_FAMILY")

    def test_a_calibration_is_recorded_with_its_rank(self):
        status, study = self.register_study()
        status, calibration = self.calibrate(study["study_id"])
        self.assertEqual(status, 201, calibration)
        self.assertEqual(calibration["sample_count"], 99)
        finite = next(check for check in calibration["checks"]
                      if check["name"] == "a_finite_interval_exists_at_this_level")
        self.assertTrue(finite["ok"])
        self.assertEqual(finite["rank"], 90)


class TestTheAdvisorySurface(Pr48HttpFixture):
    def test_promotion_needs_the_packet_over_http(self):
        status, study = self.register_study()
        self.assertEqual(status, 201, study)
        self.evaluate(study["study_id"])
        status, body = self.promote(study["study_id"], intended_use="")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "PACKET_INCOMPLETE")
        self.assertEqual(body["missing"], ["intended_use"])

    def test_a_promotion_without_an_evaluation_is_refused(self):
        status, study = self.register_study()
        status, body = self.promote(study["study_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NO_EVALUATION")

    def test_a_promoted_shadow_layer_serves_an_advisory(self):
        self.enabled_layer()
        status, out = self.advisory(deadline_at=iso_z(self.now +
                                                      timedelta(hours=20)))
        self.assertEqual(status, 201, out)
        self.assertEqual(out["disposition"], "ELIGIBLE_FOR_REVIEW")
        self.assertEqual(out["interval"], [5.0, 11.0])
        self.assertEqual(out["mode"], "SHADOW")
        self.assertFalse(out["can_issue_authorization"])

    def test_the_abstentions_are_served_with_their_reasons(self):
        self.enabled_layer()
        cases_and_expected = {
            "profile_revision": ("SITE-9-R1", "UNSUPPORTED_PROFILE"),
            "evidence_snapshot": ("", "EVIDENCE_MISSING"),
        }
        for field, (value, reason) in cases_and_expected.items():
            with self.subTest(field=field):
                status, out = self.advisory(**{field: value})
                self.assertEqual(status, 201, out)
                self.assertEqual(out["disposition"], "ABSTAIN")
                self.assertEqual(out["reasons"], [reason])

    def test_a_deadline_inside_the_interval_is_served_as_an_abstention(self):
        self.enabled_layer()
        status, out = self.advisory(deadline_at=iso_z(self.now +
                                                      timedelta(hours=8)))
        self.assertEqual(status, 201, out)
        self.assertEqual(out["reasons"], ["DEADLINE_INSIDE_INTERVAL"])
        self.assertEqual(out["next_task"], "REQUEST_REVIEWER_ESTIMATE")

    def test_advisories_are_listed_for_the_case(self):
        self.enabled_layer()
        self.advisory()
        status, listed = self.call(
            "GET", f"/v1/cases/{self.batch}/planning-advisories",
            token=self.officer_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed["advisories"]), 1)

    def test_a_referral_is_served_with_its_successor(self):
        self.enabled_layer()
        status, out = self.advisory()
        status, referral = self.call(
            "POST", f"/v1/planning-advisories/{out['assessment_id']}/referral",
            {"instruction_ref": "Udyog order 12/2026 (fictional)",
             "required_evidence": ["re-run treatability"],
             "successor_review_id": "REV-47-3"}, token=self.admin_tok)
        self.assertEqual(status, 201, referral)
        self.assertEqual(referral["successor_review_id"], "REV-47-3")
        self.assertEqual(referral["disposition"],
                         "REFER_FOR_TREATMENT_AND_RETEST")

    def test_a_disagreement_is_served_and_keeps_the_override_out_of_training(self):
        self.enabled_layer()
        status, out = self.advisory()
        status, disagreement = self.call(
            "POST",
            f"/v1/planning-advisories/{out['assessment_id']}/disagreement",
            {"reviewer_person": MEERA,
             "reviewer_reason": "The window includes a delay the reference does "
                                "not model.",
             "actual_decision": "Estimated 14 hours by hand."},
            token=self.officer_tok)
        self.assertEqual(status, 201, disagreement)
        self.assertFalse(disagreement["used_for_training"])
        self.assertFalse(disagreement["display_disabled"])

    def test_a_confirmed_violation_disables_the_layer_over_http(self):
        self.enabled_layer()
        status, out = self.advisory()
        status, disagreement = self.call(
            "POST",
            f"/v1/planning-advisories/{out['assessment_id']}/disagreement",
            {"reviewer_person": MEERA,
             "reviewer_reason": "The advisory was used to clear a restriction.",
             "actual_decision": "Reinstated the restriction.",
             "confirmed_rule_violation": True}, token=self.officer_tok)
        self.assertEqual(status, 201, disagreement)
        self.assertTrue(disagreement["display_disabled"])
        status, body = self.advisory()
        self.assertEqual(status, 409, body)
        self.assertEqual(body["code"], "LAYER_DISABLED")

    def test_disabling_a_layer_needs_a_reason(self):
        status, body = self.call("POST", "/v1/research/layers/LAYER2/disable",
                                 {}, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")

    def test_the_rare_event_bound_is_served(self):
        status, bound = self.call("GET", "/v1/planning-advisories/bound?cases=30",
                                  token=self.records_tok)
        self.assertEqual(status, 200, bound)
        self.assertEqual(bound["upper_bound"], 0.095)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
