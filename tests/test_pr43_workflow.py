"""PR-43, G2: the core workflow record — A14–A18, mappings, dates, double entry.

The PRD's G2 row asks for four kinds of record under one signature: the results
of A14–A18, the field mappings, the effective-date tests and the double-entry
reconciliation.  Four claims follow, and each is under test.

First, the results are **executed**: the acceptances run against the case's own
store and store the checks that ran.  A case whose instruments are unresolved
fails A14 with the reason attached; a repaired case passes.  Nothing is taken on
the strength of an item name.

Second, coverage is **computed**: a mapping set that leaves a required canonical
field unmapped is incomplete, and two sources feeding one field is refused rather
than resolved by row order.

Third, dates are tested at their **boundaries** through the domain's own
functions — inclusive at both ends, no longer applying the day after, local
midnight for the reporting day — and the record says which instruments had no
boundary left to test.

Fourth, the double entry reaches the same number **two ways** — the consignment
table summed by hand against the custody module — and every dispatched litre sits
in exactly one bucket.

A record is written whether the items pass or not; G2 refuses to cite a record
with a failing item, refuses to cite a superseded one, and refuses a signature on
item names alone.
"""
import unittest

from app import decision_record as dr, projects, workflow
from app.errors import ApiError
from app.seed import ASHA, EPC_ORG, FARAH, NIKHIL, UTIL_ORG
from tests.support import (actor, complete_mapping_set, complete_workflow,
                           project_id, seeded_store)

DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


class WorkflowFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, "PER-ROHAN-DEMO")
        self.preparer = actor(self.store, ASHA)
        self.signatory = actor(self.store, NIKHIL)
        self.pid = project_id(self.store)
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]

    def record(self, **kw):
        args = {"project_id": self.pid, "batch_id": self.batch_id}
        args.update(kw)
        return workflow.record_core_workflow(self.store, self.reviewer, **args)


