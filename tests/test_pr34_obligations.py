"""PR-34 / A15: site, network and destination obligations, and three supports.

The row asks that the three obligations be evaluated independently; that a
standing basis, an event-specific decision and a verified inapplicability be
supported *separately*; and that a no-discharge restriction outrank a positive
reply. A15 supplies the negative fixture (membership, connection, a domestic STP
document, no industrial scope) and the positive one (a verified prohibition that
holds the case while every reason stays in the record).

The point of "separately" is visible in the assertions: a class-wide standing
basis and a single event's refusal live in the same dimension and produce
different outcomes, and neither can be inferred from the other.
"""
import unittest

from app import authority
from app.errors import ApiError
from app.seed import EPC_ORG, ISSUER_ORG
from tests.support import MEERA, ROHAN, actor, seeded_store

STREAM = "INDUSTRIAL_COMMISSIONING"
PARCEL = "PLOT-DEMO-9 (fictional, Rabale)"
EVENT = "EVT-T1 (fictional)"


class ObligationFixture(unittest.TestCase):
    def setUp(self):
        from app.seed import FARAH
        self.store = seeded_store()
        # Work on a fresh profile version so the seeded A15/PR-33 fixture does
        # not colour the codes under test.
        profile = self.store.q1("SELECT id FROM authority_profiles LIMIT 1")
        self.version_id = authority.supersede_profile(
            self.store, actor(self.store, FARAH), profile["id"],
            change_reason="PR-34 test version (fictional)")["versions"][-1]["id"]
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)

    # -- helpers ----------------------------------------------------------
    def doc(self, actor_=None, **kw):
        who = actor_ or self.reviewer
        kw.setdefault("kind", "standing_basis")
        kw.setdefault("issuer_ref", "CETP operator (fictional)")
        kw.setdefault("source_ref", "Standing acceptance (fictional)")
        kw.setdefault("obligation", "destination")
        kw.setdefault("point_ref", "P-2")
        kw.setdefault("stream_category", STREAM)
        kw.setdefault("verified", True)
        return authority.record_evidence_doc(
            self.store, who, profile_version_id=self.version_id, **kw)

    def finding(self, decision="satisfied", **kw):
        kw.setdefault("obligation", "destination")
        kw.setdefault("basis_ref", "Source text (fictional)")
        kw.setdefault("phase", "PHASE-1")
        kw.setdefault("point_ref", "P-2")
        kw.setdefault("stream_category", STREAM)
        return authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision=decision, **kw)

    def assess(self, **kw):
        kw.setdefault("stream_category", STREAM)
        return authority.evaluate(self.store, self.reviewer,
                                  profile_version_id=self.version_id, **kw)

    def codes(self, **kw):
        return {r["code"] for r in self.assess(**kw)["reasons"]}


class TestTheThreeObligationsAreIndependent(ObligationFixture):
    def test_one_dimension_can_be_satisfied_while_the_others_are_not(self):
        inst = self.instrument()
        self.finding(instrument_id=inst["id"], obligation="site",
                     basis_ref="Site consent (fictional)")
        out = self.assess()
        self.assertEqual(out["dimensions"]["site"]["outcome"], "SATISFIED")
        self.assertEqual(out["dimensions"]["network"]["outcome"], "UNKNOWN")
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "UNKNOWN")
        self.assertEqual(out["status"], "REVIEW_REQUIRED")

    def test_each_missing_dimension_is_named_with_its_own_code(self):
        out = self.assess()
        codes = {r["code"] for r in out["reasons"]}
        self.assertIn("NETWORK_BASIS_MISSING", codes)
        self.assertIn("DESTINATION_BASIS_MISSING", codes)

    def test_a_dimension_satisfied_by_one_support_keeps_its_own_mode(self):
        inst = self.instrument()
        self.finding(instrument_id=inst["id"], obligation="network",
                     basis_ref="Network agreement (fictional)")
        out = self.assess()
        self.assertEqual(out["dimensions"]["network"]["mode"], "RECORDED_BASIS")
        self.assertEqual(out["supports"]["network"], ["RECORDED_BASIS"])

    # -- instrument helper -------------------------------------------------
    def instrument(self):
        return authority.record_instrument(
            self.store, self.officer, profile_version_id=self.version_id,
            issuer_ref="MPCB-style issuer (fictional)", instrument_type="CTO",
            source_ref="Consent T-1 (fictional)", holder_org_id=EPC_ORG,
            parcel_ref=PARCEL, phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM, jurisdiction="IN-MH (fictional)",
            validity_mode="fixed", printed_valid_from="2026-01-01",
            printed_valid_to="2027-12-31")


