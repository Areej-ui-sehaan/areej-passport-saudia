"""PR-47: the release acceptance record, its tests, waivers and traceability.

The domain decides what an acceptance test is (§29), what a waiver may cover
(§31), and what the record must carry before both organisations can sign it. These
tests hold each of those to something that can fail.
"""
import unittest

from datetime import timedelta

from app import decision_record as dr, policies, release_acceptance as ra
from app.errors import ApiError
from app.seed import ASHA, FARAH, KABIR, MEERA, NIKHIL, UTIL_ORG
from app.util import iso_z, now_dt
from tests.support import (actor, project_id, seeded_store, sign_release,
                           signed_release)

POLICY_KEY = "IN-MH-TTC-DEMO:COMMISSIONING"


def future(days=30):
    return iso_z(now_dt() + timedelta(days=days))


class Pr47Case(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        # Every timestamp in a test is relative to this moment, so a slow suite
        # cannot make a "later" trigger land before the signatures it stales.
        self.base = now_dt()
        self.release = signed_release(self.store)
        self.admin = actor(self.store, FARAH)
        self.pid = project_id(self.store)
        self.policy_id = self.store.q1(
            "SELECT id FROM policy_versions WHERE status='active'")["id"]

    def at(self, seconds):
        return iso_z(self.base + timedelta(seconds=seconds))

    # -- fixtures ---------------------------------------------------------
    def run_test(self, test_id="A01", result="PASS", *, performer=None,
                 approved="__default__", performed_at=None, **kw):
        body = dict(
            release_ref=self.release, test_id=test_id, result=result,
            fixture="B-047 and a second isolated organisation (fictional)",
            starting_version="seed at v1",
            expected_outcome=f"{test_id} behaves as the PRD describes",
            observed_outcome=f"{test_id} behaved as described",
            performer_person=(performer or ASHA),
            visible_result_ref=f"{test_id}-visible (fictional)",
            events_ref=f"{test_id}-events (fictional)",
            export_ref=f"{test_id}-export (fictional)",
            approved_by_person=("" if approved is None else
                                (FARAH if approved == "__default__" else approved)),
            performed_at=performed_at or self.at(60))
        body.update(kw)
        return ra.record_test(self.store, self.admin, **body)

    def record_all(self, *, failing=(), performed_at=None):
        runs = {}
        for index, test_id in enumerate(ra.TEST_ORDER):
            if test_id in failing:
                runs[test_id] = self.run_test(
                    test_id, "FAIL", defect=f"{test_id} failed on the fixture.",
                    performed_at=performed_at or self.at(100 + index))
            else:
                runs[test_id] = self.run_test(test_id,
                                          performed_at=performed_at or
                                          self.at(100 + index))
        return runs

    def sign(self, **kw):
        body = dict(
            release_ref=self.release,
            build_identifier="batch-passport 0.47.0 (fictional)",
            policy_version_id=self.policy_id, jurisdiction="IN-MH",
            approvers=[{"person_id": MEERA, "role": "utility_decision_officer"},
                       {"person_id": NIKHIL, "role": "contractor_signatory"}],
            fallback_plan="Return to the approved paper route.",
            next_review_at=future(30))
        body.update(kw)
        return ra.record_acceptance(self.store, self.admin, **body)

    def assertRefused(self, code, fn, *args, **kwargs):
        with self.assertRaises(ApiError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code,
                         caught.exception.body("test"))
        return caught.exception


class TestTheTraceabilityMatrix(Pr47Case):
    def test_the_matrix_covers_every_requirement_row_once(self):
        trace = ra.traceability(self.store, self.admin, self.release)
        rows = [row for row in trace["rows"]]
        covered = [row for capability in rows for row in capability["requirements"]]
        self.assertEqual(len(covered), 40)
        self.assertEqual(sorted(covered), [f"PR-{n:02d}" for n in range(1, 41)])
        self.assertTrue(trace["complete"], trace["checks"])

    def test_every_acceptance_test_belongs_to_a_capability(self):
        trace = ra.traceability(self.store, self.admin, self.release)
        placed = [test for row in trace["rows"] for test in row["tests"]]
        self.assertEqual(sorted(placed), sorted(ra.TEST_ORDER))
        self.assertEqual(len(placed), 19)

    def test_the_research_layers_are_outside_the_pilot(self):
        trace = ra.traceability(self.store, self.admin, self.release)
        self.assertEqual({row["test"] for row in trace["research"]},
                         {"A12", "A13"})
        self.assertTrue(all(row["required"] is False for row in trace["research"]))
        self.assertNotIn("A12", ra.TEST_ORDER)
        self.assertNotIn("A13", ra.TEST_ORDER)

    def test_a_capability_row_holds_until_its_tests_pass(self):
        trace = ra.traceability(self.store, self.admin, self.release)
        row = trace["rows"][0]
        self.assertEqual(row["verdict"], "HOLD")
        self.assertEqual(sorted(row["missing"]), sorted(row["tests"]))
        self.run_test(row["tests"][0])
        after = ra.traceability(self.store, self.admin, self.release)["rows"][0]
        self.assertIn(row["tests"][0], after["passing"])
        self.assertNotIn(row["tests"][0], after["missing"])

    def test_a_capability_row_shows_a_waived_failure_as_waived(self):
        self.run_test("A10", "FAIL", defect="Restore reopened the case early.")
        ra.grant_waiver(self.store, self.admin, release_ref=self.release,
                        test_id="A10",
                        noncritical_reason="Documented miss with a staffed "
                                           "fallback.",
                        compensating_control="Manual reconciliation before "
                                             "reopening.",
                        accountable_person=KABIR, expires_at=future(7))
        row = next(row for row in ra.traceability(
            self.store, self.admin, self.release)["rows"]
            if "A10" in row["tests"])
        self.assertEqual(row["waived"], ["A10"])
        self.assertEqual(row["blocked"], [])


class TestATestRecord(Pr47Case):
    def test_a_pass_needs_the_three_artefacts_that_agree(self):
        error = self.assertRefused(
            "TEST_EVIDENCE_INCOMPLETE", self.run_test, export_ref="")
        self.assertEqual(error.extra["missing"], ["export_ref"])

    def test_the_three_artefacts_are_three_different_records(self):
        self.assertRefused("TEST_EVIDENCE_NOT_INDEPENDENT", self.run_test,
                           events_ref="A01-visible (fictional)")

    def test_a_failure_names_its_defect(self):
        self.assertRefused("DEFECT_NOT_NAMED", self.run_test, "A06", "FAIL")

    def test_an_incomplete_test_says_why_it_stopped(self):
        self.assertRefused("INCOMPLETION_NOT_NAMED", self.run_test, "A06",
                           "INCOMPLETE")

    def test_the_performer_cannot_approve_their_own_test(self):
        self.assertRefused("TEST_APPROVED_BY_ITS_PERFORMER", self.run_test,
                           "A02", approved=ASHA)

    def test_a_pass_without_an_approver_is_not_a_pass(self):
        self.assertRefused("TEST_APPROVER_MISSING", self.run_test, "A02",
                           approved="")

    def test_a_test_the_prd_does_not_have_is_refused(self):
        self.assertRefused("TEST_UNKNOWN", self.run_test, "A99")

    def test_a_research_acceptance_is_not_part_of_this_release(self):
        error = self.assertRefused("TEST_UNKNOWN", self.run_test, "A12")
        self.assertNotIn("A12", error.extra["allowed"])

    def test_a_result_must_be_a_result(self):
        self.assertRefused("TEST_RESULT_UNKNOWN", self.run_test, "A01", "PASSED")

    def test_a_retest_retests_the_same_test(self):
        run = self.run_test("A06", "FAIL", defect="A stale positive view survived.")
        self.assertRefused("RETEST_MISMATCH", self.run_test, "A07",
                           retest_of=run["test_record_id"])
        self.assertRefused("RETEST_UNKNOWN", self.run_test, "A06",
                           retest_of="ATR-NOT-A-RECORD")

    def test_a_pass_cannot_be_retested(self):
        run = self.run_test("A05")
        self.assertRefused("RETEST_OF_A_PASS", self.run_test, "A05",
                           retest_of=run["test_record_id"])

    def test_a_failed_test_stays_visible_after_its_retest(self):
        failed = self.run_test("A06", "FAIL", defect="A stale positive view survived "
                           "the stop on one screen.")
        self.run_test("A06", retest_of=failed["test_record_id"],
                  observed_outcome="Every screen shows the hold after the next "
                                   "refresh.")
        runs = ra.tests(self.store, self.admin, self.release)
        history = [run for run in runs["runs"] if run["test_id"] == "A06"]
        self.assertEqual([run["result"] for run in history], ["FAIL", "PASS"])
        self.assertEqual(runs["standing"]["A06"]["result"], "PASS")
        self.assertIn("A06", runs["failing"])

    def test_recording_a_test_needs_the_assessment_grant(self):
        preparer = actor(self.store, ASHA)
        self.assertRefused("OUT_OF_SCOPE", ra.record_test, self.store, preparer,
                           release_ref=self.release, test_id="A01",
                           result="PASS", fixture="B-047 (fictional)",
                           expected_outcome="a", observed_outcome="b",
                           performer_person=ASHA,
                           visible_result_ref="v", events_ref="e",
                           export_ref="x", approved_by_person=FARAH)


class TestWaivers(Pr47Case):
    def test_a_severity_zero_failure_cannot_be_waived(self):
        for test_id in ("A06", "A09", "A11", "A19", "A21"):
            with self.subTest(test_id=test_id):
                self.run_test(test_id, "FAIL", defect="Observed failure.")
                error = self.assertRefused(
                    "WAIVER_NOT_PERMITTED", ra.grant_waiver, self.store,
                    self.admin, release_ref=self.release, test_id=test_id,
                    noncritical_reason="Cosmetic.", compensating_control="None.",
                    accountable_person=KABIR, expires_at=future(7))
                self.assertIn(error.extra["failure_class"],
                              ra.SEVERITY_ZERO_CLASSES)

    def test_a_low_severity_failure_can_be_waived_with_a_control_an_owner_and_an_end(self):
        self.run_test("A10", "FAIL", defect="The load target was missed.")
        waiver = ra.grant_waiver(
            self.store, self.admin, release_ref=self.release, test_id="A10",
            noncritical_reason="Documented miss; the fallback is staffed.",
            compensating_control="Manual reconciliation before reopening.",
            accountable_person=KABIR, expires_at=future(7))
        self.assertTrue(waiver["active"])
        self.assertEqual(waiver["failure_class"], "RELIABILITY")
        self.assertEqual(waiver["accountable_role"], "records_officer")
        self.assertTrue(waiver["expires_at"])

    def test_a_waiver_without_a_control_is_refused(self):
        self.run_test("A10", "FAIL", defect="The load target was missed.")
        self.assertRefused(
            "WAIVER_INCOMPLETE", ra.grant_waiver, self.store, self.admin,
            release_ref=self.release, test_id="A10",
            noncritical_reason="Documented miss.", compensating_control="",
            accountable_person=KABIR, expires_at=future(7))

    def test_a_waiver_covers_an_observed_failure_not_a_future_one(self):
        self.run_test("A03")
        self.assertRefused(
            "WAIVER_WITHOUT_FAILURE", ra.grant_waiver, self.store, self.admin,
            release_ref=self.release, test_id="A03",
            noncritical_reason="Precautionary.", compensating_control="None.",
            accountable_person=KABIR, expires_at=future(7))

    def test_a_waiver_granted_after_its_expiry_waives_nothing(self):
        self.run_test("A10", "FAIL", defect="The load target was missed.")
        self.assertRefused(
            "WAIVER_ALREADY_EXPIRED", ra.grant_waiver, self.store, self.admin,
            release_ref=self.release, test_id="A10",
            noncritical_reason="Documented miss.", compensating_control="Manual.",
            accountable_person=KABIR,
            expires_at=iso_z(now_dt() - timedelta(days=1)))

    def test_the_owner_of_a_waiver_holds_the_role_they_sign_in(self):
        self.run_test("A10", "FAIL", defect="The load target was missed.")
        self.assertRefused(
            "WAIVER_OWNER_ROLE_UNKNOWN", ra.grant_waiver, self.store, self.admin,
            release_ref=self.release, test_id="A10",
            noncritical_reason="Documented miss.", compensating_control="Manual.",
            accountable_person=KABIR, accountable_role="org_admin",
            expires_at=future(7))

    def test_a_waiver_is_withdrawn_with_a_reason_and_stays_in_the_history(self):
        self.run_test("A10", "FAIL", defect="The load target was missed.")
        waiver = ra.grant_waiver(
            self.store, self.admin, release_ref=self.release, test_id="A10",
            noncritical_reason="Documented miss.", compensating_control="Manual.",
            accountable_person=KABIR, expires_at=future(7))
        ra.withdraw_waiver(self.store, self.admin, release_ref=self.release,
                           waiver_id=waiver["waiver_id"],
                           reason="The fix landed early.")
        self.assertRefused(
            "WAIVER_ALREADY_WITHDRAWN", ra.withdraw_waiver, self.store,
            self.admin, release_ref=self.release,
            waiver_id=waiver["waiver_id"], reason="again")
        live = ra.waivers(self.store, self.admin, self.release)
        self.assertEqual(live["active"], [])
        history = ra.waivers(self.store, self.admin, self.release,
                             include_withdrawn=True)["waivers"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["withdrawn_reason"], "The fix landed early.")


class TestTheAcceptanceRecord(Pr47Case):
    def test_an_unsigned_release_cannot_be_accepted(self):
        bare = seeded_store()
        admin = actor(bare, FARAH)
        with self.assertRaises(ApiError) as caught:
            ra.record_acceptance(
                bare, admin, release_ref="REL-NOBODY",
                build_identifier="batch-passport 0.47.0 (fictional)",
                policy_version_id=bare.q1(
                    "SELECT id FROM policy_versions WHERE status='active'")["id"],
                jurisdiction="IN-MH",
                approvers=[{"person_id": MEERA,
                            "role": "utility_decision_officer"},
                           {"person_id": NIKHIL,
                            "role": "contractor_signatory"}],
                fallback_plan="Paper route.", next_review_at=future(30))
        self.assertEqual(caught.exception.code, "ACCEPTANCE_GATES_UNSATISFIED")
        self.assertEqual(caught.exception.extra["missing_gates"],
                         ["G1", "G2", "G3", "G4", "G5"])

    def test_a_release_with_no_tests_cannot_be_accepted(self):
        error = self.assertRefused("ACCEPTANCE_TESTS_INCOMPLETE", self.sign)
        self.assertEqual(error.extra["missing_tests"], list(ra.TEST_ORDER))

    def test_a_severity_zero_failure_blocks_the_record(self):
        self.record_all(failing=("A06",))
        error = self.assertRefused("ACCEPTANCE_SEVERITY_ZERO_FAILED", self.sign)
        self.assertEqual([entry["test_id"]
                          for entry in error.extra["severity_zero"]], ["A06"])
        self.assertEqual(error.extra["severity_zero"][0]["failure_class"],
                         "LOST_STOP")

    def test_an_unwaived_failure_blocks_the_record(self):
        self.record_all(failing=("A10",))
        error = self.assertRefused("ACCEPTANCE_TESTS_FAILED", self.sign)
        self.assertEqual(error.extra["failing_tests"], ["A10"])

    def test_a_waived_failure_is_accepted_and_becomes_a_known_limitation(self):
        self.record_all(failing=("A10",))
        waiver = ra.grant_waiver(
            self.store, self.admin, release_ref=self.release, test_id="A10",
            noncritical_reason="Documented miss; the fallback is staffed.",
            compensating_control="Manual reconciliation before reopening.",
            accountable_person=KABIR, expires_at=future(7))
        with self.assertRaises(ApiError) as caught:
            self.sign()
        self.assertEqual(caught.exception.code, "LIMITATION_MISSING_FOR_WAIVER")
        self.assertEqual(caught.exception.extra["waived_tests"], ["A10"])
        accepted = self.sign(known_limitations=[{
            "limitation": "Restore from a pre-stop backup can reopen a case.",
            "test_id": "A10", "owner_person": KABIR,
            "review_at": future(14), "source": waiver["waiver_id"]}])
        record = accepted["record"]
        self.assertTrue(record["complete"])
        self.assertEqual(record["known_limitations"][0]["test_id"], "A10")
        self.assertEqual(record["known_limitations"][0]["owner_person"], KABIR)

    def test_a_limitation_without_an_owner_is_refused(self):
        self.record_all()
        self.assertRefused(
            "LIMITATION_UNOWNED", self.sign,
            known_limitations=[{"limitation": "Nobody owns this.",
                                "review_at": future(7)}])

    def test_a_limitation_without_a_review_is_refused(self):
        self.record_all()
        self.assertRefused(
            "LIMITATION_WITHOUT_REVIEW", self.sign,
            known_limitations=[{"limitation": "Unowned date.",
                                "owner_role": "org_admin"}])

    def test_the_evidence_decides_which_refusal_comes_first(self):
        self.record_all(failing=("A06", "A10"))
        # Severity 0 is reported before the unwaived failure: it cannot be waived
        # at all, so it is the one to act on.
        self.assertRefused("ACCEPTANCE_SEVERITY_ZERO_FAILED", self.sign)

    def test_a_release_trigger_makes_the_acceptances_stale(self):
        self.record_all(performed_at=self.at(100))
        dr.record_release_trigger(self.store, self.admin, release_ref=self.release,
                                  trigger="NEW_STATE",
                                  reason="Activating a second state (fictional)",
                                  at=self.base + timedelta(seconds=500))
        # the trigger stales the signatures first: re-sign, then ask again.
        self.assertRefused("ACCEPTANCE_GATES_UNSATISFIED", self.sign)
        sign_release(self.store, self.release,
                     at=self.base + timedelta(seconds=550))
        error = self.assertRefused("ACCEPTANCE_EVIDENCE_STALE", self.sign)
        self.assertEqual(sorted(error.extra["stale_tests"]),
                         sorted(dr.RERUN_ACCEPTANCES))
        self.assertEqual(error.extra["trigger"]["trigger"], "NEW_STATE")

    def test_only_the_acceptances_the_rule_names_go_stale(self):
        self.record_all(performed_at=self.at(100))
        dr.record_release_trigger(self.store, self.admin, release_ref=self.release,
                                  trigger="RELEASE_CHANGE",
                                  reason="A new release (fictional)",
                                  at=self.base + timedelta(seconds=500))
        sign_release(self.store, self.release,
                     at=self.base + timedelta(seconds=550))
        state = ra.acceptance_state(self.store, self.admin, self.release)
        stale = next(check for check in state["checks"]
                     if check["name"] ==
                     "the_test_evidence_postdates_the_last_release_trigger")
        self.assertEqual(sorted(stale["stale_tests"]),
                         sorted(dr.RERUN_ACCEPTANCES))
        self.assertNotIn("A01", stale["stale_tests"])

    def test_re_running_the_named_acceptances_clears_the_staleness(self):
        self.record_all(performed_at=self.at(100))
        dr.record_release_trigger(self.store, self.admin, release_ref=self.release,
                                  trigger="NEW_STATE",
                                  reason="Activating a second state (fictional)",
                                  at=self.base + timedelta(seconds=500))
        sign_release(self.store, self.release,
                     at=self.base + timedelta(seconds=550))
        for index, test_id in enumerate(sorted(dr.RERUN_ACCEPTANCES)):
            self.run_test(test_id, performed_at=self.at(600 + index))
        accepted = self.sign(acceptance_date=self.at(700))
        self.assertTrue(accepted["record"]["complete"])

    def test_a_jurisdiction_this_build_does_not_support_is_refused(self):
        self.record_all()
        error = self.assertRefused("JURISDICTION_UNSUPPORTED", self.sign,
                                   jurisdiction="IN-GJ")
        self.assertEqual(error.extra["supported"], ["IN-MH"])

    def test_the_policy_of_record_has_to_be_active(self):
        self.record_all()
        draft = policies.create_policy_version(
            self.store, self.admin, policy_key=POLICY_KEY, jurisdiction="IN-MH",
            instrument_ref="Commissioning instruction (fictional)",
            change_reason="A draft for the test.",
            rules=[{"rule_code": "K1", "severity": "mandatory",
                    "checklist": "shared",
                    "evaluator_kind": "DECLARATIONS_COMPLETE",
                    "clause_ref": "Clause 7 of the commissioning order "
                                  "(fictional)",
                    "required_evidence": "Operative consent (fictional)",
                    "resolver": "utility_decision_officer",
                    "reason_text": "The declaration set is incomplete.",
                    "test_cases": [{"name": "12 kL opens the case",
                                    "expected_outcome": "satisfied"}]}])
        with self.assertRaises(ApiError) as caught:
            self.sign(policy_version_id=draft["id"])
        self.assertEqual(caught.exception.code, "POLICY_NOT_ACTIVE")

    def test_the_build_identifier_is_not_the_release_ref(self):
        self.record_all()
        self.assertRefused("BUILD_IDENTIFIER_IS_THE_RELEASE", self.sign,
                           build_identifier=self.release)

    def test_the_next_review_is_in_the_future(self):
        self.record_all()
        self.assertRefused("NEXT_REVIEW_IN_THE_PAST", self.sign,
                           next_review_at=iso_z(now_dt() - timedelta(days=1)))

    def test_both_organisations_have_to_sign(self):
        self.record_all()
        # Both roles and both people are real; what is missing is a second party.
        self.store.q1("SELECT 1")
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO memberships(id,person_id,organisation_id,role,"
                "status,created_at) VALUES('MEM-PR47-TEST',?,?,?,'active',?)",
                (KABIR, UTIL_ORG, "contractor_signatory", iso_z(now_dt())))
        error = self.assertRefused(
            "SIGNERS_NOT_TWO_ORGANISATIONS", self.sign,
            approvers=[{"person_id": MEERA, "role": "utility_decision_officer"},
                       {"person_id": KABIR, "role": "contractor_signatory",
                        "organisation_id": UTIL_ORG}])
        self.assertEqual(error.extra["organisations"], [UTIL_ORG])

    def test_one_person_cannot_sign_for_both_organisations(self):
        self.record_all()
        self.assertRefused(
            "SAME_PERSON_CANNOT_HOLD_TWO_ROLES", self.sign,
            approvers=[{"person_id": MEERA, "role": "utility_decision_officer"},
                       {"person_id": MEERA, "role": "contractor_signatory"}])

    def test_the_contractor_signature_is_required(self):
        self.record_all()
        error = self.assertRefused(
            "ACCEPTANCE_SIGNER_MISSING", self.sign,
            approvers=[{"person_id": MEERA, "role": "utility_decision_officer"},
                       {"person_id": FARAH, "role": "utility_decision_officer"}])
        self.assertEqual(error.extra["missing_roles"], ["contractor_signatory"])

    def test_a_role_outside_the_two_signer_roles_is_refused(self):
        self.record_all()
        self.assertRefused(
            "ACCEPTANCE_SIGNER_NOT_ACCOUNTABLE", self.sign,
            approvers=[{"person_id": MEERA, "role": "utility_decision_officer"},
                       {"person_id": KABIR, "role": "records_officer"}])

    def test_the_record_versions_and_supersedes(self):
        self.record_all()
        first = self.sign()["record"]
        second = self.sign(build_identifier="batch-passport 0.47.1 (fictional)")
        latest = second["record"]
        self.assertEqual(latest["version"], 2)
        self.assertEqual(latest["supersedes_id"], first["acceptance_id"])
        history = second["history"]
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["superseded_by"], latest["acceptance_id"])

    def test_a_release_without_a_record_says_so(self):
        self.assertRefused("ACCEPTANCE_RECORD_MISSING", ra.acceptance_record,
                           self.store, self.admin, self.release)

    def test_the_summary_carries_the_nine_fields(self):
        self.record_all()
        record = self.sign(known_limitations=[{
            "limitation": "Only the Maharashtra fixture is supported.",
            "owner_role": "org_admin", "review_at": future(30)}])["record"]
        for field in ra.ACCEPTANCE_FIELDS:
            with self.subTest(field=field):
                self.assertTrue(record.get(field), field)
        self.assertEqual(record["jurisdiction"], "IN-MH")
        self.assertEqual(record["policy_version_id"], self.policy_id)

    def test_the_summary_cites_the_gate_signatures_and_the_test_rows(self):
        self.record_all()
        record = self.sign()["record"]
        gates = [ref for ref in record["test_artefacts"] if ref.startswith("GTE")]
        runs = [ref for ref in record["test_artefacts"] if ref.startswith("ATR")]
        self.assertEqual(len(gates), 9)          # 5 gates, 9 accountable signers
        self.assertEqual(len(runs), len(ra.TEST_ORDER))
        self.assertEqual(set(record["gates"]), set(dr.GATE_ORDER))

    def test_an_artefact_that_does_not_resolve_is_refused(self):
        self.record_all()
        self.assertRefused("ARTEFACT_UNRESOLVED", self.sign,
                           test_artefacts=["GTE-NOT-A-SIGNATURE"])

    def test_both_organisations_receive_the_same_summary(self):
        self.record_all()
        self.sign()
        buyer = ra.signed_summary(self.store, actor(self.store, MEERA),
                                  self.release)
        contractor = ra.signed_summary(self.store, actor(self.store, NIKHIL),
                                       self.release)
        self.assertEqual(buyer, contractor)
        self.assertEqual(buyer["document"], "release acceptance summary")
        self.assertEqual(len(buyer["approvers"]), 2)

    def test_a_withdrawn_waiver_stops_the_next_record_and_not_the_last(self):
        self.record_all(failing=("A10",))
        waiver = ra.grant_waiver(
            self.store, self.admin, release_ref=self.release, test_id="A10",
            noncritical_reason="Documented miss.", compensating_control="Manual.",
            accountable_person=KABIR, expires_at=future(7))
        first = self.sign(known_limitations=[{
            "limitation": "Restore can reopen a case early.", "test_id": "A10",
            "owner_person": KABIR, "review_at": future(14)}])["record"]
        ra.withdraw_waiver(self.store, self.admin, release_ref=self.release,
                           waiver_id=waiver["waiver_id"], reason="Fixed.")
        self.assertRefused("ACCEPTANCE_TESTS_FAILED", self.sign)
        current = ra.acceptance_record(self.store, self.admin, self.release)
        self.assertEqual(current["record"]["acceptance_id"],
                         first["acceptance_id"])