class TestTheAcceptancesAreExecuted(WorkflowFixture):
    def test_the_record_names_all_eight_items_in_the_gates_order(self):
        record = self.record()
        self.assertEqual([entry["item"] for entry in record["items"]],
                         list(dr.GATES["G2"]["items"]))
        self.assertEqual(list(dr.GATES["G2"]["items"]), list(workflow.G2_ITEMS))

    def test_an_unresolved_authority_fails_a14_with_its_reason(self):
        record = self.record()
        a14 = record["by_item"]["a14_result"]
        self.assertEqual(a14["verdict"], "FAIL")
        self.assertIn("instrument_validity", a14["failed"])
        result = self.store.q1("SELECT * FROM acceptance_results WHERE id=?",
                               (a14["ref"],))
        details = [check["detail"] for check in
                   __import__("json").loads(result["checks_json"])
                   if check["name"] == "instrument_validity" and not check["ok"]]
        self.assertTrue(any("EXPIRED_SCOPE_DETERMINATION_REQUIRED" in detail or
                            "UNRESOLVED_TRANSITION" in detail for detail in details),
                        details)

    def test_an_unresolved_route_fails_a15_and_names_each_dimension(self):
        record = self.record()
        a15 = record["by_item"]["a15_result"]
        self.assertEqual(a15["verdict"], "FAIL")
        result = self.store.q1("SELECT * FROM acceptance_results WHERE id=?",
                               (a15["ref"],))
        import json
        check = [item for item in json.loads(result["checks_json"])
                 if item["name"] == "obligations_resolved"][0]
        self.assertIn("site=UNKNOWN", check["detail"])
        self.assertIn("network=UNKNOWN", check["detail"])
        self.assertIn("destination=UNKNOWN", check["detail"])

    def test_a17_and_the_double_entry_reach_the_same_total(self):
        record = self.record()
        self.assertEqual(record["by_item"]["a17_result"]["verdict"], "PASS")
        self.assertEqual(record["by_item"]["double_entry_reconciliation"]
                         ["verdict"], "PASS")
        run = self.store.q1("SELECT * FROM reconciliation_runs ORDER BY rowid "
                            "DESC LIMIT 1")
        self.assertEqual(run["difference"], "0")
        self.assertEqual(run["balanced"], 1)
        stored = __import__("json").loads(run["identities_json"])
        self.assertTrue(all(item["ok"] for item in stored["identities"]))
        self.assertTrue(stored["splits"][0]["consistent"])

    def test_an_acceptance_that_ran_over_nothing_is_not_a_pass(self):
        record = self.record()
        self.assertEqual(record["by_item"]["a18_result"]["verdict"],
                         "NOTHING_TO_CHECK")
        self.assertEqual(record["by_item"]["a18_result"]["checked"], 0)
        self.assertIn("a18_result", record["nothing_checked"])

    def test_the_record_is_written_even_when_items_fail(self):
        record = self.record()
        self.assertFalse(record["complete"])
        self.assertEqual(sorted(record["failing_items"]),
                         ["a14_result", "a15_result"])
        # The date tests are about the calendar, not the authority, so they
        # still run and still pass while A14/A15 are open.
        self.assertEqual(record["by_item"]["effective_date_tests"]["verdict"],
                         "PASS")
        self.assertEqual(record["version"], 1)

    def test_a_second_record_supersedes_the_first(self):
        first = self.record()
        second = self.record()
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["supersedes"], first["record_id"])
        stale = self.store.q1("SELECT * FROM workflow_records WHERE id=?",
                              (first["record_id"],))
        self.assertEqual(stale["superseded_by"], second["record_id"])
        history = workflow.workflow_history(self.store, self.reviewer, self.pid)
        self.assertEqual([row["version"] for row in history], [2, 1])

    def test_a_repaired_case_passes_the_acceptances_that_were_failing(self):
        record = complete_workflow(self.store, self.pid, self.batch_id)
        self.assertTrue(record["complete"], record["failing_items"])
        self.assertEqual(record["failing_items"], [])
        self.assertEqual(record["by_item"]["a14_result"]["verdict"], "PASS")
        self.assertEqual(record["by_item"]["a15_result"]["verdict"], "PASS")

    def test_a_workflow_record_is_not_a_permission(self):
        record = self.record()
        self.assertIn("not a consent", record["never_grants_permission"])
        self.assertIn("a release or a discharge permission",
                      record["never_grants_permission"])

    def test_the_records_role_may_not_record_the_workflow(self):
        records_only = actor(self.store, "PER-KABIR-DEMO")
        with self.assertRaises(ApiError) as caught:
            workflow.record_core_workflow(self.store, records_only,
                                          project_id=self.pid)
        self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")

    def test_an_unknown_acceptance_lists_the_five_that_exist(self):
        with self.assertRaises(ApiError) as caught:
            workflow.run_acceptance(self.store, self.reviewer,
                                    project_id=self.pid, acceptance="A19")
        self.assertEqual(caught.exception.code, "ACCEPTANCE_UNKNOWN")
        self.assertEqual(caught.exception.extra["allowed"],
                         ["A14", "A15", "A16", "A17", "A18"])


