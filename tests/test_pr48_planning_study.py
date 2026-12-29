"""PR-48: layer 2 — the reference, the surrogate, the interval and the abstention.

A12 is the acceptance test for the layer: *"Replay a new site, stale calibration,
missing evidence and a deadline inside the interval. The research component abstains
where unsupported. No resulting command can change authority status."*  Each of
those four situations has its own test here, and so does the rest of R2-01…R2-04.
"""
import ast
import unittest

from datetime import timedelta
from pathlib import Path

from app import cases, holds, planning_study as ps
from app.errors import ApiError
from app.seed import FARAH, KABIR, MEERA
from app.util import iso_z, now_dt
from tests.support import actor, project_id, seeded_store

RIGHTS = {"licence_ref": "LIC-9 (fictional)",
          "licensed_use": ["offline export"],
          "derived_uses": ["planning_duration"]}


def residuals_at_three_hours():
    """99 absolute errors whose 90th smallest is 3.0 h — PRD §27's example."""
    return [0.01 * (index + 1) for index in range(89)] + [3.0] * 10


class Pr48Case(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.meera = actor(self.store, MEERA)
        self.kabir = actor(self.store, KABIR)
        self.pid = project_id(self.store)
        self.held_batch = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]
        self.batch = cases.create_batch(
            self.store, self.admin, project_id=self.pid,
            opening_litres_raw="9 kL", opening_state="measured")["id"]
        self.now = now_dt()
        self.study = self.register()

    # -- fixtures ---------------------------------------------------------
    def register(self, **kw):
        body = dict(
            study_ref="STUDY-4", provider="BioWin 4.0 offline export (fictional)",
            reference_version="REF-1", target="planning_duration_hours",
            units="hours", horizon_hours=24,
            scope=["transfer window at the commissioning point"],
            assumptions=["steady feed"], limitations=["no biological claim"],
            rights=RIGHTS, derived_use="planning_duration",
            outcome_observable=True, reviewer_person=MEERA,
            cost_inr="120000.00",
            effective_from=iso_z(self.now - timedelta(days=90)))
        body.update(kw)
        return ps.register_study(self.store, self.admin, **body)

    def rows(self, **kw):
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
                            "surrogate_hours": kw.get("surrogate_offset", 0.4)
                            + reference,
                            "baseline_hours": reference + 2.0})
        return out

    def evaluate(self, **kw):
        body = dict(study_id=self.study["study_id"], model_version="MODEL-2",
                    rows=self.rows(), tolerance_hours=1.0, min_gain_pct=5)
        body.update(kw)
        return ps.evaluate_surrogate(self.store, self.admin, **body)

    def calibrate(self, **kw):
        body = dict(study_id=self.study["study_id"], model_version="MODEL-2-F",
                    population="FIELD", level=0.90,
                    residuals=residuals_at_three_hours(),
                    calibrated_at=iso_z(self.now),
                    profile_revisions=["SITE-2-R4"], stale_after_hours=24,
                    field_validation_ref="FIELD-STUDY-1 (fictional)")
        body.update(kw)
        return ps.record_calibration(self.store, self.admin, **body)

    def promote(self, **kw):
        body = dict(
            study_id=self.study["study_id"], model_version="MODEL-2",
            intended_use="estimate the planning duration of a proposed transfer "
                          "window for expert review",
            training_population="synthetic 60% by family",
            calibration_population="FIELD", coverage=[0.86, 0.94],
            interval_width_hours=6.0, unsupported_rate=0.05, worst_group="SITE-2",
            deviations=[], hashes={"model": "sha256:aaa",
                                   "reference": "sha256:bbb"},
            reviewer_person=MEERA,
            withdrawal_procedure="Disable the layer and return to the existing "
                                  "review path.",
            withdrawal_within_hours=4,
            field_validation_ref="FIELD-STUDY-1 (fictional)")
        body.update(kw)
        return ps.promote_layer(self.store, self.admin, **body)

    def enable(self):
        self.evaluate()
        self.calibrate()
        return self.promote()

    def issue(self, **kw):
        body = dict(batch_id=self.batch, study_id=self.study["study_id"],
                    model_version="MODEL-2-F", predicted_hours=8.0,
                    profile_revision="SITE-2-R4", policy_revision="DEMO-3",
                    evidence_snapshot="SNAP-47-2", at=iso_z(self.now))
        body.update(kw)
        return ps.advisory(self.store, self.admin, **body)

    def assertRefused(self, code, fn, *args, **kwargs):
        with self.assertRaises(ApiError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.body("t"))
        return caught.exception


