"""PR-47 HTTP contract: the acceptance tests, the waivers and the summary.

Fixture state that has its own surface (the gate signatures) is built through
domain helpers; everything asserted here is HTTP — status codes, JSON bodies and
the refusal codes the release meeting reads.
"""
import unittest

from app import decision_record as dr, release_acceptance as ra
from app.seed import ASHA, EPC_ORG, FARAH, KABIR, MEERA, NIKHIL, UTIL_ORG
from app.util import iso_z, now_dt
from tests.support import signed_release
from tests.test_http_pr24 import Pr24HttpFixture

RELEASE = "REL-H47"
POLICY_KEY = "IN-MH-TTC-DEMO:COMMISSIONING"


def future(days=30):
    return iso_z(now_dt() + timedelta_days(days))


def timedelta_days(days):
    from datetime import timedelta
    return timedelta(days=days)


class Pr47HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        signed_release(self.store, RELEASE)
        self.policy_id = self.store.q1(
            "SELECT id FROM policy_versions WHERE status='active'")["id"]
        self.nikhil_tok = self.dev_token(NIKHIL, EPC_ORG)

    def record_test(self, test_id="A01", result="PASS", **kw):
        body = {"test_id": test_id, "result": result,
                "fixture": "B-047 and a second isolated organisation (fictional)",
                "starting_version": "seed at v1",
                "expected_outcome": f"{test_id} behaves as the PRD describes",
                "observed_outcome": f"{test_id} behaved as described",
                "performer_person": ASHA,
                "visible_result_ref": f"{test_id}-visible (fictional)",
                "events_ref": f"{test_id}-events (fictional)",
                "export_ref": f"{test_id}-export (fictional)",
                "approved_by_person": FARAH}
        body.update(kw)
        return self.call("POST", f"/v1/releases/{RELEASE}/tests", body,
                         token=self.admin_tok)

    def record_all(self, failing=()):
        for test_id in ra.TEST_ORDER:
            if test_id in failing:
                status, body = self.record_test(
                    test_id, "FAIL", defect=f"{test_id} failed (fictional).")
            else:
                status, body = self.record_test(test_id)
            self.assertEqual(status, 201, body)

    def sign(self, **kw):
        body = {"build_identifier": "batch-passport 0.47.0 (fictional)",
                "policy_version_id": self.policy_id, "jurisdiction": "IN-MH",
                "approvers": [
                    {"person_id": MEERA, "role": "utility_decision_officer"},
                    {"person_id": NIKHIL, "role": "contractor_signatory"}],
                "fallback_plan": "Return to the approved paper route.",
                "next_review_at": future(30)}
        body.update(kw)
        return self.call("POST", f"/v1/releases/{RELEASE}/acceptance", body,
                         token=self.admin_tok)


class TestTheAcceptanceSurface(Pr47HttpFixture):
    def test_a_signed_release_with_no_tests_holds(self):
        status, state = self.call("GET", f"/v1/releases/{RELEASE}/acceptance/state",
                                  token=self.records_tok)
        self.assertEqual(status, 200, state)
        self.assertEqual(state["state"], "HOLD")
        self.assertEqual(state["refusals"][0]["code"],
                         "ACCEPTANCE_TESTS_INCOMPLETE")
        self.assertEqual(state["tests"]["missing"], list(ra.TEST_ORDER))
        self.assertTrue(all(entry["satisfied"] for entry in
                            state["gates"].values()))

    def test_a_test_is_recorded_and_read_back_through_the_surface(self):
        status, run = self.record_test("A01")
        self.assertEqual(status, 201, run)
        self.assertEqual(run["result"], "PASS")
        self.assertEqual(run["failure_class"], "FALSE_AUTHORITY")
        self.assertTrue(run["severity_zero"])
        status, runs = self.call("GET", f"/v1/releases/{RELEASE}/tests",
                                 token=self.records_tok)
        self.assertEqual(status, 200, runs)
        self.assertEqual(runs["standing"]["A01"]["test_record_id"],
                         run["test_record_id"])
        standing = runs["standing"]["A01"]
        self.assertEqual([standing["visible_result_ref"], standing["events_ref"],
                          standing["export_ref"]],
                         [run["visible_result_ref"], run["events_ref"],
                          run["export_ref"]])

    def test_a_thin_pass_is_refused_over_http(self):
        status, body = self.record_test("A02", export_ref="")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "TEST_EVIDENCE_INCOMPLETE")
        self.assertEqual(body["missing"], ["export_ref"])

    def test_a_research_acceptance_is_not_recordable(self):
        status, body = self.record_test("A12")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "TEST_UNKNOWN")

    def test_a_preparer_cannot_record_a_test(self):
        status, body = self.call(
            "POST", f"/v1/releases/{RELEASE}/tests",
            {"test_id": "A01", "result": "PASS", "fixture": "B-047 (fictional)",
             "expected_outcome": "a", "observed_outcome": "b",
             "performer_person": ASHA, "visible_result_ref": "v",
             "events_ref": "e", "export_ref": "x",
             "approved_by_person": FARAH},
            token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")

    def test_a_waiver_round_trip(self):
        self.record_test("A10", "FAIL", defect="The load target was missed.")
        status, waiver = self.call(
            "POST", f"/v1/releases/{RELEASE}/waivers",
            {"test_id": "A10",
             "noncritical_reason": "Documented miss; the fallback is staffed.",
             "compensating_control": "Manual reconciliation before reopening.",
             "accountable_person": KABIR, "expires_at": future(7)},
            token=self.admin_tok)
        self.assertEqual(status, 201, waiver)
        self.assertEqual(waiver["failure_class"], "RELIABILITY")
        status, listed = self.call("GET", f"/v1/releases/{RELEASE}/waivers",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed["active"]), 1)
        status, withdrawn = self.call(
            "POST", f"/v1/releases/{RELEASE}/waivers/{waiver['waiver_id']}/withdraw",
            {"reason": "The fix landed early."}, token=self.admin_tok)
        self.assertEqual(status, 200, withdrawn)
        self.assertFalse(withdrawn["active"])
        status, listed = self.call(
            "GET", f"/v1/releases/{RELEASE}/waivers?include_withdrawn=true",
            token=self.records_tok)
        self.assertEqual(len(listed["waivers"]), 1)

    def test_a_severity_zero_waiver_is_refused_over_http(self):
        self.record_test("A06", "FAIL", defect="A stale positive view survived.")
        status, body = self.call(
            "POST", f"/v1/releases/{RELEASE}/waivers",
            {"test_id": "A06", "noncritical_reason": "Cosmetic.",
             "compensating_control": "None.", "accountable_person": KABIR,
             "expires_at": future(7)}, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "WAIVER_NOT_PERMITTED")
        self.assertEqual(body["failure_class"], "LOST_STOP")
        self.assertIn("False authority, lost holds and uncontained disclosure",
                      body["message"])

    def test_the_traceability_table_is_served(self):
        status, trace = self.call("GET", f"/v1/releases/{RELEASE}/trace",
                                  token=self.records_tok)
        self.assertEqual(status, 200, trace)
        self.assertTrue(trace["complete"], trace["checks"])
        self.assertEqual(len(trace["requirements"]), 40)
        self.assertEqual({row["test"] for row in trace["research"]},
                         {"A12", "A13"})

    def test_the_summary_before_any_record_is_a_missing_record(self):
        status, body = self.call("GET", f"/v1/releases/{RELEASE}/acceptance",
                                 token=self.records_tok)
        self.assertEqual(status, 404, body)
        self.assertEqual(body["code"], "ACCEPTANCE_RECORD_MISSING")


