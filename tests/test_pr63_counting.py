"""PR-63: the case is the unit, and it is counted once (Delivery Plan §03).

§03's counting paragraph is five rules, and each one can be broken invisibly:

> Use a **case** for one physically defined batch and its linked reviews through
> accountable closeout. One commissioning package may generate several cases. A
> correction, split sample, additional tanker trip or rejection is part of the same case
> unless physical lineage establishes a genuinely new batch. Charge once for the agreed
> unit, regardless of outcome. Keep a different ID for each route decision.

These tests execute the unit rather than the prose: the refusal codes are the assertions,
because a counting rule that cannot refuse is a counting rule that will be broken by the
first invoice someone disputes.
"""
import unittest

from app import cases, closeout, counting
from app.errors import ApiError
from app.seed import FARAH, MEERA, ROHAN
from tests.support import ASHA, actor, project_id, seeded_store
from tests.test_http_api import HttpFixture

BASIS = "Trial fee per case (fictional)"
PACKAGE = "PKG-PHASE-1 (fictional)"


class CountingFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)        # org_admin, case_count
        self.officer = actor(self.store, MEERA)      # utility decision officer, case_count
        self.reviewer = actor(self.store, ROHAN)     # closeout_run
        self.preparer = actor(self.store, ASHA)      # no case_count
        self.pid = project_id(self.store)

    def case(self, litres="10 kL"):
        return cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                  opening_litres_raw=litres, opening_state="measured")

    def count(self, batch, **kw):
        body = dict(batch_id=batch["id"], basis_ref=BASIS, package_ref=PACKAGE)
        body.update(kw)
        return counting.count_case(self.store, self.admin, self.pid, **body)

    def report(self):
        return counting.case_count_report(self.store, self.admin, self.pid)

    def assessment_id(self):
        row = self.store.q1(
            "SELECT a.id FROM route_assessments a "
            "JOIN authority_profile_versions v ON v.id=a.profile_version_id "
            "JOIN authority_profiles p ON p.id=v.profile_id WHERE p.project_id=?",
            (self.pid,))
        return row["id"]


class TestTheUnit(CountingFixture):
    def test_a_case_is_counted_once_with_the_agreed_unit_and_its_basis(self):
        out = self.count(self.case())
        self.assertTrue(out["id"].startswith("CNT-"))
        self.assertEqual(out["unit"], counting.UNIT)
        self.assertEqual(out["basis_ref"], BASIS)
        self.assertEqual(out["package_ref"], PACKAGE)
        self.assertTrue(out["counted_once"])
        self.assertFalse(out["withdrawn"])

    def test_the_count_is_audited_with_the_unit_and_the_outcome(self):
        out = self.count(self.case())
        event = self.store.q1("SELECT payload_json FROM audit_events WHERE "
                              "action='CASE_COUNTED' AND entity_id=?", (out["id"],))
        self.assertIn(BASIS, event["payload_json"])
        self.assertIn("OPEN", event["payload_json"])

    def test_a_count_needs_the_agreed_unit_stated(self):
        with self.assertRaises(ApiError) as caught:
            self.count(self.case(), basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a_case_with_no_physical_definition_cannot_be_counted(self):
        bare = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                  opening_state="unknown")
        with self.assertRaises(ApiError) as caught:
            self.count(bare)
        self.assertEqual(caught.exception.code, "CASE_HAS_NO_PHYSICAL_DEFINITION")
        self.assertIn("RECORD_THE_OPENING_QUANTITY", caught.exception.next_actions)

    def test_counting_needs_the_case_action(self):
        with self.assertRaises(ApiError) as caught:
            counting.count_case(self.store, self.preparer, self.pid,
                                batch_id=self.case()["id"], basis_ref=BASIS)
        self.assertEqual((caught.exception.status, caught.exception.code),
                         (403, "OUT_OF_SCOPE"))

    def test_counting_needs_a_verified_session(self):
        unverified = actor(self.store, FARAH, mfa=False)
        with self.assertRaises(ApiError) as caught:
            counting.count_case(self.store, unverified, self.pid,
                                batch_id=self.case()["id"], basis_ref=BASIS)
        self.assertEqual(caught.exception.code, "MFA_REQUIRED")

    def test_another_projects_case_is_concealed(self):
        with self.assertRaises(ApiError) as caught:
            counting.count_case(self.store, self.admin, self.pid,
                                batch_id="BAT-NOTHING", basis_ref=BASIS)
        self.assertEqual(caught.exception.status, 404)