class TestTheLayerIsOffByDefault(Pr48Case):
    def test_both_layers_start_disabled_and_independent(self):
        state = ps.layer_state(self.store, self.admin)
        self.assertEqual(state["layer2"]["state"], "DISABLED")
        self.assertEqual(state["layer3"]["state"], "DISABLED")
        self.assertIn("disabled independently", state["layer2"]["reason"])

    def test_a_disabled_layer_produces_no_advisory_at_all(self):
        error = self.assertRefused("LAYER_DISABLED", self.issue)
        self.assertEqual(error.status, 409)
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS n FROM planning_advisories")["n"], 0)

    def test_promoting_layer2_leaves_layer3_alone(self):
        promoted = self.enable()
        self.assertEqual(promoted["state"], "SHADOW")
        self.assertEqual(promoted["layers"]["layer3"]["state"], "DISABLED")
        self.assertEqual(ps.layer_state(self.store)["layer3"]["state"],
                         "DISABLED")

    def test_a_disabled_layer_can_be_turned_back_off_with_a_reason(self):
        self.enable()
        state = ps.disable_layer(self.store, self.admin, reason="Drift in the "
                                 "reference export.")
        self.assertEqual(state["layer2"]["state"], "DISABLED")
        self.assertIn("Drift", state["layer2"]["reason"])
        self.assertRefused("LAYER_DISABLED", self.issue)

    def test_an_unknown_layer_is_refused(self):
        self.assertRefused("LAYER_UNKNOWN", ps.disable_layer, self.store,
                           self.admin, layer="LAYER9", reason="x")


class TestTheReference(Pr48Case):
    def test_the_study_carries_its_rights_scope_and_reviewer(self):
        self.assertEqual(self.study["version"], 1)
        self.assertEqual(self.study["derived_use"], "planning_duration")
        self.assertEqual(self.study["rights"]["licence_ref"], "LIC-9 (fictional)")
        self.assertEqual(self.study["reviewer_person"], MEERA)
        self.assertTrue(self.study["outcome_observable"])
        self.assertFalse(self.study["biological"])

    def test_a_biological_target_is_refused(self):
        error = self.assertRefused("TARGET_IS_BIOLOGICAL", self.register,
                                   target="personal_health_risk")
        self.assertIn("not a planning quantity", error.message)

    def test_a_health_shaped_target_is_refused_without_the_flag(self):
        self.assertRefused("TARGET_IS_BIOLOGICAL", self.register,
                           target="downstream_health_exposure")

    def test_a_licence_for_the_export_is_not_a_licence_for_the_product(self):
        error = self.assertRefused("RIGHTS_NOT_LICENSED_FOR_USE", self.register,
                                   derived_use="discharge_decision")
        self.assertEqual(error.extra["licensed_uses"], ["planning_duration"])

    def test_a_target_that_cannot_be_observed_is_refused(self):
        self.assertRefused("TARGET_UNOBSERVABLE", self.register,
                           outcome_observable=False)

    def test_the_author_cannot_review_their_own_reference(self):
        self.assertRefused("REFERENCE_REVIEW_NOT_INDEPENDENT", self.register,
                           study_ref="STUDY-5", reviewer_person=FARAH)

    def test_an_unmatched_rights_object_is_refused(self):
        self.assertRefused("RIGHTS_MISSING", self.register, study_ref="STUDY-5",
                           rights={"derived_uses": ["planning_duration"]})

    def test_a_new_version_supersedes_the_old_one(self):
        second = self.register(limitations=["no biological claim",
                                            "calibration site only"])
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["supersedes_id"], self.study["study_id"])
        live = ps.studies(self.store, self.admin)
        self.assertEqual([study["study_id"] for study in live],
                         [second["study_id"]])
        both = ps.studies(self.store, self.admin, include_superseded=True)
        self.assertEqual(len(both), 2)