class TestTheRecordOverHttp(Pr47HttpFixture):
    def test_acceptance_is_refused_until_the_tests_are_recorded(self):
        status, body = self.sign()
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ACCEPTANCE_TESTS_INCOMPLETE")
        self.assertEqual(body["missing_tests"], list(ra.TEST_ORDER))

    def test_the_record_and_the_summary_agree(self):
        self.record_all()
        status, body = self.sign()
        self.assertEqual(status, 201, body)
        record = body["record"]
        self.assertTrue(record["complete"])
        self.assertEqual(record["jurisdiction"], "IN-MH")
        status, summary = self.call(
            "GET", f"/v1/releases/{RELEASE}/acceptance/summary",
            token=self.records_tok)
        self.assertEqual(status, 200, summary)
        for field in ("build_identifier", "policy_version_id", "jurisdiction",
                      "approvers", "test_artefacts", "known_limitations",
                      "acceptance_date", "fallback_plan", "next_review_at"):
            self.assertIn(field, summary)
        self.assertEqual(summary["version"], record["version"])
        self.assertEqual(summary["build_identifier"], record["build_identifier"])

    def test_both_organisations_get_the_same_summary_over_http(self):
        self.record_all()
        self.sign()
        status, buyer = self.call(
            "GET", f"/v1/releases/{RELEASE}/acceptance/summary",
            token=self.officer_tok)
        self.assertEqual(status, 200, buyer)
        status, contractor = self.call(
            "GET", f"/v1/releases/{RELEASE}/acceptance/summary",
            token=self.nikhil_tok)
        self.assertEqual(status, 200, contractor)
        self.assertEqual(buyer, contractor)

    def test_a_failing_test_holds_the_release_over_http(self):
        self.record_all(failing=("A10",))
        status, body = self.sign()
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ACCEPTANCE_TESTS_FAILED")
        self.assertEqual(body["failing_tests"], ["A10"])

    def test_a_waived_failure_lets_the_record_through(self):
        self.record_all(failing=("A10",))
        status, waiver = self.call(
            "POST", f"/v1/releases/{RELEASE}/waivers",
            {"test_id": "A10",
             "noncritical_reason": "Documented miss; the fallback is staffed.",
             "compensating_control": "Manual reconciliation before reopening.",
             "accountable_person": KABIR, "expires_at": future(7)},
            token=self.admin_tok)
        self.assertEqual(status, 201, waiver)
        status, body = self.sign(known_limitations=[{
            "limitation": "Restore from a pre-stop backup can reopen a case.",
            "test_id": "A10", "owner_person": KABIR, "review_at": future(14)}])
        self.assertEqual(status, 201, body)
        self.assertEqual(body["record"]["known_limitations"][0]["test_id"], "A10")

    def test_the_same_organisation_twice_does_not_accept(self):
        self.record_all()
        status, body = self.sign(approvers=[
            {"person_id": MEERA, "role": "utility_decision_officer"},
            {"person_id": FARAH, "role": "utility_decision_officer"}])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ACCEPTANCE_SIGNER_MISSING")

    def test_the_release_state_reports_the_hold_and_the_gates(self):
        self.record_all()
        self.sign()
        status, state = self.call("GET", f"/v1/releases/{RELEASE}/acceptance/state",
                                  token=self.records_tok)
        self.assertEqual(status, 200, state)
        self.assertEqual(state["state"], "READY_FOR_ACCEPTANCE")
        self.assertEqual(len(state["tests"]["passing"]), len(ra.TEST_ORDER))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
