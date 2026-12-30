"""PR-43 over HTTP: the core workflow record and the G2 gate that cites it.

The domain decides what a workflow record is; this file checks that the surface
exposes it with the same refusals — a mapping set that leaves a required field
unmapped, an acceptance that is not one of A14–A18, a G2 signature on item names
alone, and a signature citing a record whose items failed.
"""
import unittest

from app import decision_record as dr, projects, workflow
from app.seed import ASHA, EPC_ORG, FARAH, NIKHIL, UTIL_ORG
from tests.support import actor, complete_workflow
from tests.test_http_pr24 import Pr24HttpFixture

DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


class Pr43HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]
        self.preparer_tok = self.dev_token(ASHA, EPC_ORG)
        self.signatory_tok = self.dev_token(NIKHIL, EPC_ORG)

    def entries(self, fields=None):
        fields = fields or workflow.CANONICAL_FIELDS["passport"]
        return [{"source_field": f"col_{field}", "canonical_field": field,
                 "transform": "identity"} for field in fields]

    def post_mapping(self, token=None, **kw):
        body = {"source_system": "site-logger", "purpose": "passport",
                "entries": self.entries()}
        body.update(kw)
        return self.call("POST", f"/v1/projects/{self.pid}/field-mappings",
                         body, token=token or self.officer_tok)

    def post_workflow(self, token=None, **kw):
        body = {"batch_id": self.batch_id}
        body.update(kw)
        return self.call("POST", f"/v1/projects/{self.pid}/workflow", body,
                         token=token or self.officer_tok)

    def sign_g2(self, token, role, record_id=None):
        body = {"items": list(dr.GATES["G2"]["items"]),
                "evidence_ref": "G2 evidence (fictional)", "signer_role": role,
                "project_id": self.pid}
        if record_id is not None:
            body["evidence_items"] = [
                {"item": item, "ref": record_id, "kind": "workflow_record"}
                for item in dr.GATES["G2"]["items"]]
        return self.call("POST", "/v1/releases/REL-HTTP/gates/G2/evidence", body,
                         token=token)


