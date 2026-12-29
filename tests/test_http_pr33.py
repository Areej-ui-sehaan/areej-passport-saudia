"""PR-33 over HTTP: the instrument routes, the determination, the chain.

A14 is a reviewer's workflow, not a report: record the historical order, see it
refused, record the documented determination by document, see the dimension
move.  These tests drive exactly that through the API.
"""
import unittest

from app import authority
from tests.support import ROHAN, actor, current_version_id, seeded_store
from tests.test_http_pr31 import Pr31HttpFixture
from app.seed import EPC_ORG, MEERA

STREAM = "INDUSTRIAL_COMMISSIONING"
PARCEL = "PLOT-DEMO-9 (fictional, Rabale)"


class TestInstrumentRoutes(Pr31HttpFixture):
    def setUp(self):
        super().setUp()
        self.vid = current_version_id(self.store)
        self.officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")

    def record(self, **body):
        body.setdefault("profile_version_id", self.vid)
        body.setdefault("issuer_ref", "MPCB-style issuer (fictional)")
        body.setdefault("instrument_type", "CTO")
        body.setdefault("source_ref", "Consent O-3 (fictional)")
        body.setdefault("holder_org_id", EPC_ORG)
        body.setdefault("parcel_ref", PARCEL)
        body.setdefault("phase", "PHASE-1")
        body.setdefault("point_ref", "P-2")
        body.setdefault("stream_category", STREAM)
        body.setdefault("jurisdiction", "IN-MH (fictional)")
        body.setdefault("validity_mode", "fixed")
        body.setdefault("printed_valid_from", "2026-01-01")
        body.setdefault("printed_valid_to", "2027-12-31")
        return self.call("POST", "/v1/instruments", body, token=self.officer_tok)

    def test_an_instrument_round_trips_with_its_scope_and_validity(self):
        status, inst = self.record()
        self.assertEqual(status, 201, inst)
        self.assertEqual(inst["scope"]["jurisdiction"], "IN-MH (fictional)")
        self.assertEqual(inst["scope"]["holder_org_id"], EPC_ORG)
        self.assertEqual(inst["scope"]["parcel_ref"], PARCEL)
        self.assertEqual(inst["validity"]["reason"], "WITHIN_PRINTED_VALIDITY")
        self.assertTrue(inst["recorder_is_not_issuer"])
        status, fetched = self.call("GET", f"/v1/instruments/{inst['id']}",
                                    token=self.officer_tok)
        self.assertEqual(status, 200, fetched)
        self.assertEqual(fetched["id"], inst["id"])

    def test_a_blank_expiry_is_recorded_but_never_passes(self):
        status, inst = self.record(printed_valid_to=None)
        self.assertEqual(status, 201, inst)
        self.assertEqual(inst["validity"]["state"], "failed")
        self.assertEqual(inst["validity"]["reason"], "BLANK_EXPIRY_NEVER_PASSES")

    def test_an_unknown_holder_is_refused(self):
        status, body = self.record(holder_org_id="ORG-GHOST-DEMO")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "HOLDER_UNKNOWN")

    def test_a_successor_marks_its_predecessor_and_the_chain_reads_back(self):
        _, first = self.record()
        status, second = self.record(supersedes_id=first["id"],
                                     source_ref="Consent O-3 revised (fictional)")
        self.assertEqual(status, 201, second)
        status, previous = self.call("GET", f"/v1/instruments/{first['id']}",
                                     token=self.officer_tok)
        self.assertEqual(previous["instrument_status"], "superseded")
        status, chain = self.call("GET", f"/v1/instruments/{first['id']}/chain",
                                  token=self.officer_tok)
        self.assertEqual(status, 200, chain)
        self.assertEqual([s["id"] for s in chain["successors"]], [second["id"]])

    def test_superseding_from_another_issuer_is_refused(self):
        _, first = self.record()
        status, body = self.record(supersedes_id=first["id"],
                                   issuer_ref="Another issuer (fictional)")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "SUPERSEDES_DIFFERENT_ISSUER")

    def test_cancellation_requires_a_basis_and_is_recorded(self):
        _, inst = self.record()
        status, body = self.call(
            "POST", f"/v1/instruments/{inst['id']}/cancel", {},
            token=self.officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, cancelled = self.call(
            "POST", f"/v1/instruments/{inst['id']}/cancel",
            {"basis_ref": "Cancellation letter C-4 (fictional)",
             "reason": "Issuer cancelled (fictional)."},
            token=self.officer_tok)
        self.assertEqual(status, 201, cancelled)
        self.assertEqual(cancelled["instrument_status"], "cancelled")
        self.assertEqual(cancelled["validity"]["reason"], "INSTRUMENT_CANCELLED")
        status, again = self.call(
            "POST", f"/v1/instruments/{inst['id']}/cancel",
            {"basis_ref": "Cancellation letter C-4 (fictional)"},
            token=self.officer_tok)
        self.assertEqual(status, 409, again)
        self.assertEqual(again["code"], "ALREADY_CANCELLED")

    def test_listing_requires_a_profile_version(self):
        status, body = self.call("GET", "/v1/instruments", token=self.officer_tok)
        self.assertEqual(status, 422, body)
        status, listed = self.call(
            "GET", f"/v1/instruments?profile_version_id={self.vid}",
            token=self.officer_tok)
        self.assertEqual(status, 200, listed)
        self.assertGreaterEqual(listed["visible_count"], 4)


class TestTheADeterminationWorkflow(Pr31HttpFixture):
    def setUp(self):
        super().setUp()
        self.vid = current_version_id(self.store)
        self.officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        _, self.expired = self.call("POST", "/v1/instruments", {
            "profile_version_id": self.vid,
            "issuer_ref": "MPCB-style issuer (fictional)",
            "instrument_type": "CTO",
            "source_ref": "Consent O-4 (fictional), expired on its face",
            "holder_org_id": EPC_ORG, "parcel_ref": PARCEL,
            "phase": "PHASE-1", "point_ref": "P-2",
            "stream_category": STREAM, "jurisdiction": "IN-MH (fictional)",
            "validity_mode": "fixed", "printed_valid_from": "2018-01-01",
            "printed_valid_to": "2019-12-31"}, token=self.officer_tok)
        self.call("POST", "/v1/findings", {
            "profile_version_id": self.vid, "decision": "satisfied",
            "instrument_id": self.expired["id"], "phase": "PHASE-1",
            "point_ref": "P-2", "stream_category": STREAM,
            "basis_ref": "O-4 clause 2 (fictional)", "obligation": "site"},
            token=self.officer_tok)

    def assess(self):
        return self.call("POST", "/v1/assessments", {
            "profile_version_id": self.vid, "stream_category": STREAM},
            token=self.officer_tok)

    def test_the_expired_order_is_refused_and_the_generic_rule_is_not_a_cure(self):
        status, out = self.assess()
        self.assertEqual(status, 201, out)
        codes = {r["code"] for r in out["reasons"]}
        self.assertIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED", codes)
        self.assertIn("GENERIC_RULE_NOT_A_SCOPE_DETERMINATION", codes)
        self.assertEqual(out["dimensions"]["site"]["outcome"], "UNKNOWN")
        expired = [i for i in out["instruments"]
                   if i["instrument_id"] == self.expired["id"]][0]
        self.assertEqual(expired["validity"]["reason"],
                         "EXPIRED_SCOPE_DETERMINATION_REQUIRED")

    def test_a_determination_without_a_document_is_refused(self):
        status, body = self.call("POST", "/v1/scope-determinations", {
            "profile_version_id": self.vid, "instrument_id": self.expired["id"],
            "basis_ref": ""}, token=self.officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DOCUMENTED_DETERMINATION_REQUIRES_BASIS")

    def test_a_documented_determination_moves_the_site_dimension(self):
        status, finding = self.call("POST", "/v1/scope-determinations", {
            "profile_version_id": self.vid, "instrument_id": self.expired["id"],
            "basis_ref": "Determination DET-H1: continuing validity confirmed "
                         "for PHASE-1 industrial stream (fictional)",
            "obligation": "site", "phase": "PHASE-1", "point_ref": "P-2",
            "stream_category": STREAM}, token=self.officer_tok)
        self.assertEqual(status, 201, finding)
        self.assertEqual(finding["basis_kind"], "documented_determination")
        status, out = self.assess()
        self.assertEqual(out["dimensions"]["site"]["outcome"], "SATISFIED")
        # This instrument is cured; the seeded historical order (a different
        # instrument, also expired on its face) still awaits its own
        # determination, which is exactly the point of scoping findings.
        mine = [i for i in out["instruments"]
                if i["instrument_id"] == self.expired["id"]][0]
        self.assertEqual(mine["validity"]["reason"],
                         "CONTINUING_VALIDITY_DETERMINED")
        self.assertIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED",
                      {r["code"] for r in out["reasons"]})

    def test_a_determination_for_another_profile_version_is_refused(self):
        other = authority.supersede_profile(
            self.store, actor(self.store, "PER-FARAH-DEMO"),
            self.store.q1("SELECT id FROM authority_profiles LIMIT 1")["id"],
            change_reason="Later version (fictional)")["versions"][-1]["id"]
        status, body = self.call("POST", "/v1/scope-determinations", {
            "profile_version_id": other, "instrument_id": self.expired["id"],
            "basis_ref": "Determination DET-H2 (fictional)"},
            token=self.officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DETERMINATION_WRONG_PROFILE_VERSION")

    def test_the_scope_dimensions_are_named_in_the_assessment(self):
        status, out = self.assess()
        self.assertIn("instruments", out)
        types = {i["instrument_type"] for i in out["instruments"]}
        self.assertIn("EXEMPTION", types)         # seeded, cancelled
        self.assertIn("CTO", types)
        self.assertTrue(any(i["is_exemption"] for i in out["instruments"]))
        self.assertEqual(out["jurisdiction"], "IN-MH (fictional)")


if __name__ == "__main__":
    unittest.main()