class TestAStandingBasis(ObligationFixture):
    def test_a_verified_standing_basis_satisfies_its_obligation(self):
        doc = self.doc(kind="standing_basis", event_class="COMMISSIONING_DISCHARGE")
        out = self.assess()
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "SATISFIED")
        self.assertEqual(out["dimensions"]["destination"]["mode"], "STANDING_BASIS")
        self.assertEqual(out["dimensions"]["destination"]["supports"],
                         [{"mode": "STANDING_BASIS", "source": doc["id"],
                           "source_kind": "evidence_doc",
                           "event_class": "COMMISSIONING_DISCHARGE"}])

    def test_an_unverified_standing_basis_satisfies_nothing(self):
        self.doc(kind="standing_basis", verified=False)
        out = self.assess()
        self.assertIn("STANDING_BASIS_UNVERIFIED",
                      {r["code"] for r in out["reasons"]})
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "UNKNOWN")

    def test_a_standing_basis_outside_its_window_satisfies_nothing(self):
        self.doc(kind="standing_basis", valid_from="2020-01-01",
                 valid_to="2020-12-31")
        out = self.assess()
        self.assertIn("STANDING_BASIS_OUT_OF_WINDOW",
                      {r["code"] for r in out["reasons"]})
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "UNKNOWN")

    def test_a_standing_basis_for_another_stream_does_not_cover_this_one(self):
        self.doc(kind="standing_basis", stream_category="DOMESTIC_SEWAGE")
        out = self.assess()
        self.assertIn("DOCUMENT_SCOPE_MISMATCH",
                      {r["code"] for r in out["reasons"]})
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "UNKNOWN")

    def test_the_recorder_cannot_verify_their_own_document(self):
        doc = self.doc(actor_=self.officer, kind="standing_basis", verified=False)
        with self.assertRaises(ApiError) as caught:
            authority.verify_evidence_doc(self.store, self.officer, doc["id"])
        self.assertEqual(caught.exception.code, "VERIFIER_MUST_DIFFER")

    def test_an_independent_officer_can_verify_it(self):
        doc = self.doc(kind="standing_basis", verified=False)
        verified = authority.verify_evidence_doc(self.store, self.officer,
                                                 doc["id"], note="Read (fictional).")
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["verified_by"], self.officer.person_id)
        out = self.assess()
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "SATISFIED")
        self.assertEqual(out["dimensions"]["destination"]["mode"], "STANDING_BASIS")


class TestAnEventSpecificDecision(ObligationFixture):
    def decision_doc(self, **kw):
        kw.setdefault("kind", "event_decision")
        kw.setdefault("event_ref", EVENT)
        kw.setdefault("event_outcome", "accepted")
        kw.setdefault("source_ref", "Event acceptance (fictional)")
        return self.doc(**kw)

    def test_an_accepted_event_decision_satisfies_only_that_event(self):
        doc = self.decision_doc()
        self.assertEqual(self.assess(event_ref=EVENT)["dimensions"]["destination"]
                         ["mode"], "EVENT_SPECIFIC_DECISION")
        other = self.assess(event_ref="EVT-T2 (fictional)")
        self.assertIn("EVENT_DECISION_OTHER_EVENT",
                      {r["code"] for r in other["reasons"]})
        self.assertEqual(other["dimensions"]["destination"]["outcome"], "UNKNOWN")
        self.assertEqual(doc["event_ref"], EVENT)

    def test_an_event_decision_cannot_be_applied_without_naming_an_event(self):
        self.decision_doc()
        out = self.assess()
        self.assertIn("EVENT_REFERENCE_REQUIRED",
                      {r["code"] for r in out["reasons"]})
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "UNKNOWN")

    def test_a_refusal_outranks_a_standing_basis(self):
        self.doc(kind="standing_basis", event_class="COMMISSIONING_DISCHARGE")
        self.decision_doc(event_outcome="refused")
        out = self.assess(event_ref=EVENT)
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "REFUSED")
        self.assertEqual(out["dimensions"]["destination"]["mode"],
                         "EVENT_SPECIFIC_REFUSAL")
        self.assertIn("destination", out["refused_dimensions"])
        self.assertEqual(out["status"], "REVIEW_REQUIRED")
        # The standing basis is still reported: the class does cover the event.
        self.assertEqual(out["supports"]["destination"], ["STANDING_BASIS"])

    def test_an_event_decision_needs_an_event_and_an_outcome(self):
        with self.assertRaises(ApiError) as caught:
            self.decision_doc(event_ref="")
        self.assertEqual(caught.exception.code, "EVENT_DECISION_REQUIRES_EVENT")
        with self.assertRaises(ApiError) as caught:
            self.decision_doc(event_outcome="")
        self.assertEqual(caught.exception.code, "EVENT_DECISION_REQUIRES_OUTCOME")
        with self.assertRaises(ApiError) as caught:
            self.decision_doc(event_outcome="maybe")
        self.assertEqual(caught.exception.code, "VALIDATION_FAILED")

    def test_only_an_event_decision_carries_an_event(self):
        with self.assertRaises(ApiError) as caught:
            self.doc(kind="standing_basis", event_ref=EVENT)
        self.assertEqual(caught.exception.code,
                         "EVENT_FIELDS_WITHOUT_EVENT_DECISION")

    def test_an_unverified_event_decision_satisfies_nothing(self):
        self.decision_doc(verified=False)
        out = self.assess(event_ref=EVENT)
        self.assertIn("EVENT_DECISION_UNVERIFIED",
                      {r["code"] for r in out["reasons"]})
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "UNKNOWN")


