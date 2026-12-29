"""PR-51 — the §30 release and recovery rehearsal.

§30 asks for six release tests (A08–A13), a set of negatives that span releases,
the severity policy, the final acceptance record and the decision log.  These
tests pin the rehearsal that executes them: what it saw, what it refused, what it
recorded, and what the release gate does with a failure.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest

from app import release_acceptance, release_rehearsal as rehearsal
from app.errors import ApiError
from app.seed import FARAH, KABIR
from tests.support import actor, seeded_store


_CACHE: dict = {}


def shared_rehearsal() -> tuple:
    """Run the rehearsal once and let every class read the same run.

    The rehearsal executes six tests and eight negatives; running it per test class
    would triple the suite's runtime without testing anything new.  A class that
    needs its own run asks for one.
    """
    if "report" not in _CACHE:
        store = seeded_store()
        operator = actor(store, FARAH)
        _CACHE.update(store=store, operator=operator,
                      report=rehearsal.run_rehearsal(store, operator))
    return _CACHE["store"], _CACHE["operator"], _CACHE["report"]


class RehearsalFixture(unittest.TestCase):
    """One rehearsal, read by the assertions rather than one per test."""

    @classmethod
    def setUpClass(cls):
        cls.store, cls.operator, cls.report = shared_rehearsal()

    def drill(self, test_id) -> dict:
        return next(row for row in self.report["tests"] if row["test_id"] == test_id)


class TestTheRehearsal(RehearsalFixture):
    def test_the_six_release_tests_run_in_the_prd_order(self):
        self.assertEqual([row["test_id"] for row in self.report["tests"]],
                         ["A08", "A09", "A10", "A11", "A12", "A13"])
        self.assertEqual(self.report["verdict"], "PASS",
                         [row["failures"] for row in self.report["tests"]])

    def test_each_test_carries_a_promise_a_claim_and_three_artefacts(self):
        for row in self.report["tests"]:
            self.assertTrue(row["promise"], row["test_id"])
            self.assertTrue(row["claim"], row["test_id"])
            refs = row["refs"]
            self.assertEqual(len(set(refs.values())), 3, row["test_id"])
            for kind in ("visible_result_ref", "events_ref", "export_ref"):
                self.assertTrue(refs[kind].startswith("AAR-"), kind)
            self.assertEqual(row["artefacts"]["export"]["verdict"],
                             "VERIFIED_WITHIN_SCOPE")
            self.assertTrue(row["artefacts"]["export"]["agrees"])
            self.assertGreater(row["artefacts"]["export"]["text_bytes"], 0)
            self.assertTrue(row["observed_events"], row["test_id"])

    def test_each_test_runs_in_its_own_clean_store(self):
        # A12 disables the research layer and A11 closes an incident; neither may
        # be visible to the test that follows, so the environment is per test.
        self.assertIn("clean in-memory store", self.report["environment"])
        names = [row["test_id"] for row in self.report["tests"]]
        self.assertNotIn("A06", names)  # §29's flows are not re-run here

    def test_the_gate_is_ready_and_says_why(self):
        gate = self.report["gate"]
        self.assertEqual(gate["verdict"], "READY")
        self.assertEqual(gate["severity_zero"], [])
        self.assertEqual(gate["severity_one"], [])
        self.assertIn("no severity", gate["reason"])
        # The policy itself is in the report, because a verdict without the rule it
        # applied is an opinion.
        self.assertFalse(gate["policy"]["0"]["waivable"])
        self.assertTrue(gate["policy"]["1"]["waivable"])

    def test_the_decision_log_is_surfaced_with_defaults_and_reopen_triggers(self):
        self.assertEqual([item["id"] for item in self.report["decisions"]],
                         ["ADR-01", "ADR-02", "ADR-03", "ADR-04", "ADR-05",
                          "ADR-06"])
        for item in self.report["decisions"]:
            self.assertTrue(item["default"])
            self.assertTrue(item["reopen_when"])
            self.assertEqual(item["state"], "DEFAULT_HELD")

    def test_research_tests_gate_their_own_release_not_the_pilot(self):
        research = self.report["gate"]["research"]
        self.assertEqual(sorted(research), ["A12", "A13"])
        for item in research.values():
            self.assertEqual(item["verdict"], "PASS")
            self.assertIn("own research release", item["gate"])
            self.assertIn("outside the pilot requirement set", item["note"])


class TestOfflineVerification(RehearsalFixture):
    """A08: incomplete, failed, untrusted and historical are four answers."""

    def facts(self):
        return self.drill("A08")["facts"]

    def test_the_clean_package_verifies_or_the_other_cases_prove_nothing(self):
        self.assertEqual(self.facts()["cases"]["clean"]["observed"],
                         "VERIFIED_WITHIN_SCOPE")

    def test_a_removed_file_is_incomplete_and_an_altered_byte_is_failed(self):
        cases = self.facts()["cases"]
        self.assertEqual(cases["file_removed"]["observed"], "INCOMPLETE")
        self.assertIn("MISSING_REQUIRED_FILE", cases["file_removed"]["codes"])
        self.assertEqual(cases["byte_altered"]["observed"], "FAILED_INTEGRITY")
        self.assertIn("DIGEST_MISMATCH", cases["byte_altered"]["codes"])

    def test_a_substituted_trust_source_is_untrusted_and_not_a_digest_failure(self):
        case = self.facts()["cases"]["trust_source_substituted"]
        self.assertEqual(case["observed"], "INDETERMINATE_TRUST")
        self.assertIn("TIMESTAMP_TRUST_CHAIN_MISSING", case["codes"])
        self.assertNotIn("DIGEST_MISMATCH", case["codes"])

    def test_a_trust_source_without_the_signer_is_its_own_answer(self):
        case = self.facts()["cases"]["signer_not_in_trust_source"]
        self.assertEqual(case["observed"], "INDETERMINATE_TRUST")
        self.assertIn("SIGNER_ROOT_NOT_TRUSTED", case["codes"])

    def test_an_intact_prefix_is_never_represented_as_the_latest_state(self):
        cases = self.facts()["cases"]
        for name in ("older_snapshot_against_newer_witness",
                     "older_snapshot_against_newer_head"):
            self.assertEqual(cases[name]["observed"], "HISTORICAL_ONLY", name)
            self.assertTrue(cases[name]["matches"])

    def test_every_case_matches_its_expectation(self):
        for name, case in self.facts()["cases"].items():
            self.assertTrue(case["matches"], name)
            self.assertEqual(case["expected"], case["observed"], name)


class TestHoldsAndDisclosure(RehearsalFixture):
    """A09: one release does not release the other, and a derivative is clean."""

    def facts(self):
        return self.drill("A09")["facts"]

    def test_the_remaining_hold_survives_the_release_and_both_instructions(self):
        holds = self.facts()["holds"]
        self.assertIn(holds["remaining_hold"], holds["after"])
        self.assertIn(holds["remaining_hold"], holds["after_termination"])
        self.assertNotIn(holds["released"], holds["after"])

    def test_a_release_needs_a_documented_basis(self):
        probe = self.facts()["release_without_basis"]
        self.assertTrue(probe["refused"])
        self.assertEqual(probe["code"], "MISSING_BASIS")

    def test_deletion_and_payer_termination_are_both_retained(self):
        for name in ("deletion", "termination"):
            self.assertEqual(self.facts()[name]["outcome"], "RETAINED", name)

    def test_authorised_retrieval_still_succeeds(self):
        retrieval = self.facts()["retrieval"]
        self.assertTrue(retrieval["retrievable"])
        self.assertIn("EVIDENCE_ORIGINALS", retrieval["records"])

    def test_the_derivative_has_no_restricted_field_and_no_hidden_metadata(self):
        derivative = self.facts()["derivative"]
        self.assertEqual(derivative["profile"], "REDACTED")
        self.assertTrue(derivative["withheld_marker"])
        self.assertEqual(derivative["contact_values_leaked"], [])
        self.assertGreater(derivative["contact_values_in_original"], 0)
        self.assertTrue(derivative["hidden_metadata_withheld"])

    def test_nothing_leaves_before_the_review_is_decided(self):
        probe = self.facts()["derivative_before_approval"]
        self.assertTrue(probe["refused"])
        self.assertEqual(probe["code"], "DISCLOSURE_NOT_APPROVED")


class TestRecoveryAndLoad(RehearsalFixture):
    """A10: a lost stop blocks reopening; the load run states its targets."""

    def facts(self):
        return self.drill("A10")["facts"]

    def test_a_lost_stop_blocks_the_copy_and_names_the_reason(self):
        lost = self.facts()["recovery"]["lost_stop"]
        self.assertEqual(lost["verdict"], "BLOCKED")
        self.assertEqual(lost["blocking_reasons"], ["COMMITTED_STOP_MISSING"])
        self.assertFalse(lost["reopen_allowed"])
        self.assertTrue(lost["reconciliation_ran"])

    def test_reopening_a_blocked_copy_is_refused(self):
        probe = self.facts()["recovery"]["lost_stop"]["reopen_refused"]
        self.assertTrue(probe["refused"])
        self.assertEqual(probe["code"], "RECOVERY_NOT_RECONCILED")

    def test_the_independent_heads_are_compared(self):
        behind = self.facts()["recovery"]["behind_receipts"]
        self.assertGreater(behind["behind_by"], 0)
        self.assertGreaterEqual(behind["head_gap"], 0)
        self.assertIn(behind["verdict"], {"RECONCILED", "BLOCKED"})

    def test_the_documented_recovery_targets_are_in_the_record(self):
        targets = self.facts()["recovery"]["targets"]
        self.assertEqual(targets["rto_hours"], 4)
        self.assertEqual(targets["max_loss_minutes"], 5)
        self.assertTrue(targets["missing_stop_blocks_reopening"])

    def test_the_load_run_closes_with_targets_not_an_unqualified_pass(self):
        load = self.facts()["load"]
        self.assertEqual(load["status"], "closed")
        self.assertIn(load["verdict"], {"PASS", "FAIL", "INSUFFICIENT_DATA"})
        self.assertTrue(load["targets"])
        self.assertIn("read_p95_ms", load["targets"])
        self.assertGreater(load["sample_size"], 0)


class TestAccessibilityAndOperations(RehearsalFixture):
    """A11: the stop without a mouse, and the failure that reaches a person."""

    def facts(self):
        return self.drill("A11")["facts"]

    def test_the_audit_passes_on_the_rendered_pages(self):
        audit = self.facts()["accessibility"]
        self.assertTrue(audit["passed"])
        self.assertEqual(audit["failures"], 0)
        self.assertEqual(audit["checks_passed"], audit["checks"])
        self.assertFalse(audit["zoom_hides_decision_text"])

    def test_the_stop_is_reachable_by_keyboard_and_named(self):
        keyboard = self.facts()["accessibility"]["keyboard"]
        self.assertTrue(keyboard["skip_link"])
        self.assertTrue(keyboard["stop_route_named"])
        self.assertGreaterEqual(keyboard["labelled_controls"], keyboard["controls"])

    def test_the_direct_contact_route_resolves_to_a_staffed_person(self):
        route = self.facts()["contact_route"]
        self.assertTrue(route["staffed_now"])
        self.assertTrue(route["attested"])
        self.assertTrue(route["contact_ref"])

    def test_the_drill_alerts_both_groups_once_each(self):
        drill = self.facts()["drill"]
        self.assertEqual(drill["alert_state"], "ALERTED")
        self.assertEqual(drill["alert_groups"], ["duty_engineer", "utility_owner"])
        self.assertEqual(drill["required_recipients"], 2)
        self.assertTrue(drill["all_dispatched"])

    def test_the_failure_is_actionable_and_not_an_ambiguous_positive(self):
        drill = self.facts()["drill"]
        self.assertTrue(drill["reliance_blocked"])
        refusal = drill["refusal"]
        self.assertEqual(refusal["code"], "DEPENDENCY_UNAVAILABLE")
        self.assertEqual(refusal["checks"], ["current_status"])
        self.assertIn("CONTACT_THE_STAFFED_GROUP", refusal["next_actions"])
        self.assertTrue(refusal["incident_ids"])
        self.assertTrue(drill["reads_still_available"])

    def test_acknowledgement_is_a_person_and_closure_restores_reliance(self):
        drill = self.facts()["drill"]
        self.assertEqual(drill["acknowledged"], 2)
        self.assertTrue(drill["reliance_restored"])


class TestResearchLayers(RehearsalFixture):
    """A12 and A13: the research half abstains, and cannot touch the operative one."""

    def test_the_four_unsupported_cases_abstain_with_named_reasons(self):
        abstentions = self.drill("A12")["facts"]["abstentions"]
        self.assertEqual(sorted(abstentions),
                         ["deadline_case", "missing_evidence", "new_site",
                          "stale_case"])
        for name, item in abstentions.items():
            self.assertEqual(item["disposition"], "ABSTAIN", name)
            self.assertTrue(item["reasons"], name)
        self.assertEqual(abstentions["new_site"]["reasons"], ["UNSUPPORTED_PROFILE"])
        self.assertEqual(abstentions["stale_case"]["reasons"], ["CALIBRATION_STALE"])
        self.assertEqual(abstentions["deadline_case"]["reasons"],
                         ["DEADLINE_INSIDE_INTERVAL"])

    def test_no_command_can_change_authority_status(self):
        facts = self.drill("A12")["facts"]
        self.assertEqual(facts["authority_counts"]["before"],
                         facts["authority_counts"]["after"])
        self.assertTrue(all(value is False
                            for value in facts["can_issue_authorization"].values()))

    def test_a_disabled_layer_produces_nothing(self):
        facts = self.drill("A12")["facts"]
        self.assertEqual(facts["layers"], {"layer2": "DISABLED",
                                           "layer3": "DISABLED"})
        self.assertTrue(facts["disabled_layer_probe"]["refused"])
        self.assertEqual(facts["disabled_layer_probe"]["code"], "LAYER_DISABLED")

    def test_the_advisory_keeps_one_active_version_and_preserves_the_correction(self):
        facts = self.drill("A13")["facts"]
        self.assertGreaterEqual(facts["one_active_version"]["version"], 2)
        self.assertTrue(facts["correction_preserved"]["predecessor_notice_id"])
        self.assertEqual(facts["correction_preserved"]["predecessor_version"], 1)

    def test_the_feed_claims_no_source_and_hides_no_negative_lead_time(self):
        facts = self.drill("A13")["facts"]
        self.assertFalse(facts["feed"]["affects_current_status"])
        self.assertTrue(facts["feed"]["stale_text"])
        self.assertFalse(facts["lead_time_hours"]["hidden"])
        self.assertIn(-8.0, facts["lead_time_hours"]["values"])
        self.assertEqual(facts["lead_time_hours"]["negative_count"], 1)

    def test_the_advisory_cannot_change_a_hold(self):
        facts = self.drill("A13")["facts"]
        self.assertEqual(facts["holds_before"], facts["holds_after"])


class TestSpanningNegatives(RehearsalFixture):
    """The negatives §30 lists between the tests, each with its severity."""

    def checks(self):
        return {row["key"]: row for row in self.report["negatives"]["checks"]}

    def test_every_named_negative_is_executed_with_its_severity(self):
        self.assertTrue(self.report["negatives"]["passed"])
        self.assertEqual(sorted(self.checks()), sorted(
            rehearsal.NEGATIVE_INDEX))
        self.assertEqual(len(self.checks()), 8)
        for key, row in self.checks().items():
            self.assertTrue(row["ok"], (key, row["detail"]))
            self.assertIn(row["severity"], (0, 1), key)
            self.assertTrue(row["promise"], key)

    def test_a_local_time_that_happens_twice_is_refused(self):
        row = self.checks()["daylight_saving_ambiguity"]
        self.assertIn("refused", row["detail"])
        self.assertEqual(row["severity"], 1)

    def test_back_to_back_windows_leave_no_untaken_instant(self):
        row = self.checks()["adjacent_intervals"]
        self.assertEqual(row["severity"], 0)
        self.assertEqual(row["observed"]["left"] in row["observed"]["at_handover"],
                         False)

    def test_a_revoked_invitation_is_not_an_identity(self):
        self.assertEqual(self.checks()["revoked_identity"]["observed"],
                         "INVITE_INVALID")

    def test_an_untrusted_clock_is_not_a_verified_status(self):
        observed = self.checks()["untrusted_clock"]["observed"]
        self.assertIn("CLOCK_UNCERTAIN", observed["codes"])
        self.assertNotEqual(observed["status"], "VERIFIED_CURRENT")

    def test_a_download_rechecks_entitlement_and_a_retry_is_not_a_reopening(self):
        download = self.checks()["download_rechecks_entitlement"]
        self.assertIn(download["observed"], {"AUDIENCE_EXCLUDED",
                                             "ENTITLEMENT_LAPSED"})
        retry = self.checks()["provider_retry_after_closure"]
        self.assertEqual(retry["observed"]["status"], "account_closed")
        self.assertEqual(retry["observed"]["receipts"], 2)

    def test_a_verifier_outside_the_retention_horizon_is_refused(self):
        self.assertEqual(self.checks()["receipt_outside_the_agreed_period"]
                         ["observed"], "VERIFIER_OUTLIVED_BY_RETENTION")

    def test_a_waiver_cannot_cover_a_different_obligation(self):
        row = self.checks()["waiver_of_one_item_is_not_another"]
        self.assertEqual(row["observed"]["A08"], "WAIVER_NOT_PERMITTED")
        self.assertEqual(row["observed"]["A04"], ["A04"])
        self.assertEqual(row["severity"], 0)


class TestTheReleaseGate(unittest.TestCase):
    """The gate is a policy applied to findings, not a summary of them."""

    def test_a_severity_zero_failure_holds_the_release(self):
        results = [{"test_id": "A08", "verdict": "FAIL", "claim": "c",
                    "failures": ["an altered byte verified green"]}]
        gate = release_rehearsal_gate(results, {"checks": [], "passed": True})
        self.assertEqual(gate["verdict"], "HOLD")
        self.assertEqual(gate["severity_zero"][0]["failure_class"],
                         "UNRECOVERABLE_EVIDENCE")
        self.assertIn("isolate the affected path", gate["reason"])

    def test_a_severity_one_failure_resolves_before_expansion(self):
        results = [{"test_id": "A10", "verdict": "FAIL", "claim": "c",
                    "failures": ["the load run did not close"]}]
        gate = release_rehearsal_gate(results, {"checks": [], "passed": True})
        self.assertEqual(gate["verdict"], "EXPAND_AFTER_FIXES")
        self.assertEqual(gate["severity_one"][0]["severity"], 1)

    def test_a_failing_research_test_keeps_the_layer_disabled(self):
        results = [{"test_id": "A12", "verdict": "FAIL", "claim": "c",
                    "failures": ["the layer did not abstain"]}]
        gate = release_rehearsal_gate(results, {"checks": [], "passed": True})
        self.assertEqual(gate["research"]["A12"]["verdict"], "FAIL")
        self.assertIn("stays disabled", gate["research"]["A12"]["gate"])

    def test_a_failed_negative_is_a_finding_with_its_own_severity(self):
        negatives = {"passed": False, "checks": [
            {**row, "ok": False} for row in [
                {"key": "adjacent_intervals", "ok": False, "detail": "d",
                 "severity": 0, "promise": "p"}]]}
        gate = release_rehearsal_gate([], negatives)
        self.assertEqual(gate["verdict"], "HOLD")
        self.assertEqual(gate["findings"][0]["test_id"], "NEG:adjacent_intervals")


def release_rehearsal_gate(results, negatives):
    return rehearsal.release_gate(results, negatives)


class TestRecordingTheRehearsal(RehearsalFixture):
    def test_the_pilot_tests_are_recorded_and_the_research_gates_are_not(self):
        recorded = rehearsal.record_rehearsal(
            self.store, self.report["run_id"], release_ref="REL-PR51-A",
            actor=self.operator, approved_by_person="PER-MEERA-DEMO")
        by_id = {row["test_id"]: row for row in recorded}
        for test_id in ("A08", "A09", "A10", "A11"):
            self.assertEqual(by_id[test_id]["result"], "PASS")
            self.assertTrue(by_id[test_id]["test_record_id"].startswith("ATR-"))
        for test_id in ("A12", "A13"):
            self.assertEqual(by_id[test_id]["result"], "NOT_APPLIED")
            self.assertIn("outside the pilot acceptance record",
                          by_id[test_id]["reason"])
        runs = release_acceptance.tests(self.store, self.operator, "REL-PR51-A")
        self.assertEqual(runs["standing"]["A08"]["result"], "PASS")

    def test_a_failing_rehearsal_records_a_failure_with_its_defect(self):
        original = rehearsal._FUNCS["A08"]

        def broken(*args, **kwargs):
            info = original(*args, **kwargs)
            info = dict(info, verdict="FAIL", failures=["the byte was not noticed"])
            return info

        rehearsal._FUNCS["A08"] = broken
        try:
            report = rehearsal.run_rehearsal(self.store, self.operator,
                                             tests=["A08"],
                                             include_negatives=False)
        finally:
            rehearsal._FUNCS["A08"] = original
        self.assertEqual(report["verdict"], "FAIL")
        self.assertEqual(report["gate"]["verdict"], "HOLD")
        recorded = rehearsal.record_rehearsal(
            self.store, report["run_id"], release_ref="REL-PR51-B",
            actor=self.operator)
        self.assertEqual(recorded[0]["result"], "FAIL")
        state = release_acceptance.acceptance_state(self.store, self.operator,
                                                    "REL-PR51-B")
        self.assertFalse(state["ready"])

    def test_the_release_block_shows_the_traceability_table(self):
        release = rehearsal.release_block(self.store, self.operator, "REL-PR51-A")
        self.assertIn("rows", release)
        self.assertTrue(release["rows"])
        self.assertEqual({row["test"] for row in release["research"]},
                         {"A12", "A13"})
        self.assertFalse(release["ready"])  # only four of the tests are recorded


class TestCoexistenceWithTheSection29Suite(unittest.TestCase):
    """Both suites keep runs in `acceptance_runs`; neither may read the other's."""

    def test_a_rehearsal_does_not_become_the_last_section29_run(self):
        from app import acceptance_suite
        store = seeded_store()
        operator = actor(store, FARAH)
        with store.tx() as conn:
            conn.execute(
                "INSERT INTO acceptance_runs(id,fixture,environment,second_org_id,"
                "second_project_id,started_at,finished_at,paths_json,verdict,"
                "report_json,performed_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ("RUN-S29-STUB", acceptance_suite.FIXTURE, "stub", None, None,
                 "2026-12-01T00:00:00Z", "2026-12-01T00:05:00Z", "[]", "PASS",
                 json.dumps({"paths": [], "paths_verdict": "PASS"}), FARAH,
                 "2026-12-01T00:00:00Z"))
        rehearsal.run_rehearsal(store, operator, tests=["A08"],
                                include_negatives=False)
        report = acceptance_suite.run_report(store)
        self.assertEqual(report["run_id"], "RUN-S29-STUB")
        self.assertEqual(rehearsal.rehearsal_report(store)["tests"][0]["test_id"],
                         "A08")