class TestCountedOnce(CountingFixture):
    def test_a_second_count_is_refused_and_names_the_first(self):
        case = self.case()
        first = self.count(case)
        with self.assertRaises(ApiError) as caught:
            self.count(case, basis_ref="a second fee (fictional)")
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, "CASE_ALREADY_COUNTED")
        self.assertEqual(caught.exception.extra["count_id"], first["id"])
        self.assertEqual(caught.exception.extra["basis_ref"], BASIS)
        self.assertIn("REFERENCE_THE_EXISTING_COUNT", caught.exception.next_actions)

    def test_the_storage_layer_refuses_a_second_row(self):
        case = self.case()
        self.count(case)
        with self.assertRaises(Exception):
            with self.store.tx() as conn:
                conn.execute(
                    "INSERT INTO case_counts(id,project_id,batch_id,basis_ref,unit,"
                    "counted_by,counted_at) VALUES(?,?,?,?,?,?,?)",
                    ("CNT-DUPLICATE", self.pid, case["id"], BASIS, counting.UNIT,
                     "PER-FARAH-DEMO", "2026-12-27T00:00:00Z"))

    def test_a_split_sample_is_the_same_case(self):
        parent = self.case("12 kL")
        self.count(parent)
        child = self.case("4 kL")
        cases.split_batch(self.store, self.preparer, parent_batch_id=parent["id"],
                          child_batch_id=child["id"], allocated_litres_raw="4 kL")
        with self.assertRaises(ApiError) as caught:
            self.count(child)
        self.assertEqual(caught.exception.code, "LINEAGE_IS_NOT_A_NEW_CASE")
        self.assertEqual(caught.exception.extra["related_case_id"], parent["id"])
        self.assertEqual(caught.exception.extra["relation"], "split")
        self.assertEqual(self.report()["counted"], 1)

    def test_an_additional_tanker_trip_is_the_same_case(self):
        first = self.case("6 kL")
        self.count(first)
        trip = cases.create_related_batch(
            self.store, self.preparer, prior_batch_id=first["id"],
            relation="continuation", opening_litres_raw="6 kL",
            opening_state="measured", reason="additional tanker trip (fictional)")
        with self.assertRaises(ApiError) as caught:
            self.count(trip)
        self.assertEqual(caught.exception.code, "LINEAGE_IS_NOT_A_NEW_CASE")
        self.assertEqual(caught.exception.extra["relation"], "continuation")

    def test_a_replacement_is_the_same_case(self):
        first = self.case("5 kL")
        self.count(first)
        other = cases.create_related_batch(
            self.store, self.preparer, prior_batch_id=first["id"],
            relation="replacement", opening_litres_raw="5 kL",
            opening_state="measured", reason="container replaced (fictional)")
        with self.assertRaises(ApiError) as caught:
            self.count(other)
        self.assertEqual(caught.exception.code, "LINEAGE_IS_NOT_A_NEW_CASE")

    def test_a_merge_is_the_same_case(self):
        first, second = self.case("5 kL"), self.case("5 kL")
        self.count(first)
        cases.merge_batches(self.store, self.preparer,
                            surviving_batch_id=first["id"],
                            merged_batch_id=second["id"],
                            reason="same consignment (fictional)")
        with self.assertRaises(ApiError) as caught:
            self.count(second)
        self.assertEqual(caught.exception.code, "LINEAGE_IS_NOT_A_NEW_CASE")

    def test_a_material_change_begins_a_genuinely_new_case(self):
        first = self.case("9 kL")
        self.count(first)
        new = cases.create_related_batch(
            self.store, self.preparer, prior_batch_id=first["id"],
            relation="material_change", opening_litres_raw="9 kL",
            opening_state="measured", reason="different material (fictional)")
        out = self.count(new)
        self.assertTrue(out["separate_physical_batch"])
        self.assertIn("material change", out["lineage_note"])
        self.assertEqual(self.report()["counted"], 2)

    def test_the_parent_of_a_counted_child_is_not_a_second_case(self):
        child = self.case("4 kL")
        parent = self.case("10 kL")
        cases.split_batch(self.store, self.preparer, parent_batch_id=parent["id"],
                          child_batch_id=child["id"], allocated_litres_raw="4 kL")
        self.count(child)
        with self.assertRaises(ApiError) as caught:
            self.count(parent)
        self.assertEqual(caught.exception.code, "LINEAGE_IS_NOT_A_NEW_CASE")