class TestFieldMappingsOverHttp(Pr43HttpFixture):
    def test_a_complete_mapping_set_reports_full_coverage(self):
        status, mapping = self.post_mapping()
        self.assertEqual(status, 201, mapping)
        self.assertTrue(mapping["complete"])
        self.assertEqual(mapping["coverage"]["missing"], [])
        status, listed = self.call(
            "GET", f"/v1/projects/{self.pid}/field-mappings",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["mapping"]["mapping_set_id"],
                         mapping["mapping_set_id"])

    def test_a_gap_in_coverage_is_reported_rather_than_refused(self):
        fields = [field for field in workflow.CANONICAL_FIELDS["passport"]
                  if field != "started_at"]
        status, mapping = self.post_mapping(entries=self.entries(fields))
        self.assertEqual(status, 201, mapping)
        self.assertFalse(mapping["complete"])
        self.assertEqual(mapping["missing"], ["started_at"])

    def test_two_sources_for_one_field_are_refused_over_http(self):
        entries = self.entries() + [{"source_field": "col_dup",
                                     "canonical_field": "phase"}]
        status, body = self.post_mapping(entries=entries)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MAPPING_TARGET_DUPLICATE")

    def test_the_records_role_cannot_declare_a_mapping_set(self):
        status, body = self.post_mapping(token=self.records_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")


class TestTheWorkflowRecordOverHttp(Pr43HttpFixture):
    def test_a_record_is_posted_with_all_eight_items(self):
        status, record = self.post_workflow()
        self.assertEqual(status, 201, record)
        self.assertEqual([entry["item"] for entry in record["items"]],
                         list(workflow.G2_ITEMS))
        self.assertFalse(record["complete"])
        self.assertIn("a14_result", record["failing_items"])
        status, snapshot = self.call(
            "GET", f"/v1/projects/{self.pid}/workflow", token=self.records_tok)
        self.assertEqual(status, 200, snapshot)
        self.assertEqual(snapshot["record"]["record_id"], record["record_id"])

    def test_g2_evidence_is_refused_while_an_item_fails(self):
        status, record = self.post_workflow()
        self.assertEqual(status, 201, record)
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/workflow/g2", token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G2_EVIDENCE_INCOMPLETE")
        self.assertIn("a14_result", body["failing_items"])
        self.assertEqual(body["owners"],
                         ["contractor_preparer", "contractor_signatory"])

    def test_a_repaired_case_answers_with_the_refs_to_cite(self):
        complete_workflow(self.store, self.pid, self.batch_id)
        status, evidence = self.call(
            "GET", f"/v1/projects/{self.pid}/workflow/g2", token=self.records_tok)
        self.assertEqual(status, 200, evidence)
        self.assertEqual([item["item"] for item in evidence["items"]],
                         list(workflow.G2_ITEMS))
        self.assertEqual({item["ref"] for item in evidence["items"]},
                         {evidence["record_id"]})
        self.assertEqual(evidence["nothing_checked"], ["a18_result"])

    def test_an_unknown_acceptance_is_refused_over_http(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/workflow/acceptances/A19",
            {}, token=self.officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ACCEPTANCE_UNKNOWN")
        self.assertEqual(body["allowed"], ["A14", "A15", "A16", "A17", "A18"])

    def test_one_acceptance_can_be_run_on_its_own(self):
        status, result = self.call(
            "POST", f"/v1/projects/{self.pid}/workflow/acceptances/A17",
            {"batch_id": self.batch_id}, token=self.officer_tok)
        self.assertEqual(status, 201, result)
        self.assertEqual(result["acceptance"], "A17")
        self.assertEqual(result["verdict"], "PASS", result["failed"])
        self.assertGreater(result["checked"], 0)

    def test_the_reconciliation_is_readable_on_its_own(self):
        status, run = self.call(
            "POST", f"/v1/projects/{self.pid}/reconciliation",
            {"batch_id": self.batch_id}, token=self.officer_tok)
        self.assertEqual(status, 201, run)
        self.assertTrue(run["balanced"], run["identities"])
        self.assertEqual(run["difference"], "0")

    def test_the_effective_date_tests_are_readable_on_their_own(self):
        status, run = self.call(
            "POST", f"/v1/projects/{self.pid}/workflow/effective-date-tests",
            {}, token=self.officer_tok)
        self.assertEqual(status, 201, run)
        self.assertEqual(run["verdict"], "PASS", run["failed"])
        self.assertIn("printed_validity_includes_its_last_day",
                      {test["name"] for test in run["tests"]})


class TestG2OverHttpCitesTheRecord(Pr43HttpFixture):
    def setUp(self):
        super().setUp()
        admin = actor(self.store, FARAH)
        for role, org in (("ehs_lead", EPC_ORG), ("consent_holder", UTIL_ORG)):
            projects.set_party(self.store, admin, self.pid, role, {
                "organisation_id": org,
                "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
                "delegation_ref": DELEGATION})

    def test_g2_without_a_citation_is_refused(self):
        status, body = self.sign_g2(self.signatory_tok, "contractor_signatory")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(body["required_items"], list(dr.GATES["G2"]["items"]))

    def test_a_failing_record_cannot_be_cited_over_http(self):
        status, record = self.post_workflow()
        self.assertEqual(status, 201, record)
        status, body = self.sign_g2(self.signatory_tok, "contractor_signatory",
                                    record["record_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G2_EVIDENCE_INCOMPLETE")
        self.assertIn("a14_result", body["failing_items"])

    def test_a_complete_record_is_signed_by_both_roles(self):
        complete_workflow(self.store, self.pid, self.batch_id)
        # Posting again re-runs the items against the repaired case and
        # supersedes the fixture record; the gate cites the current one.
        status, current = self.post_workflow()
        self.assertEqual(status, 201, current)
        self.assertTrue(current["complete"], current["failing_items"])
        self.assertEqual(current["version"], 2)
        for token, role in ((self.signatory_tok, "contractor_signatory"),
                            (self.preparer_tok, "contractor_preparer")):
            with self.subTest(role=role):
                status, signed = self.sign_g2(token, role, current["record_id"])
                self.assertEqual(status, 201, signed)
                self.assertEqual(len(signed["evidence_items"]), 8)
                self.assertEqual({entry["ref"]
                                  for entry in signed["evidence_items"]},
                                 {current["record_id"]})
        status, state = self.call("GET", "/v1/releases/REL-HTTP",
                                  token=self.admin_tok)
        self.assertEqual(status, 200, state)
        self.assertNotIn("G2", state["missing_gates"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