class TestTheFieldMappingsOwnTheirCoverage(WorkflowFixture):
    def entries(self, fields=None):
        fields = fields or workflow.CANONICAL_FIELDS["passport"]
        return [{"source_field": f"col_{field}", "canonical_field": field,
                 "transform": "identity"} for field in fields]

    def mapping(self, **kw):
        args = {"project_id": self.pid, "source_system": "site-logger",
                "purpose": "passport", "entries": self.entries()}
        args.update(kw)
        return workflow.record_field_mapping_set(self.store, self.reviewer, **args)

    def test_a_complete_mapping_set_reports_full_coverage(self):
        mapping = self.mapping()
        self.assertTrue(mapping["complete"])
        self.assertEqual(mapping["coverage"]["missing"], [])
        self.assertEqual(len(mapping["coverage"]["covered"]), 10)
        self.assertEqual(mapping["version"], 1)

    def test_a_missing_canonical_field_is_named_as_a_gap(self):
        fields = [field for field in workflow.CANONICAL_FIELDS["passport"]
                  if field != "reporting_day"]
        mapping = self.mapping(entries=self.entries(fields))
        self.assertFalse(mapping["complete"])
        self.assertEqual(mapping["missing"], ["reporting_day"])
        self.assertEqual(mapping["coverage"]["unmapped_required"],
                         ["reporting_day"])

    def test_two_sources_for_one_field_are_refused(self):
        entries = self.entries()
        entries.append({"source_field": "col_other", "canonical_field": "phase"})
        with self.assertRaises(ApiError) as caught:
            self.mapping(entries=entries)
        self.assertEqual(caught.exception.code, "MAPPING_TARGET_DUPLICATE")
        self.assertEqual(caught.exception.extra["canonical_field"], "phase")

    def test_one_source_mapped_twice_is_refused(self):
        entries = self.entries()
        entries.append({"source_field": "col_phase", "canonical_field": "unit"})
        with self.assertRaises(ApiError) as caught:
            self.mapping(entries=entries)
        self.assertEqual(caught.exception.code, "MAPPING_SOURCE_DUPLICATE")

    def test_an_unknown_transform_is_refused_with_the_allowed_list(self):
        entries = self.entries()
        entries[0]["transform"] = "multiply_by_1000"
        with self.assertRaises(ApiError) as caught:
            self.mapping(entries=entries)
        self.assertEqual(caught.exception.code, "MAPPING_TRANSFORM_UNKNOWN")
        self.assertIn("litres", caught.exception.extra["allowed"])

    def test_an_unknown_canonical_field_is_not_part_of_the_purpose(self):
        entries = self.entries() + [{"source_field": "col_x",
                                     "canonical_field": "gstin"}]
        with self.assertRaises(ApiError) as caught:
            self.mapping(entries=entries)
        self.assertEqual(caught.exception.code, "MAPPING_TARGET_UNKNOWN")

    def test_an_unknown_purpose_lists_the_purposes_that_exist(self):
        with self.assertRaises(ApiError) as caught:
            self.mapping(purpose="invoices")
        self.assertEqual(caught.exception.code, "MAPPING_PURPOSE_UNKNOWN")
        self.assertEqual(caught.exception.extra["allowed"],
                         ["dispatch", "passport"])

    def test_an_empty_mapping_set_maps_nothing(self):
        with self.assertRaises(ApiError) as caught:
            self.mapping(entries=[])
        self.assertEqual(caught.exception.code, "MAPPING_EMPTY")

    def test_a_second_mapping_set_supersedes_the_first(self):
        first = self.mapping()
        second = self.mapping(source_system="site-logger")
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["supersedes"], first["mapping_set_id"])
        current = workflow.current_field_mapping_set(self.store, self.reviewer,
                                                     self.pid)
        self.assertEqual(current["mapping_set_id"], second["mapping_set_id"])

    def test_a_different_source_system_is_its_own_chain(self):
        first = self.mapping()
        other = self.mapping(source_system="lab-portal")
        self.assertEqual(other["version"], 1)
        self.assertEqual(other["supersedes"], None)
        current = workflow.current_field_mapping_set(
            self.store, self.reviewer, self.pid, source_system="site-logger")
        self.assertEqual(current["mapping_set_id"], first["mapping_set_id"])


class TestTheDatesAreTestedAtTheirBoundaries(WorkflowFixture):
    def run_tests(self):
        return workflow.run_effective_date_tests(self.store, self.reviewer,
                                                 project_id=self.pid)

    def test_a_printed_validity_is_inclusive_at_both_ends(self):
        run = self.run_tests()
        names = {test["name"] for test in run["tests"]}
        self.assertIn("printed_validity_starts_on_its_first_day", names)
        self.assertIn("printed_validity_includes_its_last_day", names)

    def test_validity_stops_the_day_after_the_printed_date(self):
        run = self.run_tests()
        boundary = [test for test in run["tests"]
                    if test["name"] == "validity_stops_the_day_after_its_printed_date"]
        self.assertTrue(boundary)
        self.assertTrue(all(test["ok"] for test in boundary), boundary)

    def test_a_cancelled_instrument_has_no_boundary_and_says_so(self):
        run = self.run_tests()
        cancelled = [test for test in run["tests"]
                     if test["name"] == "a_cancelled_instrument_has_no_boundary_to_test"]
        self.assertTrue(cancelled)
        self.assertTrue(all(test["skipped"] for test in cancelled))
        self.assertFalse(run["failed"])

    def test_a_determination_sets_continuity_instead_of_a_printed_boundary(self):
        run = self.run_tests()
        continuity = [test for test in run["tests"]
                      if test["name"] ==
                      "a_determination_sets_continuity_beyond_the_printed_date"]
        self.assertTrue(continuity)
        self.assertTrue(all(test["skipped"] for test in continuity))

    def test_the_reporting_day_turns_over_at_local_midnight(self):
        run = self.run_tests()
        turnover = [test for test in run["tests"]
                    if test["name"] ==
                    "the_reporting_day_turns_over_at_local_midnight"][0]
        self.assertTrue(turnover["ok"])
        self.assertNotEqual(turnover["actual"][0], turnover["actual"][1])

    def test_a_reporting_window_is_half_open(self):
        run = self.run_tests()
        window = [test for test in run["tests"]
                  if test["name"] == "a_reporting_window_is_half_open"][0]
        self.assertTrue(window["ok"], window)

    def test_the_run_records_what_it_executed(self):
        run = self.run_tests()
        self.assertEqual(run["verdict"], "PASS", run["failed"])
        self.assertGreater(run["checked"], 5)
        row = self.store.q1("SELECT * FROM effective_date_tests WHERE id=?",
                            (run["test_run_id"],))
        self.assertEqual(row["checked"], run["checked"])