class TestPackage(CountingFixture):
    def test_a_package_is_not_a_unit(self):
        with self.assertRaises(ApiError) as caught:
            counting.count_case(self.store, self.admin, self.pid, batch_id="",
                                basis_ref=BASIS, package_ref=PACKAGE)
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(caught.exception.code, "PACKAGE_IS_NOT_A_UNIT")
        self.assertEqual(caught.exception.extra["package_ref"], PACKAGE)
        self.assertIn("COUNT_THE_CASES_IN_THE_PACKAGE", caught.exception.next_actions)

    def test_one_package_may_generate_several_cases(self):
        for _ in range(3):
            self.count(self.case())
        report = self.report()
        self.assertEqual(report["counted"], 3)
        self.assertEqual(report["packages"], 1)
        self.assertEqual(report["by_package"], {PACKAGE: 3})

    def test_two_packages_are_counted_separately(self):
        self.count(self.case())
        self.count(self.case(), package_ref="PKG-PHASE-2 (fictional)")
        report = self.report()
        self.assertEqual(report["packages"], 2)
        self.assertEqual(report["by_package"],
                         {PACKAGE: 1, "PKG-PHASE-2 (fictional)": 1})

    def test_a_case_with_no_package_still_counts(self):
        out = self.count(self.case(), package_ref="")
        self.assertEqual(out["package_ref"], "")
        self.assertEqual(self.report()["by_package"], {"": 1})


class TestOutcome(CountingFixture):
    def closeout(self, case):
        return closeout.create_closeout(
            self.store, self.reviewer, case["id"],
            tolerance_basis_ref="Tolerance T-1 (fictional)",
            tolerance_litres_raw="0.5 kL")

    def test_the_count_does_not_follow_the_outcome(self):
        case = self.case("8 kL")
        counted = self.count(case)
        self.assertEqual((counted["outcome_at_count"], counted["outcome_now"]),
                         ("OPEN", "OPEN"))
        run = self.closeout(case)
        after = counting.get_count(self.store, self.admin, counted["id"])
        self.assertEqual(after["outcome_at_count"], "OPEN")
        self.assertEqual(after["outcome_now"], run["outcome"])
        self.assertTrue(after["outcome_changed"])
        self.assertEqual(after["outcome_source"], "closeout")
        self.assertFalse(after["withdrawn"])

    def test_a_blocked_closeout_does_not_earn_a_second_count(self):
        case = self.case("8 kL")
        self.count(case)
        run = self.closeout(case)
        self.assertEqual(run["outcome"], "BLOCKED")
        with self.assertRaises(ApiError) as caught:
            self.count(case, basis_ref="the case failed, so bill again (fictional)")
        self.assertEqual(caught.exception.code, "CASE_ALREADY_COUNTED")
        self.assertEqual(caught.exception.extra["outcome_at_count"], "OPEN")
        self.assertEqual(caught.exception.extra["outcome_now"], "BLOCKED")
        self.assertEqual(self.report()["counted"], 1)

    def test_the_report_says_which_counts_live_beside_a_changed_outcome(self):
        changed, steady = self.case("8 kL"), self.case("8 kL")
        counted = self.count(changed)
        self.count(steady)
        self.closeout(changed)
        report = self.report()
        self.assertEqual(report["outcome_changed_since_count"], [counted["case_id"]])
        self.assertTrue(report["charge_once_regardless_of_outcome"])