class TestAVerifiedInapplicability(ObligationFixture):
    def inapplicable(self, **kw):
        kw.setdefault("obligation", "network")
        kw.setdefault("basis_ref", "No network obligation arises here (fictional)")
        return self.finding(decision="verified_inapplicable", **kw)

    def test_a_recorded_inapplicability_proves_nothing_until_verified(self):
        finding = self.inapplicable()
        out = self.assess()
        self.assertIn("INAPPLICABILITY_UNVERIFIED",
                      {r["code"] for r in out["reasons"]})
        self.assertEqual(out["dimensions"]["network"]["outcome"], "UNKNOWN")
        self.assertEqual(finding["verification_status"], "recorded")

    def test_an_independent_officer_verifies_it_and_the_dimension_is_satisfied(self):
        finding = self.inapplicable()
        verified = authority.verify_inapplicability(
            self.store, actor(self.store, "PER-KABIR-DEMO"), finding["id"],
            note="Checked against the route (fictional).")
        self.assertEqual(verified["verification_status"], "verified")
        out = self.assess()
        self.assertEqual(out["dimensions"]["network"]["outcome"], "SATISFIED")
        self.assertEqual(out["dimensions"]["network"]["mode"],
                         "VERIFIED_INAPPLICABLE")

    def test_the_recorder_cannot_verify_their_own_inapplicability(self):
        finding = self.inapplicable()
        with self.assertRaises(ApiError) as caught:
            authority.verify_inapplicability(self.store, self.officer, finding["id"])
        self.assertEqual(caught.exception.code, "VERIFIER_MUST_DIFFER")

    def test_only_an_inapplicability_finding_can_be_verified(self):
        finding = self.finding(decision="satisfied")
        with self.assertRaises(ApiError) as caught:
            authority.verify_inapplicability(self.store, actor(self.store, "PER-KABIR-DEMO"),
                                             finding["id"])
        self.assertEqual(caught.exception.code, "NOT_AN_INAPPLICABILITY_FINDING")

    def test_verification_cannot_be_repeated(self):
        finding = self.inapplicable()
        verifier = actor(self.store, "PER-KABIR-DEMO")
        authority.verify_inapplicability(self.store, verifier, finding["id"])
        with self.assertRaises(ApiError) as caught:
            authority.verify_inapplicability(self.store, verifier, finding["id"])
        self.assertEqual(caught.exception.code, "ALREADY_VERIFIED")

    def test_inapplicability_is_not_a_positive_reply_to_something_else(self):
        self.inapplicable(obligation="network")
        verifier = actor(self.store, "PER-KABIR-DEMO")
        finding = self.store.q1(
            "SELECT id FROM scope_findings WHERE decision='verified_inapplicable' "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1")
        authority.verify_inapplicability(self.store, verifier, finding["id"])
        out = self.assess()
        self.assertEqual(out["dimensions"]["network"]["outcome"], "SATISFIED")
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "UNKNOWN")