class TestTheSurrogate(Pr48Case):
    def test_it_is_compared_with_the_reference_and_a_baseline(self):
        evaluation = self.evaluate()
        self.assertEqual(evaluation["verdict"], "PASS", evaluation["blocking"])
        metrics = evaluation["metrics"]
        self.assertLess(metrics["median_abs_error_hours"],
                        metrics["baseline_median_abs_error_hours"])
        self.assertGreater(metrics["gain_pct"], 5)
        self.assertEqual(metrics["rows_evaluated"], 8)
        self.assertEqual(metrics["supported_share"], 1.0)

    def test_both_denominators_are_reported(self):
        rows = self.rows()
        rows[-1]["supported"] = False
        rows[-1]["surrogate_hours"] = None
        evaluation = self.evaluate(rows=rows)
        metrics = evaluation["metrics"]
        self.assertEqual(metrics["rows_abstained"], 1)
        self.assertLess(metrics["supported_share"], 1.0)
        self.assertEqual(metrics["supported_share_before_abstention"], 1.0)

    def test_a_family_in_two_partitions_invalidates_the_comparison(self):
        rows = self.rows() + [{"family": "F1", "partition": "EVAL",
                               "period": "2026-12", "site": "SITE-2",
                               "reference_hours": 10, "surrogate_hours": 10.1,
                               "baseline_hours": 12}]
        error = self.assertRefused("PARTITION_LEAKS_FAMILY", self.evaluate,
                                   rows=rows)
        self.assertEqual(error.extra["families"], ["F1"])

    def test_evaluation_rows_must_come_from_later_periods(self):
        rows = self.rows()
        for row in rows:
            if row["partition"] == "EVAL":
                row["period"] = "2026-02"
        self.assertRefused("EVALUATION_NOT_HELD_OUT", self.evaluate, rows=rows)

    def test_a_missed_tolerance_is_recorded_not_hidden(self):
        evaluation = self.evaluate(
            rows=[{**row, "surrogate_hours": row["reference_hours"] + 3.0}
                  for row in self.rows()])
        self.assertEqual(evaluation["verdict"], "HOLD")
        self.assertIn("the_worst_supported_group_meets_the_tolerance",
                      evaluation["blocking"])
        kept = ps.evaluations(self.store, self.admin, self.study["study_id"])
        self.assertEqual([item["verdict"] for item in kept], ["HOLD"])

    def test_a_model_that_does_not_beat_the_direct_calculation_earns_nothing(self):
        evaluation = self.evaluate(
            rows=[{**row, "surrogate_hours": row["baseline_hours"] + 0.5}
                  for row in self.rows()])
        self.assertEqual(evaluation["verdict"], "HOLD")
        self.assertIn("an_explicit_gain_over_the_direct_calculation",
                      evaluation["blocking"])

    def test_an_evaluated_row_without_a_baseline_is_refused(self):
        rows = self.rows()
        rows[-1]["baseline_hours"] = None
        self.assertRefused("BASELINE_MISSING", self.evaluate, rows=rows)

    def test_a_row_without_a_family_is_refused(self):
        rows = self.rows()
        rows[0]["family"] = ""
        self.assertRefused("ROW_WITHOUT_FAMILY", self.evaluate, rows=rows)


class TestTheInterval(Pr48Case):
    def test_the_split_conformal_arithmetic_of_the_prd(self):
        calibration = self.calibrate()
        out = ps.conformal_interval(calibration, 8.0)
        self.assertEqual(out["rank"], 90)
        self.assertEqual(out["sample_count"], 99)
        self.assertEqual(out["interval"], [5.0, 11.0])
        self.assertEqual(out["reasons"], [])

    def test_a_rank_beyond_the_sample_withholds_the_interval(self):
        calibration = self.calibrate(level=0.99, residuals=[1.0, 2.0],
                                     model_version="MODEL-SMALL")
        out = ps.conformal_interval(calibration, 8.0)
        self.assertIsNone(out["interval"])
        self.assertEqual(out["reasons"], ["CALIBRATION_TOO_SMALL"])
        self.assertEqual(out["rank"], 3)

    def test_a_missing_estimate_is_named_rather_than_zeroed(self):
        calibration = self.calibrate()
        out = ps.conformal_interval(calibration, None)
        self.assertIsNone(out["interval"])
        self.assertEqual(out["reasons"], ["MODEL_FAILURE"])

    def test_a_field_population_names_its_field_study(self):
        self.assertRefused("FIELD_CLAIM_WITHOUT_EVIDENCE", self.calibrate,
                           population="FIELD", field_validation_ref=None)

    def test_a_synthetic_population_cannot_cite_a_field_study(self):
        self.assertRefused("POPULATION_MISMATCH", self.calibrate,
                           population="SYNTHETIC_ONLY")

    def test_the_level_has_to_be_a_fraction(self):
        self.assertRefused("INVALID_LEVEL", self.calibrate, level=90)

    def test_the_population_has_to_be_named(self):
        self.assertRefused("POPULATION_UNKNOWN", self.calibrate,
                           population="MAYBE")