class TestRouteDecisions(CountingFixture):
    def test_a_case_carries_the_route_decisions_it_relied_on(self):
        decision = self.assessment_id()
        out = self.count(self.case(), route_decision_ids=[decision])
        self.assertEqual(out["route_decisions"], [decision])
        self.assertEqual(out["route_decision_count"], 1)

    def second_decision(self):
        from app import authority
        version = self.store.q1(
            "SELECT a.profile_version_id AS v FROM route_assessments a "
            "JOIN authority_profile_versions pv ON pv.id=a.profile_version_id "
            "JOIN authority_profiles p ON p.id=pv.profile_id WHERE p.project_id=?",
            (self.pid,))["v"]
        return authority.evaluate(self.store, self.reviewer,
                                  profile_version_id=version)["assessment_id"]

    def test_two_decisions_on_one_case_remain_two_ids_and_one_count(self):
        first, second = self.assessment_id(), self.second_decision()
        self.assertNotEqual(first, second)
        case = self.case()
        out = self.count(case, route_decision_ids=[first, second])
        self.assertEqual(out["route_decisions"], [first, second])
        self.assertEqual(out["route_decision_count"], 2)
        self.assertEqual(self.report()["counted"], 1)
        with self.assertRaises(ApiError) as caught:
            self.count(case, route_decision_ids=[first, second])
        self.assertEqual(caught.exception.code, "CASE_ALREADY_COUNTED")

    def test_the_same_decision_twice_is_refused(self):
        decision = self.assessment_id()
        with self.assertRaises(ApiError) as caught:
            self.count(self.case(), route_decision_ids=[decision, decision])
        self.assertEqual(caught.exception.code, "ROUTE_DECISION_REPEATED")

    def test_a_decision_from_another_project_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.count(self.case(), route_decision_ids=["ASM-NOTHING"])
        self.assertEqual(caught.exception.code, "ROUTE_DECISION_UNKNOWN")
        self.assertIn("RECORD_THE_ROUTE_DECISION_FIRST", caught.exception.next_actions)


class TestWithdrawal(CountingFixture):
    def test_a_withdrawn_count_stays_visible_and_stops_counting(self):
        out = self.count(self.case())
        withdrawn = counting.withdraw_count(self.store, self.admin, out["id"],
                                            basis_ref="counted in error (fictional)",
                                            reason="wrong unit (fictional)")
        self.assertTrue(withdrawn["withdrawn"])
        report = self.report()
        self.assertEqual((report["counted"], report["withdrawn"]), (0, 1))

    def test_withdrawal_needs_a_basis(self):
        out = self.count(self.case())
        with self.assertRaises(ApiError) as caught:
            counting.withdraw_count(self.store, self.admin, out["id"], basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a_second_withdrawal_is_refused(self):
        out = self.count(self.case())
        counting.withdraw_count(self.store, self.admin, out["id"],
                                basis_ref="counted in error (fictional)")
        with self.assertRaises(ApiError) as caught:
            counting.withdraw_count(self.store, self.admin, out["id"],
                                    basis_ref="again (fictional)")
        self.assertEqual(caught.exception.code, "COUNT_ALREADY_WITHDRAWN")

    def test_withdrawal_is_audited(self):
        out = self.count(self.case())
        counting.withdraw_count(self.store, self.admin, out["id"],
                                basis_ref="counted in error (fictional)")
        event = self.store.q1("SELECT payload_json FROM audit_events WHERE "
                              "action='CASE_COUNT_WITHDRAWN' AND entity_id=?",
                              (out["id"],))
        self.assertIn("counted in error", event["payload_json"])

    def test_withdrawing_frees_the_case_to_be_counted_again(self):
        case = self.case()
        first = self.count(case)
        counting.withdraw_count(self.store, self.admin, first["id"],
                                basis_ref="counted in error (fictional)")
        second = self.count(case, basis_ref="the corrected agreement (fictional)")
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.report()["counted"], 1)