class TestDoubleEntryIsTwoRoutesToOneNumber(WorkflowFixture):
    def run_it(self):
        return workflow.run_double_entry_reconciliation(
            self.store, self.reviewer, project_id=self.pid, batch_id=self.batch_id)

    def test_the_two_sides_agree_and_the_difference_is_zero(self):
        run = self.run_it()
        self.assertTrue(run["balanced"], run["identities"])
        self.assertEqual(run["difference"], "0")
        self.assertEqual(run["left_total"], run["right_total"])
        self.assertEqual(run["left"][0]["route"], "consignment_table")
        self.assertEqual(run["right"][0]["route"], "balance_arithmetic")

    def test_the_two_routes_are_not_the_same_route(self):
        run = self.run_it()
        # The balance arithmetic never reads the consignment column, so it is a
        # second opinion rather than the same number twice.
        self.assertNotIn("declared_litres",
                         __import__("json").dumps(run["right"]))

    def test_the_custody_split_is_reported_but_not_relied_on(self):
        run = self.run_it()
        split = run["splits"][0]
        self.assertTrue(split["consistent"])
        self.assertEqual(split["total"], split["dispatched"])
        self.assertIn("by construction", split["note"])

    def test_the_opening_balance_is_accounted_for(self):
        run = self.run_it()
        identity = [item for item in run["identities"]
                    if item["name"] == "opening_equals_site_plus_accounted"]
        self.assertTrue(identity)
        self.assertTrue(identity[0]["ok"], identity[0])
        self.assertEqual(identity[0]["left"], identity[0]["right"])

    def test_a_receipt_edited_behind_the_modules_back_breaks_the_balance(self):
        # The two sides are independent: the consignment column is summed here,
        # the buckets come from the receipts.  Shortening a receipt leaves
        # dispatched litres unaccounted for, which is exactly what the
        # reconciliation exists to catch.
        with self.store.tx() as conn:
            conn.execute("UPDATE consignment_receipts SET accepted_litres='1000' "
                         "WHERE id=(SELECT id FROM consignment_receipts "
                         "ORDER BY id LIMIT 1)")
        run = self.run_it()
        self.assertFalse(run["balanced"])
        self.assertNotEqual(run["difference"], "0")
        self.assertNotEqual(run["left_total"], run["right_total"])

    def test_a_project_with_no_case_is_not_balanced_on_nothing(self):
        created = projects.create_project(self.store, self.admin,
                                          name="No case yet (fictional)")
        run = workflow.run_double_entry_reconciliation(
            self.store, self.admin, project_id=created["id"])
        self.assertEqual(run["left"], [])
        self.assertFalse(run["balanced"])
        self.assertEqual(run["difference"], "0")


