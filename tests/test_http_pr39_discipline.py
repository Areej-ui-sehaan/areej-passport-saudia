"""PR-39 over HTTP: qualification, disclosure, applicable retention, enforcement.

The clock arithmetic is in ``test_http_pr39``; this file covers the parts A20
presumes — a recorded assessment, a reader-specific view, the retention version
that actually applied, and a disposal that preservation refuses.
"""
import unittest

from app.seed import ROHAN, UTIL_ORG
from tests.test_http_pr39 import Pr39HttpFixture


class TestQualificationOverHttp(Pr39HttpFixture):
    def test_an_incident_is_qualified_over_the_wire(self):
        status, incident = self.raise_incident()
        self.assertEqual(status, 201, incident)
        self.assertEqual(incident["qualification_state"], "UNDETERMINED")
        status, body = self.call(
            "POST", f"/v1/incidents/{incident['incident_id']}/qualify",
            {"state": "QUALIFYING", "criteria": ["UNAUTHORISED_ACCESS"],
             "basis_ref": "CERT-In advisory AD-2 (fictional)."},
            token=self.admin_tok)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["qualification_state"], "QUALIFYING")
        self.assertEqual(body["due_at"], incident["due_at"])
        status, history = self.call(
            "GET", f"/v1/incidents/{incident['incident_id']}/qualifications",
            token=self.records_tok)
        self.assertEqual(status, 200, history)
        self.assertEqual(len(history["items"]), 1)

    def test_a_qualifying_assessment_without_a_criterion_is_named(self):
        status, incident = self.raise_incident()
        status, body = self.call(
            "POST", f"/v1/incidents/{incident['incident_id']}/qualify",
            {"state": "QUALIFYING", "criteria": []}, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "CRITERION_REQUIRED")

    def test_a_no_duty_decision_allows_the_closure_and_an_unassessed_one_does_not(self):
        status, first = self.raise_incident()
        status, body = self.call(
            "POST", f"/v1/incidents/{first['incident_id']}/close",
            {"closure_ref": "Closure CN-40 (fictional)"}, token=self.admin_tok)
        self.assertEqual(status, 409, body)
        self.assertEqual(body["code"], "NOTIFICATION_MISSING")
        self.assertIn("RECORD_A_NOT_QUALIFYING_ASSESSMENT", body["next_actions"])
        self.call("POST", f"/v1/incidents/{first['incident_id']}/qualify",
                  {"state": "NOT_QUALIFYING",
                   "basis_ref": "Spam, no compromise (fictional)."},
                  token=self.admin_tok)
        status, closed = self.call(
            "POST", f"/v1/incidents/{first['incident_id']}/close",
            {"closure_ref": "Closure CN-41 (fictional)"}, token=self.admin_tok)
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["closure_kind"], "NO_DUTY")
        self.assertEqual(closed["qualification_state"], "NOT_QUALIFYING")


class TestDisclosureOverHttp(Pr39HttpFixture):
    def setUp(self):
        super().setUp()
        # A reviewer sees the clock and the assessment, not notes or references.
        self.narrow_tok = self.dev_token(ROHAN, UTIL_ORG)

    def test_the_matrix_is_published_as_data(self):
        status, body = self.call("GET", "/v1/incidents/disclosure-matrix",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["roles"]["field_reporter"], ["PUBLIC_CLOCK"])
        self.assertEqual(len(body["roles"]["records_officer"]), 5)
        self.assertIn("PUBLIC_CLOCK", body["classes"])

    def test_a_reader_only_receives_what_their_role_allows(self):
        status, incident = self.raise_incident(note="Phishing mail (fictional).")
        status, full = self.call("GET", f"/v1/incidents/{incident['incident_id']}",
                                 token=self.records_tok)
        self.assertEqual(status, 200, full)
        self.assertTrue(full["complete"])
        status, narrow = self.call(
            "GET", f"/v1/incidents/{incident['incident_id']}",
            token=self.narrow_tok)
        self.assertEqual(status, 200, narrow)
        self.assertFalse(narrow["complete"])
        self.assertNotIn("note", narrow)
        withheld = {item["field_class"] for item in narrow["redactions"]}
        self.assertIn("NOTE", withheld)
        self.assertIn("incident_id", narrow)

    def test_the_listing_is_scoped_and_says_what_it_withheld(self):
        status, incident = self.raise_incident()
        status, listed = self.call("GET", "/v1/incidents", token=self.narrow_tok)
        self.assertEqual(status, 200, listed)
        self.assertTrue(listed["disclosure"]["scoped_to_actor"])
        row = next(item for item in listed["items"]
                   if item["incident_id"] == incident["incident_id"])
        self.assertIn("NOTE", row["withheld_classes"])


class TestRetentionAndDisposalOverHttp(Pr39HttpFixture):
    def test_the_versions_and_the_applicable_declaration_are_listed(self):
        status, body = self.call("GET", "/v1/retention/log-obligations",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual({row["version"] for row in body["versions"]}, {1})
        self.assertEqual(body["as_of_declaration"]["resolution"],
                         "IN_FORCE_AT_INSTANT")

    def test_a_declaration_carries_an_effective_date(self):
        status, body = self.call(
            "POST", "/v1/retention/log-obligations",
            {"log_class": "security_log", "days": 200,
             "basis_ref": "Note SL-5 (fictional).",
             "effective_from": "2026-06-01T00:00:00+05:30"},
            token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["version"], 2)
        self.assertEqual(body["effective_from"], "2026-05-31T18:30:00Z")
        status, listed = self.call("GET", "/v1/retention/log-obligations",
                                   token=self.records_tok)
        self.assertEqual([row["version"] for row in listed["versions"]
                          if row["log_class"] == "security_log"], [1, 2])

    def test_a_disposal_is_refused_while_an_incident_preserves_the_class(self):
        status, incident = self.raise_incident()
        self.assertEqual(status, 201)
        status, body = self.call(
            "POST", "/v1/retention/log-disposals",
            {"log_class": "security_log",
             "basis_ref": "Routine clear-out (fictional)."},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "PRESERVATION_ACTIVE")
        self.assertEqual([item["incident_id"]
                          for item in body["blocking_incidents"]],
                         [incident["incident_id"]])
        status, listed = self.call("GET", "/v1/retention/log-disposals",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual([row["outcome"] for row in listed["items"]], ["REFUSED"])

    def test_a_disposal_after_every_window_is_taken(self):
        self.raise_incident()
        status, body = self.call(
            "POST", "/v1/retention/log-disposals",
            {"log_class": "security_log",
             "basis_ref": "Windows closed (fictional).",
             "at": "2028-01-01T00:00:00Z"}, token=self.records_tok)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["outcome"], "TAKEN")


class TestMinimisationOverHttp(Pr39HttpFixture):
    def test_a_note_with_personal_data_is_refused_at_collection(self):
        status, body = self.call(
            "POST", "/v1/incidents",
            {"kind": "cyber", "noticed_at": self.noticed_at(),
             "note": "Reporter is asha.preparer@epc.example."},
            token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NOTE_NOT_MINIMAL")
        self.assertEqual(body["matched_classes"], ["EMAIL_ADDRESS"])
        self.assertNotIn("asha.preparer", body["message"])

    def test_the_scan_publishes_the_collection_rules(self):
        status, body = self.call("GET", "/v1/data-protection/minimisation",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["collection_rules"]["refusal_code"],
                         "NOTE_NOT_MINIMAL")
        self.assertIn("EMAIL_ADDRESS", body["collection_rules"]["note_patterns"])


if __name__ == "__main__":
    unittest.main()
