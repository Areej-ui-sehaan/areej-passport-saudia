"""PR-34 over HTTP: the three supports, the refusal, and the prohibition.

A15 is a workflow: read the case, see REVIEW_REQUIRED with the three documents
named, get a prohibition verified, and watch HELD arrive with the reasons of the
positive reply still in the record.
"""
import unittest

from app import authority
from app.seed import EPC_ORG, MEERA
from tests.support import ROHAN, actor, current_version_id
from tests.test_http_pr31 import Pr31HttpFixture

STREAM = "INDUSTRIAL_COMMISSIONING"
KABIR = "PER-KABIR-DEMO"


class Pr34HttpFixture(Pr31HttpFixture):
    def setUp(self):
        super().setUp()
        self.officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        self.records_tok = self.dev_token(KABIR, "ORG-UTIL-DEMO")
        # A fresh profile version keeps the seeded A15/PR-33 fixture out of the
        # codes these tests assert on.
        self.vid = authority.supersede_profile(
            self.store, actor(self.store, "PER-FARAH-DEMO"),
            self.store.q1("SELECT id FROM authority_profiles LIMIT 1")["id"],
            change_reason="PR-34 HTTP test version (fictional)")["versions"][-1]["id"]

    def doc(self, **body):
        body.setdefault("profile_version_id", self.vid)
        body.setdefault("kind", "standing_basis")
        body.setdefault("issuer_ref", "CETP operator (fictional)")
        body.setdefault("source_ref", "Standing acceptance (fictional)")
        body.setdefault("obligation", "destination")
        body.setdefault("point_ref", "P-2")
        body.setdefault("stream_category", STREAM)
        body.setdefault("verified", True)
        return self.call("POST", "/v1/evidence-docs", body, token=self.officer_tok)

    def assess(self, **body):
        body.setdefault("profile_version_id", self.vid)
        body.setdefault("stream_category", STREAM)
        return self.call("POST", "/v1/assessments", body, token=self.officer_tok)


class TestTheThreeSupports(Pr34HttpFixture):
    def test_a_standing_basis_satisfies_the_destination(self):
        status, doc = self.doc()
        self.assertEqual(status, 201, doc)
        status, out = self.assess()
        self.assertEqual(status, 201, out)
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "SATISFIED")
        self.assertEqual(out["dimensions"]["destination"]["mode"], "STANDING_BASIS")
        self.assertEqual(out["supports"]["destination"], ["STANDING_BASIS"])

    def test_an_unverified_basis_is_reported_and_proves_nothing(self):
        status, doc = self.doc(verified=False)
        self.assertEqual(status, 201, doc)
        status, out = self.assess()
        self.assertIn("STANDING_BASIS_UNVERIFIED",
                      {r["code"] for r in out["reasons"]})
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "UNKNOWN")

    def test_an_independent_officer_verifies_the_basis_over_http(self):
        status, doc = self.doc(verified=False)
        status, body = self.call("POST", f"/v1/evidence-docs/{doc['id']}/verify",
                                 {"note": "Read (fictional)."},
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["verified"])
        self.assertEqual(body["verified_by"], KABIR)
        status, out = self.assess()
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "SATISFIED")

    def test_a_verified_event_decision_covers_one_event(self):
        status, doc = self.doc(kind="event_decision",
                               event_ref="EVT-H1 (fictional)",
                               event_outcome="accepted")
        self.assertEqual(status, 201, doc)
        status, out = self.assess(event_ref="EVT-H1 (fictional)")
        self.assertEqual(out["dimensions"]["destination"]["mode"],
                         "EVENT_SPECIFIC_DECISION")
        status, other = self.assess(event_ref="EVT-H2 (fictional)")
        self.assertIn("EVENT_DECISION_OTHER_EVENT",
                      {r["code"] for r in other["reasons"]})

    def test_a_refused_event_outranks_the_standing_basis(self):
        self.doc()
        self.doc(kind="event_decision", event_ref="EVT-H3 (fictional)",
                 event_outcome="refused")
        status, out = self.assess(event_ref="EVT-H3 (fictional)")
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "REFUSED")
        self.assertIn("destination", out["refused_dimensions"])
        self.assertEqual(out["status"], "REVIEW_REQUIRED")

    def test_an_event_decision_without_an_event_is_refused(self):
        status, body = self.doc(kind="event_decision")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "EVENT_DECISION_REQUIRES_EVENT")

    def test_a_recorded_inapplicability_needs_a_second_officer(self):
        status, finding = self.call("POST", "/v1/findings", {
            "profile_version_id": self.vid, "decision": "verified_inapplicable",
            "obligation": "network", "phase": "PHASE-1", "point_ref": "P-2",
            "stream_category": STREAM,
            "basis_ref": "No network obligation (fictional)"},
            token=self.officer_tok)
        self.assertEqual(status, 201, finding)
        status, out = self.assess()
        self.assertIn("INAPPLICABILITY_UNVERIFIED",
                      {r["code"] for r in out["reasons"]})
        status, body = self.call(
            "POST", f"/v1/findings/{finding['id']}/verify-inapplicability", {},
            token=self.officer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "VERIFIER_MUST_DIFFER")
        status, verified = self.call(
            "POST", f"/v1/findings/{finding['id']}/verify-inapplicability",
            {"note": "Checked (fictional)."}, token=self.records_tok)
        self.assertEqual(status, 200, verified)
        self.assertEqual(verified["verification_status"], "verified")
        status, out = self.assess()
        self.assertEqual(out["dimensions"]["network"]["outcome"], "SATISFIED")
        self.assertEqual(out["dimensions"]["network"]["mode"],
                         "VERIFIED_INAPPLICABLE")