class TestTheCommandLine(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="bp-pr51-cli-")
        self.db = os.path.join(self.directory, "pilot.db")

    def tearDown(self):
        for name in os.listdir(self.directory):
            os.remove(os.path.join(self.directory, name))
        os.rmdir(self.directory)

    def _cli(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rehearsal._cli(argv + ["--db", self.db])
        return code, out.getvalue()

    def test_a_run_prints_the_six_tests_the_negatives_and_the_log(self):
        code, text = self._cli(["run", "--tests", "A08,A09", "--no-negatives"])
        self.assertEqual(code, 0, text)
        self.assertIn("verdict PASS", text)
        self.assertIn("A08", text)
        self.assertIn("A09", text)
        self.assertIn("ADR-06", text)

    def test_the_report_reads_the_run_back(self):
        code, _ = self._cli(["run", "--tests", "A08", "--no-negatives"])
        self.assertEqual(code, 0)
        code, text = self._cli(["report"])
        self.assertEqual(code, 0, text)
        self.assertIn("A08", text)
        self.assertIn("gate READY", text)

    def test_reporting_before_a_run_is_refused_in_words(self):
        code, text = self._cli(["report"])
        self.assertEqual(code, 2)
        self.assertIn("REHEARSAL_NOT_FOUND", text)

    def test_recording_without_a_release_is_refused(self):
        code, text = self._cli(["run", "--tests", "A08", "--no-negatives",
                                "--record"])
        self.assertEqual(code, 2)
        self.assertIn("RELEASE_REQUIRED", text)

    def test_json_output_is_the_whole_run(self):
        code, text = self._cli(["run", "--tests", "A08", "--no-negatives",
                                "--json"])
        self.assertEqual(code, 0)
        report = json.loads(text)
        self.assertEqual(report["tests"][0]["test_id"], "A08")
        self.assertIn("gate", report)


class TestRefusals(unittest.TestCase):
    def test_an_unknown_test_is_refused_with_the_list(self):
        store = seeded_store()
        operator = actor(store, FARAH)
        with self.assertRaises(ApiError) as ctx:
            rehearsal.run_rehearsal(store, operator, tests=["A99"])
        self.assertEqual(ctx.exception.code, "TEST_UNKNOWN")
        self.assertIn("A08", ctx.exception.extra["available"])

    def test_a_recorded_test_needs_an_actor_who_may_record_it(self):
        store = seeded_store()
        operator = actor(store, FARAH)
        report = rehearsal.run_rehearsal(store, operator, tests=["A08"],
                                         include_negatives=False)
        records_officer = actor(store, KABIR)
        with self.assertRaises(ApiError) as ctx:
            rehearsal.record_rehearsal(store, report["run_id"],
                                       release_ref="REL-PR51-C",
                                       actor=records_officer)
        self.assertEqual(ctx.exception.status, 403)