class TestTheAdvisoryAndA12(Pr48Case):
    def setUp(self):
        super().setUp()
        self.enable()

    def test_a_supported_case_is_eligible_for_review_with_an_interval(self):
        out = self.issue(deadline_at=iso_z(self.now + timedelta(hours=20)))
        self.assertEqual(out["disposition"], "ELIGIBLE_FOR_REVIEW")
        self.assertEqual(out["interval"], [5.0, 11.0])
        self.assertEqual(out["calibration_population"], "FIELD")
        self.assertFalse(out["can_issue_authorization"])

    def test_a12_a_new_site_abstains(self):
        out = self.issue(profile_revision="SITE-9-R1")
        self.assertEqual(out["disposition"], "ABSTAIN")
        self.assertEqual(out["reasons"], ["UNSUPPORTED_PROFILE"])
        self.assertIsNone(out["interval"])
        self.assertIn("was not in the calibration population", out["reason_text"])

    def test_a12_the_same_site_name_at_a_new_revision_is_a_new_site(self):
        # SITE-2 at revision R5 is not the population SITE-2-R4 was calibrated on.
        out = self.issue(profile_revision="SITE-2-R5")
        self.assertEqual(out["reasons"], ["UNSUPPORTED_PROFILE"])

    def test_a12_a_stale_calibration_abstains(self):
        self.calibrate(model_version="MODEL-3", calibrated_at=iso_z(
            self.now - timedelta(days=5)))
        out = self.issue(model_version="MODEL-3")
        self.assertEqual(out["disposition"], "ABSTAIN")
        self.assertEqual(out["reasons"], ["CALIBRATION_STALE"])

    def test_a12_missing_evidence_abstains(self):
        out = self.issue(evidence_snapshot="")
        self.assertEqual(out["disposition"], "ABSTAIN")
        self.assertEqual(out["reasons"], ["EVIDENCE_MISSING"])

    def test_a12_a_deadline_inside_the_interval_asks_for_a_reviewer_estimate(self):
        out = self.issue(deadline_at=iso_z(self.now + timedelta(hours=8)))
        self.assertEqual(out["disposition"], "ABSTAIN")
        self.assertEqual(out["reasons"], ["DEADLINE_INSIDE_INTERVAL"])
        self.assertEqual(out["next_task"], "REQUEST_REVIEWER_ESTIMATE")
        self.assertEqual(out["interval"], [5.0, 11.0])

    def test_a_deadline_outside_the_interval_does_not(self):
        out = self.issue(deadline_at=iso_z(self.now + timedelta(hours=30)))
        self.assertEqual(out["disposition"], "ELIGIBLE_FOR_REVIEW")

    def test_a_synthetic_population_claims_no_real_world_interval(self):
        self.calibrate(population="SYNTHETIC_ONLY", field_validation_ref=None,
                       model_version="MODEL-2")
        out = self.issue(model_version="MODEL-2")
        self.assertEqual(out["disposition"], "ABSTAIN")
        self.assertEqual(out["reasons"], ["FIELD_VALIDATION_MISSING"])
        self.assertIsNone(out["interval"])
        self.assertEqual(out["calibration_population"], "SYNTHETIC_ONLY")

    def test_a_missing_reference_abstains_rather_than_guesses(self):
        out = self.issue(study_id="PST-NOT-A-STUDY")
        self.assertEqual(out["disposition"], "ABSTAIN")
        self.assertEqual(out["reasons"], ["REFERENCE_UNAVAILABLE"])

    def test_a_hold_outranks_the_advisory(self):
        out = self.issue(batch_id=self.held_batch)
        self.assertEqual(out["disposition"], "HOLD")
        self.assertIn("RULE_OR_HOLD_PRECEDENCE", out["reasons"])
        self.assertTrue(out["holds"])

    def test_no_advisory_can_issue_an_authorization(self):
        for kwargs in ({}, {"profile_revision": "SITE-9-R1"},
                       {"evidence_snapshot": ""}):
            with self.subTest(**kwargs):
                self.assertFalse(self.issue(**kwargs)["can_issue_authorization"])

    def test_go_is_a_task_a_person_does_and_not_a_permission(self):
        self.assertEqual(self.issue()["next_task"], "REQUEST_HUMAN_REVIEW")
        self.assertEqual(self.issue(batch_id=self.held_batch)["next_task"],
                         "FOLLOW_INSTRUCTION")
        self.assertEqual(self.issue(profile_revision="SITE-9-R1")["next_task"],
                         "REQUEST_HUMAN_ESTIMATE")

    def test_the_advisory_carries_its_checks(self):
        out = self.issue()
        names = [check["name"] for check in out["checks"]]
        self.assertIn("a_withheld_interval_names_a_reason", names)
        self.assertIn("no_advisory_can_issue_an_authorization", names)
        self.assertIn("the_advisory_names_its_quantities", names)
        self.assertIn("a_go_is_a_review_task_and_not_a_permission", names)

    def test_advisories_are_listed_per_case(self):
        self.issue()
        self.issue(profile_revision="SITE-9-R1")
        listed = ps.advisories(self.store, self.admin, self.batch)
        self.assertEqual(len(listed), 2)
        self.assertEqual({item["disposition"] for item in listed},
                         {"ELIGIBLE_FOR_REVIEW", "ABSTAIN"})