class TestTheProhibitionOutranks(ObligationFixture):
    def inapplicable(self):
        finding = self.finding(decision="verified_inapplicable",
                               obligation="network",
                               basis_ref="No network obligation (fictional)")
        authority.verify_inapplicability(self.store, actor(self.store, "PER-KABIR-DEMO"),
                                         finding["id"])
        return finding

    def test_a_verified_prohibition_holds_a_fully_supported_case(self):
        inst = authority.record_instrument(
            self.store, self.officer, profile_version_id=self.version_id,
            issuer_ref="MPCB-style issuer (fictional)", instrument_type="CTO",
            source_ref="Consent T-2 (fictional)", holder_org_id=EPC_ORG,
            parcel_ref=PARCEL, phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM, jurisdiction="IN-MH (fictional)",
            validity_mode="fixed", printed_valid_from="2026-01-01",
            printed_valid_to="2027-12-31")
        for dim in ("site", "network"):
            self.finding(instrument_id=inst["id"], obligation=dim,
                         basis_ref=f"{dim} consent (fictional)")
        self.doc(kind="standing_basis")
        self.assertEqual(self.assess()["status"], "REQUIREMENTS_RECORDED")
        self.finding(decision="prohibited", obligation="destination",
                     basis_ref="No-discharge direction N-1 (fictional)")
        out = self.assess()
        self.assertEqual(out["dimensions"]["destination"]["outcome"], "PROHIBITED")
        self.assertEqual(out["status"], "HELD")

    def test_a_prohibition_outranks_a_verified_inapplicability(self):
        self.inapplicable()
        self.finding(decision="prohibited", obligation="network",
                     basis_ref="No-discharge direction N-2 (fictional)")
        out = self.assess()
        self.assertEqual(out["dimensions"]["network"]["outcome"], "PROHIBITED")
        self.assertEqual(out["status"], "HELD")

    def test_the_reasons_of_the_positive_reply_are_preserved_under_held(self):
        self.doc(kind="standing_basis")
        self.finding(decision="prohibited", obligation="destination",
                     basis_ref="No-discharge direction N-3 (fictional)")
        out = self.assess()
        codes = {r["code"] for r in out["reasons"]}
        self.assertIn("VERIFIED_PROHIBITION", codes)
        self.assertIn("NETWORK_BASIS_MISSING", codes)
        self.assertIn("SITE_BASIS_MISSING", codes)
        self.assertEqual(out["status"], "HELD")

    def test_an_unverified_prohibition_document_does_not_hold_the_case(self):
        self.doc(kind="prohibition", verified=False)
        out = self.assess()
        self.assertNotEqual(out["status"], "HELD")
        self.assertNotIn("VERIFIED_PROHIBITION_DOCUMENT",
                         {r["code"] for r in out["reasons"]})


class TestTheSeededA15Fixture(unittest.TestCase):
    """A15's own supply: membership, connection, a domestic STP document; keep
    REVIEW_REQUIRED; add a verified prohibition and preserve every reason."""

    def setUp(self):
        self.store = seeded_store()
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.version_id = self.store.q1(
            "SELECT id FROM authority_profile_versions ORDER BY version_no "
            "LIMIT 1")["id"]

    def assess(self):
        return authority.evaluate(self.store, self.reviewer,
                                  profile_version_id=self.version_id,
                                  stream_category=STREAM)

    def test_the_seed_carries_the_three_insufficient_documents(self):
        docs = {d["kind"] for d in self.store.q(
            "SELECT kind FROM evidence_docs WHERE profile_version_id=?",
            (self.version_id,))}
        self.assertLessEqual({"membership", "connection", "domestic_stp"}, docs)

    def test_the_seeded_case_stays_review_required(self):
        out = self.assess()
        self.assertEqual(out["status"], "REVIEW_REQUIRED")
        codes = {r["code"] for r in out["reasons"]}
        for code in ("MEMBERSHIP_NOT_STREAM_ACCEPTANCE",
                     "CONNECTION_WITHOUT_STREAM_SCOPE",
                     "DOMESTIC_DOCUMENT_NOT_INDUSTRIAL_SCOPE"):
            self.assertIn(code, codes)
        for dim in ("site", "network", "destination"):
            self.assertNotEqual(out["dimensions"][dim]["outcome"], "SATISFIED")

    def test_the_seed_shows_the_three_supports_separately(self):
        out = self.assess()
        codes = {r["code"] for r in out["reasons"]}
        self.assertIn("STANDING_BASIS_UNVERIFIED", codes)
        self.assertIn("EVENT_REFERENCE_REQUIRED", codes)
        self.assertIn("INAPPLICABILITY_UNVERIFIED", codes)
        self.assertEqual(out["supports"]["destination"], [])

    def test_a_verified_prohibition_holds_the_seeded_case_and_keeps_the_reasons(self):
        authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision="prohibited", phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM,
            basis_ref="No-discharge direction (fictional)")
        out = self.assess()
        self.assertEqual(out["status"], "HELD")
        codes = {r["code"] for r in out["reasons"]}
        for code in ("MEMBERSHIP_NOT_STREAM_ACCEPTANCE",
                     "CONNECTION_WITHOUT_STREAM_SCOPE",
                     "DOMESTIC_DOCUMENT_NOT_INDUSTRIAL_SCOPE",
                     "VERIFIED_PROHIBITION"):
            self.assertIn(code, codes)
        self.assertTrue(out["meaning"].endswith("filing."))


if __name__ == "__main__":
    unittest.main()