class TestG2SignsTheRecordNotTheItemList(WorkflowFixture):
    def setUp(self):
        super().setUp()
        for role, org in (("ehs_lead", EPC_ORG), ("consent_holder", UTIL_ORG)):
            projects.set_party(self.store, self.admin, self.pid, role, {
                "organisation_id": org,
                "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
                "delegation_ref": DELEGATION})

    def sign_g2(self, who, role, record_id=None, **kw):
        args = {"release_ref": "REL-G2", "gate": "G2",
                "items": list(dr.GATES["G2"]["items"]),
                "evidence_ref": "G2 evidence (fictional)", "signer_role": role,
                "project_id": self.pid}
        if record_id is not False:
            args["evidence_items"] = [
                {"item": item, "ref": record_id, "kind": "workflow_record"}
                for item in dr.GATES["G2"]["items"]]
        args.update(kw)
        return dr.record_gate_evidence(self.store, who, **args)

    def test_g2_cannot_be_signed_on_item_names_alone(self):
        with self.assertRaises(ApiError) as caught:
            self.sign_g2(self.signatory, "contractor_signatory", record_id=False)
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(caught.exception.extra["required_items"],
                         list(dr.GATES["G2"]["items"]))

    def test_a_failing_record_cannot_be_cited(self):
        record = self.record()
        with self.assertRaises(ApiError) as caught:
            self.sign_g2(self.signatory, "contractor_signatory",
                         record["record_id"])
        self.assertEqual(caught.exception.code, "G2_EVIDENCE_INCOMPLETE")
        self.assertIn("a14_result", caught.exception.extra["failing_items"])
        self.assertEqual(caught.exception.extra["owners"],
                         ["contractor_signatory", "contractor_preparer"])

    def test_a_complete_record_is_cited_by_both_accountable_roles(self):
        record = complete_workflow(self.store, self.pid, self.batch_id)
        for who, role in ((self.signatory, "contractor_signatory"),
                          (self.preparer, "contractor_preparer")):
            signed = self.sign_g2(who, role, record["record_id"])
            self.assertEqual(signed["signer_role"], role)
            self.assertEqual({entry["ref"] for entry in signed["evidence_items"]},
                             {record["record_id"]})
            self.assertEqual(len(signed["evidence_items"]), 8)
        state = dr.release_state(self.store, self.admin, "REL-G2")
        self.assertNotIn("G2", state["missing_gates"])
        self.assertEqual({entry["ref"] for entry in state["gates"]["G2"]
                          ["evidence_items"]}, {record["record_id"]})

    def test_a_superseded_record_is_refused_with_the_current_one_named(self):
        first = complete_workflow(self.store, self.pid, self.batch_id)
        second = self.record()
        with self.assertRaises(ApiError) as caught:
            self.sign_g2(self.signatory, "contractor_signatory",
                         first["record_id"])
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_STALE")
        self.assertEqual(caught.exception.extra["current_record_id"],
                         second["record_id"])

    def test_g2_evidence_refuses_before_a_record_exists(self):
        with self.assertRaises(ApiError) as caught:
            workflow.g2_evidence(self.store, self.reviewer, self.pid)
        self.assertEqual(caught.exception.code, "G2_RECORD_MISSING")
        self.assertEqual(caught.exception.extra["required_items"],
                         list(workflow.G2_ITEMS))

    def test_the_snapshot_names_the_owners_of_a_failing_record(self):
        self.record()
        snapshot = workflow.workflow_snapshot(self.store, self.reviewer, self.pid)
        self.assertEqual(snapshot["next_reviewer"], "contractor_preparer")
        self.assertEqual(snapshot["next_task"]["action"],
                         "CLOSE_THE_FAILING_ACCEPTANCE")
        self.assertEqual(snapshot["next_task"]["owner_roles"],
                         ["contractor_preparer", "contractor_signatory"])

    def test_the_evidence_sheet_names_the_artefact_behind_each_item(self):
        record = complete_workflow(self.store, self.pid, self.batch_id)
        sheet = workflow.g2_evidence(self.store, self.reviewer, self.pid)
        self.assertEqual(sheet["record_id"], record["record_id"])
        self.assertEqual([item["item"] for item in sheet["items"]],
                         list(workflow.G2_ITEMS))
        self.assertEqual(sheet["nothing_checked"], ["a18_result"])
        self.assertEqual(sheet["signers"],
                         ["contractor_signatory", "contractor_preparer"])
        artefacts = {item["item"]: item["artefact"] for item in sheet["items"]}
        self.assertEqual(artefacts["field_mappings"],
                         workflow.current_field_mapping_set(
                             self.store, self.reviewer,
                             self.pid)["mapping_set_id"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