class TestTheLayerCannotChangeAuthority(Pr48Case):
    """The structural half of A12: the layer cannot move an authority row.

    Two independent checks: the module's import list, and the row counts of every
    authority table before and after a full set of advisories.
    """

    def test_the_module_imports_no_status_writing_module(self):
        source = Path(ps.__file__).read_text()
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[-1])
            elif isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[-1] for alias in node.names)
        forbidden = {"authority", "status", "submissions", "signing",
                     "decision_record", "escalation", "decisions"}
        self.assertEqual(imported & forbidden, set(),
                         "the planning layer must not import a module that can "
                         "write an authority status")

    def test_no_advisory_moves_an_authority_row(self):
        self.enable()
        before = ps._authority_counts(self.store)
        for kwargs in ({}, {"profile_revision": "SITE-9-R1"},
                       {"evidence_snapshot": ""},
                       {"deadline_at": iso_z(self.now + timedelta(hours=8))},
                       {"batch_id": self.held_batch}):
            self.issue(**kwargs)
        after = ps._authority_counts(self.store)
        self.assertEqual(before, after)
        self.assertGreater(len(before), 3)
        self.assertGreater(self.store.q1(
            "SELECT COUNT(*) AS n FROM planning_advisories")["n"], 0)


class TestPromotionAndThePacket(Pr48Case):
    def test_the_packet_is_what_the_board_sees(self):
        self.evaluate()
        error = self.assertRefused("PACKET_INCOMPLETE", self.promote,
                                   intended_use="")
        self.assertEqual(error.extra["missing"], ["intended_use"])

    def test_promotion_needs_an_independent_reviewer(self):
        self.evaluate()
        self.assertRefused("REVIEWER_NOT_INDEPENDENT", self.promote,
                           reviewer_person=FARAH)

    def test_promotion_needs_a_passing_evaluation(self):
        self.assertRefused("NO_EVALUATION", self.promote)

    def test_a_held_evaluation_cannot_be_promoted(self):
        self.evaluate(rows=[{**row, "surrogate_hours": row["reference_hours"] + 3}
                            for row in self.rows()])
        self.assertRefused("NO_PASSING_EVALUATION", self.promote)

    def test_a_display_release_needs_field_validation(self):
        self.evaluate()
        self.assertRefused("FIELD_VALIDATION_MISSING", self.promote,
                           state="LIMITED_DISPLAY", field_validation_ref=None,
                           calibration_population="SYNTHETIC_ONLY")
        promoted = self.promote(state="LIMITED_DISPLAY")
        self.assertEqual(promoted["state"], "LIMITED_DISPLAY")

    def test_a_promotion_names_its_dated_withdrawal(self):
        promoted = self.enable()
        self.assertEqual(promoted["withdrawal_within_hours"], 4)
        self.assertIn("Disable the layer", promoted["withdrawal_procedure"])
        names = [check["name"] for check in promoted["checks"]]
        self.assertIn("the_promotion_names_a_dated_withdrawal", names)

    def test_a_display_release_needs_a_named_state(self):
        self.evaluate()
        self.assertRefused("LAYER_STATE_UNKNOWN", self.promote, state="ON")