class TestTheA15Workflow(Pr31HttpFixture):
    def setUp(self):
        super().setUp()
        self.officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        self.vid = current_version_id(self.store)

    def test_the_seeded_case_is_review_required_with_the_documents_named(self):
        status, out = self.call("POST", "/v1/assessments", {
            "profile_version_id": self.vid, "stream_category": STREAM},
            token=self.officer_tok)
        self.assertEqual(status, 201, out)
        self.assertEqual(out["status"], "REVIEW_REQUIRED")
        codes = {r["code"] for r in out["reasons"]}
        for code in ("MEMBERSHIP_NOT_STREAM_ACCEPTANCE",
                     "CONNECTION_WITHOUT_STREAM_SCOPE",
                     "DOMESTIC_DOCUMENT_NOT_INDUSTRIAL_SCOPE"):
            self.assertIn(code, codes)
        for dim in ("site", "network", "destination"):
            self.assertNotEqual(out["dimensions"][dim]["outcome"], "SATISFIED")

    def test_a_verified_prohibition_holds_the_case_and_keeps_every_reason(self):
        status, finding = self.call("POST", "/v1/findings", {
            "profile_version_id": self.vid, "decision": "prohibited",
            "phase": "PHASE-1", "point_ref": "P-2",
            "stream_category": STREAM,
            "basis_ref": "No-discharge direction (fictional)"},
            token=self.officer_tok)
        self.assertEqual(status, 201, finding)
        status, out = self.call("POST", "/v1/assessments", {
            "profile_version_id": self.vid, "stream_category": STREAM},
            token=self.officer_tok)
        self.assertEqual(out["status"], "HELD")
        codes = {r["code"] for r in out["reasons"]}
        for code in ("MEMBERSHIP_NOT_STREAM_ACCEPTANCE",
                     "CONNECTION_WITHOUT_STREAM_SCOPE",
                     "DOMESTIC_DOCUMENT_NOT_INDUSTRIAL_SCOPE",
                     "VERIFIED_PROHIBITION"):
            self.assertIn(code, codes)
        self.assertTrue(out["meaning"].endswith("filing."))
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "PROHIBITED")

    def test_the_seeded_supports_are_reported_separately(self):
        status, out = self.call("POST", "/v1/assessments", {
            "profile_version_id": self.vid, "stream_category": STREAM},
            token=self.officer_tok)
        codes = {r["code"] for r in out["reasons"]}
        self.assertIn("STANDING_BASIS_UNVERIFIED", codes)
        self.assertIn("EVENT_REFERENCE_REQUIRED", codes)
        self.assertIn("INAPPLICABILITY_UNVERIFIED", codes)
        self.assertEqual(out["event_ref"], "")


if __name__ == "__main__":
    unittest.main()