class TestTheReport(CountingFixture):
    def test_the_report_states_the_unit_and_the_rules(self):
        report = self.report()
        self.assertEqual(report["unit"], counting.UNIT)
        self.assertTrue(report["charge_once_regardless_of_outcome"])
        self.assertTrue(report["package_is_not_a_unit"])
        self.assertTrue(report["route_decisions_keep_their_ids"])
        self.assertIn("material change", report["rule"])

    def test_an_empty_project_reports_zeros(self):
        report = self.report()
        self.assertEqual((report["counted"], report["packages"]), (0, 0))
        self.assertEqual(report["by_package"], {})

    def test_case_units_show_which_cases_remain_uncounted(self):
        counted = self.case()
        uncounted = self.case()
        self.count(counted)
        units = {u["case_id"]: u for u in self.report()["case_units"]}
        self.assertTrue(units[counted["id"]]["counted"])
        self.assertFalse(units[uncounted["id"]]["counted"])
        self.assertTrue(units[uncounted["id"]]["physically_defined"])

    def test_case_units_show_the_lineage_group(self):
        parent = self.case("12 kL")
        child = self.case("4 kL")
        cases.split_batch(self.store, self.preparer, parent_batch_id=parent["id"],
                          child_batch_id=child["id"], allocated_litres_raw="4 kL")
        units = {u["case_id"]: u for u in self.report()["case_units"]}
        self.assertEqual(units[parent["id"]]["same_case_as"], [child["id"]])
        self.assertEqual(units[child["id"]]["same_case_as"], [parent["id"]])


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.pid = project_id(self.store)
        self.admin = self.dev_token(FARAH, "ORG-EPC-DEMO")
        self.officer = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        self.preparer = actor(self.store, ASHA)
        self.case = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                       opening_litres_raw="10 kL",
                                       opening_state="measured")

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-66"))

    def test_counting_over_http(self):
        status, body = self.call("POST", f"/v1/projects/{self.pid}/case-counts", {
            "case_id": self.case["id"], "basis_ref": BASIS,
            "package_ref": PACKAGE}, token=self.admin)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["case_id"], self.case["id"])
        self.assertEqual(body["package_ref"], PACKAGE)

    def test_the_report_over_http(self):
        self.call("POST", f"/v1/projects/{self.pid}/case-counts", {
            "case_id": self.case["id"], "basis_ref": BASIS}, token=self.admin)
        status, body = self.call("GET", f"/v1/projects/{self.pid}/case-counts",
                                 token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["counted"], 1)
        self.assertEqual(body["unit"], counting.UNIT)
        self.assertEqual(len(body["case_units"]), len(
            [c for c in body["case_units"]]))

    def test_a_package_over_http_is_refused(self):
        status, body = self.call("POST", f"/v1/projects/{self.pid}/case-counts", {
            "package_ref": PACKAGE, "basis_ref": BASIS}, token=self.admin)
        self.assertEqual((status, body["code"]), (422, "PACKAGE_IS_NOT_A_UNIT"))

    def test_a_second_count_over_http_is_refused(self):
        self.call("POST", f"/v1/projects/{self.pid}/case-counts", {
            "case_id": self.case["id"], "basis_ref": BASIS}, token=self.admin)
        status, body = self.call("POST", f"/v1/projects/{self.pid}/case-counts", {
            "case_id": self.case["id"], "basis_ref": BASIS}, token=self.admin)
        self.assertEqual((status, body["code"]), (409, "CASE_ALREADY_COUNTED"))

    def test_the_utility_side_may_count(self):
        status, body = self.call("POST", f"/v1/projects/{self.pid}/case-counts", {
            "case_id": self.case["id"], "basis_ref": BASIS}, token=self.officer)
        self.assertEqual(status, 201, body)

    def test_withdrawal_over_http(self):
        status, body = self.call("POST", f"/v1/projects/{self.pid}/case-counts", {
            "case_id": self.case["id"], "basis_ref": BASIS}, token=self.admin)
        status, withdrawn = self.call(
            "POST", f"/v1/case-counts/{body['id']}/withdraw",
            {"basis_ref": "counted in error (fictional)"}, token=self.admin)
        self.assertEqual(status, 200, withdrawn)
        self.assertTrue(withdrawn["withdrawn"])

    def test_the_surface_needs_a_session(self):
        status, body = self.call("GET", f"/v1/projects/{self.pid}/case-counts")
        self.assertEqual(status, 401)


class TestCommandLine(unittest.TestCase):
    def test_the_command_line_counts_a_case(self):
        import json
        import os
        import subprocess
        import sys
        import tempfile
        db = tempfile.mktemp(suffix=".db")
        try:
            store = seeded_store()
            from app.db import Store
            from app.seed import seed_demo
            target = Store(db)
            seed_demo(target)
            pid = target.q1("SELECT id FROM projects LIMIT 1")["id"]
            case = cases.create_batch(target, actor(target, ASHA), project_id=pid,
                                      opening_litres_raw="7 kL",
                                      opening_state="measured")
            out = subprocess.run(
                [sys.executable, "-m", "app.counting", "count", "--db", db, "--json",
                 "--person", FARAH, "--project", pid, "--case", case["id"],
                 "--basis", BASIS, "--package", PACKAGE],
                capture_output=True, text=True,
                env={**os.environ, "PYTHONPATH": "."})
            self.assertEqual(out.returncode, 0, out.stderr)
            body = json.loads(out.stdout)
            self.assertEqual(body["case_id"], case["id"])
            self.assertEqual(body["unit"], counting.UNIT)
        finally:
            if os.path.exists(db):
                os.remove(db)


if __name__ == "__main__":
    unittest.main()
