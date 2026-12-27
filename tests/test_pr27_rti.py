"""PR-27 amendment (PRD 23, RTI Act 2005 ss.8, 10 and 11): the exemptions a
public-authority release relies on, the severability decision, and the
third-party notice, representation and confidentiality mark.

Acceptance carried forward: a limited export removes restricted contact
details and hidden metadata; public-authority disclosures go to the
designated reviewer under applicable procedures.  This file pins the procedure
the PRD names in the same row — exemptions, severability and third parties.
"""
import json
from datetime import timedelta

from app import disclosure, export_package
from app.errors import ApiError
from app.seed import EPC_ORG, FARAH, KABIR, UTIL_ORG
from tests.support import actor
from tests.test_pr27_disclosure import AUTHORITY, CATEGORIES, DisclosureFixture


class RtiFixture(DisclosureFixture):
    def request(self, **kw):
        kw.setdefault("purpose", "PUBLIC_AUTHORITY")
        kw.setdefault("authority_ref", AUTHORITY)
        kw.setdefault("designated_reviewer_person", KABIR)
        kw.setdefault("designated_reviewer_org", UTIL_ORG)
        kw.setdefault("categories", list(CATEGORIES))
        if "exemptions" not in kw:
            kw["exemptions"] = [
                {"category": "CONTACT_DETAILS", "clause": "8(1)(j)",
                 "basis": "Personal contact details (fictional)"},
                {"category": "HIDDEN_METADATA", "clause": "8(1)(d)",
                 "basis": "Commercial confidence in device facts (fictional)"},
                {"category": "ORIGINAL_BYTES", "clause": "8(1)(d)",
                 "basis": "Third-party commercial material (fictional)"},
            ]
        return disclosure.request_disclosure(
            self.store, self.officer, self.original["package_id"], **kw)

    def third_party(self, organisation_id=EPC_ORG):
        return actor(self.store, FARAH) if organisation_id == EPC_ORG else None

    def represent(self, review, *, outcome="NO_OBJECTION", **kw):
        kw.setdefault("representation_ref", "Third-party reply (fictional)")
        kw.setdefault("basis", "Commercial confidence (fictional)")
        return disclosure.record_third_party_representation(
            self.store, actor(self.store, FARAH), review["id"], EPC_ORG,
            outcome=outcome, **kw)

    def waive(self, review):
        return disclosure.waive_third_party_notice(
            self.store, actor(self.store, FARAH), review["id"], EPC_ORG,
            reason="Written waiver (fictional)")