class TestDisagreement(Pr48Case):
    def setUp(self):
        super().setUp()
        self.enable()
        self.out = self.issue()

    def test_both_views_are_kept(self):
        out = ps.record_disagreement(
            self.store, self.admin, advisory_id=self.out["assessment_id"],
            reviewer_person=MEERA,
            reviewer_reason="The window includes a commissioning delay the "
                            "reference does not model.",
            actual_decision="Reviewer estimated 14 hours and asked for a second "
                            "engineering estimate.")
        self.assertEqual(out["advisory"]["disposition"], "ELIGIBLE_FOR_REVIEW")
        self.assertEqual(out["advisory"]["interval"], [5.0, 11.0])
        self.assertEqual(out["actual_decision"],
                         "Reviewer estimated 14 hours and asked for a second "
                         "engineering estimate.")
        self.assertFalse(out["used_for_training"])

    def test_an_override_is_not_training_truth(self):
        out = ps.record_disagreement(
            self.store, self.admin, advisory_id=self.out["assessment_id"],
            reviewer_person=MEERA, reviewer_reason="Disagreed on the interval.",
            actual_decision="Held the batch and asked for an engineering "
                            "estimate.")
        self.assertFalse(out["used_for_training"])
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS n FROM calibration_sets WHERE "
            "field_validation_ref LIKE '%disagreement%'")["n"], 0)

    def test_a_confirmed_rule_violation_disables_the_display(self):
        out = ps.record_disagreement(
            self.store, self.admin, advisory_id=self.out["assessment_id"],
            reviewer_person=MEERA,
            reviewer_reason="The advisory was used to clear a restriction.",
            actual_decision="Reinstated the restriction.",
            confirmed_rule_violation=True)
        self.assertTrue(out["display_disabled"])
        self.assertEqual(ps.layer_state(self.store)["layer2"]["state"],
                         "DISABLED")
        self.assertRefused("LAYER_DISABLED", self.issue)

    def test_a_reviewer_reason_is_required(self):
        self.assertRefused("REVIEWER_REASON_MISSING", ps.record_disagreement,
                           self.store, self.admin,
                           advisory_id=self.out["assessment_id"],
                           reviewer_person=MEERA, reviewer_reason="",
                           actual_decision="Held.")


class TestReferralAndTheBound(Pr48Case):
    def setUp(self):
        super().setUp()
        self.enable()
        self.out = self.issue(batch_id=self.held_batch)

    def test_a_referral_records_the_instruction_and_its_successor(self):
        out = ps.record_referral(
            self.store, self.admin, advisory_id=self.out["assessment_id"],
            instruction_ref="Udyog order 12/2026 (fictional)",
            required_evidence=["re-run treatability before the next transfer"],
            successor_review_id="REV-47-3",
            deadline_at=iso_z(self.now + timedelta(days=3)))
        self.assertEqual(out["instruction_ref"], "Udyog order 12/2026 (fictional)")
        self.assertEqual(out["successor_review_id"], "REV-47-3")
        self.assertEqual(out["disposition"], "REFER_FOR_TREATMENT_AND_RETEST")
        self.assertEqual(out["required_evidence"],
                         ["re-run treatability before the next transfer"])

    def test_a_referral_without_a_successor_is_refused(self):
        self.assertRefused("SUCCESSOR_REVIEW_MISSING", ps.record_referral,
                           self.store, self.admin,
                           advisory_id=self.out["assessment_id"],
                           instruction_ref="Order (fictional)",
                           required_evidence=["x"], successor_review_id="")

    def test_a_referral_without_an_instruction_is_refused(self):
        self.assertRefused("MISSING_BASIS", ps.record_referral, self.store,
                           self.admin, advisory_id=self.out["assessment_id"],
                           instruction_ref="", required_evidence=["x"],
                           successor_review_id="REV-1")

    def test_the_rare_event_bound_of_the_prd(self):
        bound = ps.rare_event_upper_bound(30)
        self.assertEqual(bound["upper_bound"], 0.095)
        self.assertIn("9.5%", bound["statement"])
        self.assertRefused("INVALID_OBSERVATIONS", ps.rare_event_upper_bound, 0)
        self.assertRefused("BOUND_NEEDS_STATISTICAL_REVIEW",
                           ps.rare_event_upper_bound, 30, 1)