class TestExemptions(RtiFixture):
    def test_public_authority_request_must_name_an_exemption_per_category(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(exemptions=[])
        self.assertEqual(ctx.exception.code, "EXEMPTION_REQUIRED")
        self.assertEqual(set(ctx.exception.extra["categories"]),
                         set(CATEGORIES))
        self.assertIn("8(1)(j)", ctx.exception.extra["allowed_clauses"])

    def test_exemption_clause_and_basis_are_validated(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(exemptions=[
                {"category": "CONTACT_DETAILS", "clause": "because",
                 "basis": "Unsupported clause (fictional)"}])
        self.assertEqual(ctx.exception.code, "RTI_CLAUSE_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            self.request(exemptions=[
                {"category": "CONTACT_DETAILS", "clause": "8(1)(j)", "basis": ""}])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.request(exemptions=[{"category": "NOT_A_CATEGORY",
                                      "clause": "8(1)(j)",
                                      "basis": "Out of scope (fictional)"}])
        self.assertEqual(ctx.exception.code, "EXEMPTION_NOT_IN_SCOPE")
        with self.assertRaises(ApiError) as ctx:
            self.request(exemptions=[
                {"category": "CONTACT_DETAILS", "clause": "8(1)(j)", "basis": "a"},
                {"category": "CONTACT_DETAILS", "clause": "8(1)(d)", "basis": "b"}])
        self.assertEqual(ctx.exception.code, "EXEMPTION_DUPLICATED")

    def test_public_interest_override_releases_instead_of_withholding(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(exemptions=[
                {"category": "CONTACT_DETAILS", "clause": "8(1)(j)",
                 "basis": "Personal details (fictional)",
                 "public_interest_override": True, "override_basis": ""}])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        review = self.request(exemptions=[
            {"category": "CONTACT_DETAILS", "clause": "8(1)(j)",
             "basis": "Personal details (fictional)",
             "public_interest_override": True,
             "override_basis": "Larger public interest under s.8(2) (fictional)"},
            {"category": "HIDDEN_METADATA", "clause": "8(1)(d)",
             "basis": "Commercial confidence (fictional)"},
            {"category": "ORIGINAL_BYTES", "clause": "8(1)(d)",
             "basis": "Third-party material (fictional)"}])
        self.assertNotIn("CONTACT_DETAILS", review["categories"])
        self.assertEqual(review["released_by_override"], ["CONTACT_DETAILS"])
        exemptions = {row["category"]: row for row in review["exemptions"]}
        self.assertEqual(exemptions["CONTACT_DETAILS"]["public_interest_override"], 1)
        self.assertIn("8(2)", exemptions["CONTACT_DETAILS"]["override_basis"])
        self.approve(review)
        package = disclosure.build_derivative(self.store, self.officer, review["id"])
        index = json.loads(package["files"]["index.json"])
        withheld = {entry["category"] for entry in index["scope"]["omissions"]}
        self.assertNotIn("CONTACT_DETAILS", withheld)
        self.assertIn("HIDDEN_METADATA", withheld)

    def test_exemptions_are_visible_on_the_review_and_listing(self):
        review = self.request()
        listed = disclosure.list_exemptions(
            self.store, self.records, review["id"])
        self.assertEqual({row["clause"] for row in listed}, {"8(1)(j)", "8(1)(d)"})
        stored = disclosure.get_review(self.store, self.records, review["id"])
        self.assertEqual(len(stored["exemptions"]), 3)
        self.assertTrue(all(row["basis"] for row in stored["exemptions"]))


class TestSeverability(RtiFixture):
    def test_severability_is_derived_from_what_is_withheld(self):
        review = self.request()
        approved = self.approve(review)
        self.assertEqual(approved["severability"], "PARTIAL_RELEASE")
        basis = approved["decision_basis"]
        self.assertEqual(basis["severability_clause"], "10")
        # A review that withholds nothing is a full release.
        clean = self.request(categories=[], exemptions=[])
        self.assertEqual(self.approve(clean)["severability"], "FULL_RELEASE")

    def test_severability_must_match_the_omissions(self):
        review = self.request()
        with self.assertRaises(ApiError) as ctx:
            self.approve(review, severability="FULL_RELEASE")
        self.assertEqual(ctx.exception.code, "SEVERABILITY_MISMATCH")
        clean = self.request(categories=[], exemptions=[])
        with self.assertRaises(ApiError) as ctx:
            self.approve(clean, severability="PARTIAL_RELEASE")
        self.assertEqual(ctx.exception.code, "SEVERABILITY_MISMATCH")
        with self.assertRaises(ApiError) as ctx:
            self.approve(self.request(), severability="SOMETIMES")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")

    def test_withholding_the_whole_record_needs_a_reason_severance_failed(self):
        review = self.request()
        with self.assertRaises(ApiError) as ctx:
            self.approve(review, severability="WITHHELD_IN_FULL")
        self.assertEqual(ctx.exception.code, "SEVERABILITY_REASON_REQUIRED")
        approved = self.approve(
            review, severability="WITHHELD_IN_FULL",
            severability_refusal="The whole record is one exempt file (fictional)")
        self.assertEqual(approved["severability"], "WITHHELD_IN_FULL")
        self.assertIn("one exempt file", approved["severability_refusal"])


class TestThirdPartyProcedure(RtiFixture):
    def test_notice_creates_a_representation_window(self):
        review = self.request(third_parties=[EPC_ORG])
        self.assertEqual(review["third_party_procedure"], "NOTICE_SERVED")
        self.assertEqual(len(review["third_parties"]), 1)
        row = review["third_parties"][0]
        self.assertEqual(row["organisation_id"], EPC_ORG)
        self.assertTrue(row["notice_ref"].startswith("RTI s.11 notice"))
        self.assertTrue(row["notice_served_at"])
        self.assertTrue(row["representation_due_at"])
        # s.11(2): the served party has ten days to represent.
        from app.util import parse_instant
        window = (parse_instant(row["representation_due_at"], "due")
                  - parse_instant(row["notice_served_at"], "served"))
        self.assertEqual(window, timedelta(days=10))
        with self.assertRaises(ApiError) as ctx:
            self.approve(review)
        self.assertEqual(ctx.exception.code, "THIRD_PARTY_WINDOW_OPEN")
        self.assertEqual(ctx.exception.extra["organisation_id"], EPC_ORG)
        self.assertEqual(ctx.exception.extra["representation_due_at"],
                         row["representation_due_at"])

    def test_only_the_served_organisation_answers_the_notice(self):
        review = self.request(third_parties=[EPC_ORG])
        with self.assertRaises(ApiError) as ctx:
            disclosure.record_third_party_representation(
                self.store, self.records, review["id"], EPC_ORG,
                representation_ref="Utility speaking for the contractor",
                outcome="NO_OBJECTION")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "NOT_THE_THIRD_PARTY")
        self.represent(review)
        with self.assertRaises(ApiError) as ctx:
            self.represent(review)
        self.assertEqual(ctx.exception.code, "REPRESENTATION_ALREADY_RECORDED")
        with self.assertRaises(ApiError) as ctx:
            self.represent(self.request(third_parties=[EPC_ORG]),
                           outcome="OBJECTION", basis="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_a_representation_opens_the_decision(self):
        review = self.request(third_parties=[EPC_ORG])
        representation = self.represent(review)
        self.assertEqual(representation["representation_outcome"], "NO_OBJECTION")
        self.assertTrue(representation["responded_at"])
        approved = self.approve(review)
        self.assertEqual(approved["status"], "approved")
        outcomes = approved["decision_basis"]["third_party_outcomes"]
        self.assertEqual(outcomes, [{"organisation_id": EPC_ORG,
                                     "outcome": "NO_OBJECTION",
                                     "confidentiality_mark": False}])

    def test_a_written_waiver_also_opens_the_decision(self):
        review = self.request(third_parties=[EPC_ORG])
        waived = self.waive(review)
        self.assertEqual(waived["representation_outcome"], "WAIVED")
        self.assertIn("waiver", waived["waived_reason"].lower())
        self.assertEqual(self.approve(review)["status"], "approved")
        with self.assertRaises(ApiError) as ctx:
            disclosure.waive_third_party_notice(
                self.store, actor(self.store, FARAH),
                self.request(third_parties=[EPC_ORG])["id"], EPC_ORG, reason="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_an_objection_is_answered_on_the_statute_not_by_the_mark(self):
        review = self.request(third_parties=[EPC_ORG])
        self.represent(review, outcome="OBJECTION",
                       basis="Commercial confidence under s.8(1)(d) (fictional)",
                       confidentiality_mark=True)
        with self.assertRaises(ApiError) as ctx:
            self.approve(review)
        self.assertEqual(ctx.exception.code, "OBJECTION_OVERRIDE_REQUIRED")
        self.assertEqual(ctx.exception.extra["objecting_organisations"], [EPC_ORG])
        self.assertIn("8(2)", ctx.exception.extra["allowed_clauses"])
        # A mark is neither a veto nor a release: it must be recorded with a
        # clause-based treatment.
        with self.assertRaises(ApiError) as ctx:
            self.approve(review, override_clause="8(2)",
                         override_basis="Larger public interest (fictional)")
        self.assertEqual(ctx.exception.code, "MARK_IS_NOT_A_DECISION")
        self.assertEqual(ctx.exception.extra["marked_organisations"], [EPC_ORG])
        approved = self.approve(
            review, override_clause="8(2)",
            override_basis="Larger public interest in the stop direction "
                           "(fictional)",
            mark_treatment="MARK_RECORDED_NOT_DETERMINATIVE")
        self.assertEqual(approved["status"], "approved")
        basis = approved["decision_basis"]
        self.assertEqual(basis["override_clause"], "8(2)")
        self.assertIn("Larger public interest", basis["override_basis"])
        self.assertEqual(basis["mark_treatment"],
                         "MARK_RECORDED_NOT_DETERMINATIVE")
        self.assertEqual(basis["third_party_clause"], "11")

    def test_mark_superseded_by_clause_needs_the_clause(self):
        review = self.request(third_parties=[EPC_ORG])
        self.represent(review, outcome="OBJECTION",
                       basis="Commercial confidence under s.8(1)(d) (fictional)",
                       confidentiality_mark=True)
        # A clause-based override is what makes the treatment lawful.
        approved = self.approve(review, override_clause="8(2)",
                                override_basis="Public interest (fictional)",
                                mark_treatment="MARK_SUPERSEDED_BY_CLAUSE")
        self.assertEqual(approved["mark_treatment"], "MARK_SUPERSEDED_BY_CLAUSE")

    def test_third_parties_must_be_project_parties_other_than_the_requester(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(third_parties=["ORG-GHOST"])
        self.assertEqual(ctx.exception.code, "THIRD_PARTY_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            self.request(third_parties=[UTIL_ORG])
        self.assertEqual(ctx.exception.code, "THIRD_PARTY_IS_REVIEWER")
        with self.assertRaises(ApiError) as ctx:
            self.request(third_parties=[self.officer.acting_org_id])
        self.assertIn(ctx.exception.code,
                      {"THIRD_PARTY_IS_REQUESTER", "THIRD_PARTY_IS_REVIEWER"})

    def test_reviewer_capacity_follows_the_purpose(self):
        public = self.request()
        self.assertEqual(public["reviewer_capacity"],
                         "PUBLIC_INFORMATION_OFFICER")
        shared = self.request(purpose="SHARED_REVIEW", authority_ref="",
                              categories=["CONTACT_DETAILS"], exemptions=[])
        self.assertEqual(shared["reviewer_capacity"], "RECORDS_OFFICER")
        self.assertEqual(shared["third_party_procedure"], "NONE_RECORDED")
        self.assertIn(EPC_ORG, shared["third_parties_detected"])


class TestOriginalUnchanged(RtiFixture):
    """PRD 23 lifecycle: "Original remains unchanged." A review and a
    derivative add a limited package; they never rewrite the source."""

    def test_a_derivative_leaves_the_original_intact_and_reproducible(self):
        before = export_package.get_package(self.store, self.records,
                                            self.original["package_id"])
        digest_before = before["content_digest"]
        review = self.request()
        self.approve(review)
        package = disclosure.build_derivative(
            self.store, self.officer, review["id"],
            as_of_seq=self.original["as_of_seq"])
        after = export_package.get_package(self.store, self.records,
                                           self.original["package_id"])
        self.assertEqual(after["content_digest"], digest_before)
        self.assertEqual(after["completeness"], "ORIGINAL_COMPLETE")
        self.assertTrue(after["claims_original_completeness"])
        self.assertNotEqual(package["content_digest"], digest_before)
        self.assertFalse(package["claims_original_completeness"])
        # The same approved review reproduces the same limited content.
        again = disclosure.build_derivative(
            self.store, self.officer, review["id"],
            as_of_seq=self.original["as_of_seq"])
        self.assertEqual(again["content_digest"], package["content_digest"])
        self.assertEqual(
            export_package.get_package(self.store, self.records,
                                       self.original["package_id"])
            ["content_digest"], digest_before)
