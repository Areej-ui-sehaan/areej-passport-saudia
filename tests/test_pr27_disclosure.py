"""PR-27 restricted, shared and releasable fields (ADR 31, acceptance A09).

Acceptance: a limited export removes restricted contact details and hidden
metadata; public-authority disclosures go to the designated reviewer under
the applicable procedure.
"""
import json

from app import disclosure, export_package, holds, projects, verify
from app.errors import ApiError
from app.seed import FARAH, KABIR, MEERA, ROHAN, UTIL_ORG
from tests.test_pr24_export import ExportFixture

AUTHORITY = "RTI Act 2005 s.10 severability (fictional)"
CONTACT = "Duty phone P-2 (fictional)"
EMAIL = "asha.preparer@epc.example"
CATEGORIES = ["CONTACT_DETAILS", "HIDDEN_METADATA", "ORIGINAL_BYTES"]
#: The RTI exemption each withheld category relies on (PRD 23, amendment).
EXEMPTIONS = [
    {"category": "CONTACT_DETAILS", "clause": "8(1)(j)",
     "basis": "Personal contact details with no public activity (fictional)"},
    {"category": "HIDDEN_METADATA", "clause": "8(1)(d)",
     "basis": "Commercial confidence in device facts (fictional)"},
    {"category": "ORIGINAL_BYTES", "clause": "8(1)(d)",
     "basis": "Third-party commercial material (fictional)"},
]


class DisclosureFixture(ExportFixture):
    def setUp(self):
        super().setUp()
        projects.set_party(self.store, self.admin, self.pid, "designated_reviewer", {
            "organisation_id": UTIL_ORG, "person_id": KABIR,
            "delegation_ref": "Utility records delegation (fictional)"})
        self.hold = holds.record_hold(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, scope_type="BATCH",
            kind="reported_direction", source="call",
            concern_text="Verbal stop (fictional)", contact_ref=CONTACT,
            occurred_at="2026-12-20T09:00:00+00:00")
        self.original = self.build()

    def request(self, **kw):
        kw.setdefault("purpose", "PUBLIC_AUTHORITY")
        kw.setdefault("authority_ref", AUTHORITY)
        kw.setdefault("designated_reviewer_person", KABIR)
        kw.setdefault("designated_reviewer_org", UTIL_ORG)
        kw.setdefault("categories", list(CATEGORIES))
        if "exemptions" not in kw:
            kw["exemptions"] = [dict(item) for item in EXEMPTIONS
                                if item["category"] in kw["categories"]]
        return disclosure.request_disclosure(
            self.store, self.officer, self.original["package_id"], **kw)

    def approve(self, review, **kw):
        kw.setdefault("decision", "APPROVED")
        kw.setdefault("decision_ref", "Utility review note (fictional)")
        kw.setdefault("second_check_person", ROHAN)
        return disclosure.decide_disclosure(self.store, self.records,
                                            review["id"], **kw)


class TestRegister(DisclosureFixture):
    def test_default_register_separates_restricted_shared_releasable(self):
        rows = disclosure.list_field_classifications(self.store, self.records,
                                                     self.pid)
        by_field = {row["field_ref"]: row["classification"] for row in rows}
        self.assertEqual(by_field["person.email"], "restricted")
        self.assertEqual(by_field["batch.opening_litres"], "shared")
        self.assertEqual(by_field["decision.external_ref"], "releasable")
        self.assertIn("hold.contact_ref", by_field)

    def test_new_classification_is_recorded_and_conflicts_refuse(self):
        created = disclosure.define_field_classification(
            self.store, self.records, self.pid, field_ref="hold.issuer_ref",
            classification="shared", reason="Stop direction source",
            authority_ref="Records schedule (fictional)")
        self.assertFalse(created["duplicate"])
        again = disclosure.define_field_classification(
            self.store, self.records, self.pid, field_ref="hold.issuer_ref",
            classification="shared", reason="Stop direction source",
            authority_ref="Records schedule (fictional)")
        self.assertTrue(again["duplicate"])
        with self.assertRaises(ApiError) as ctx:
            disclosure.define_field_classification(
                self.store, self.records, self.pid, field_ref="hold.issuer_ref",
                classification="restricted", reason="Changed mind",
                authority_ref="Records schedule (fictional)")
        self.assertEqual(ctx.exception.code, "CLASSIFICATION_CONFLICT")
        with self.assertRaises(ApiError) as ctx:
            disclosure.define_field_classification(
                self.store, self.records, self.pid, field_ref="nofield",
                classification="shared", reason="x", authority_ref="y")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")

    def test_classification_requires_basis_and_authority(self):
        with self.assertRaises(ApiError) as ctx:
            disclosure.define_field_classification(
                self.store, self.records, self.pid, field_ref="hold.reason",
                classification="restricted", reason="", authority_ref="Basis")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            disclosure.define_field_classification(
                self.store, self.records, self.pid, field_ref="hold.reason",
                classification="restricted", reason="Basis")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")


class TestDisclosureProcedure(DisclosureFixture):
    def test_public_authority_request_needs_procedure_and_reviewer(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(authority_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.request(purpose="SOMETHING")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        with self.assertRaises(ApiError) as ctx:
            self.request(designated_reviewer_person=MEERA)
        self.assertEqual(ctx.exception.code, "REVIEWER_CANNOT_BE_REQUESTER")
        with self.assertRaises(ApiError) as ctx:
            self.request(designated_reviewer_person=ROHAN)
        self.assertEqual(ctx.exception.code, "NOT_THE_DESIGNATED_REVIEWER")
        review = self.request()
        self.assertEqual(review["status"], "requested")
        self.assertEqual(review["designated_reviewer_person"], KABIR)
        self.assertEqual(review["categories"], CATEGORIES)
        self.assertEqual(review["reviewer_capacity"],
                         "PUBLIC_INFORMATION_OFFICER")
        self.assertEqual({row["clause"] for row in review["exemptions"]},
                         {"8(1)(j)", "8(1)(d)"})

    def test_reviewer_must_belong_to_the_receiving_organisation(self):
        with self.assertRaises(ApiError) as ctx:
            disclosure.request_disclosure(
                self.store, self.officer, self.original["package_id"],
                purpose="PUBLIC_AUTHORITY", authority_ref=AUTHORITY,
                categories=["CONTACT_DETAILS"],
                exemptions=[{"category": "CONTACT_DETAILS", "clause": "8(1)(j)",
                             "basis": "Personal details (fictional)"}],
                designated_reviewer_person=FARAH,
                designated_reviewer_org="ORG-DEV-DEMO")
        self.assertEqual(ctx.exception.code, "PERSON_ORG_MISMATCH")

    def test_decision_is_the_designated_reviewers_act(self):
        review = self.request()
        with self.assertRaises(ApiError) as ctx:
            disclosure.decide_disclosure(
                self.store, self.officer, review["id"], decision="APPROVED",
                decision_ref="Self-approval attempt", second_check_person=ROHAN)
        self.assertEqual(ctx.exception.code, "NOT_THE_DESIGNATED_REVIEWER")
        with self.assertRaises(ApiError) as ctx:
            self.approve(review, decision_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.approve(review, second_check_person=None)
        self.assertEqual(ctx.exception.code, "SECOND_CHECK_REQUIRED")
        with self.assertRaises(ApiError) as ctx:
            self.approve(review, second_check_person=MEERA)
        self.assertEqual(ctx.exception.code, "SECOND_CHECK_NOT_INDEPENDENT")
        approved = self.approve(review)
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["second_check_person"], ROHAN)
        with self.assertRaises(ApiError) as ctx:
            self.approve(review)
        self.assertEqual(ctx.exception.code, "REVIEW_ALREADY_DECIDED")

    def test_derivative_requires_an_approved_review(self):
        review = self.request()
        with self.assertRaises(ApiError) as ctx:
            disclosure.build_derivative(self.store, self.officer, review["id"])
        self.assertEqual(ctx.exception.code, "DISCLOSURE_NOT_APPROVED")
        self.approve(review)
        package = disclosure.build_derivative(self.store, self.officer,
                                              review["id"])
        self.assertEqual(package["profile"], "REDACTED")
        stored = disclosure.get_review(self.store, self.records, review["id"])
        self.assertEqual(stored["derivative_package_id"], package["package_id"])


class TestLimitedExport(DisclosureFixture):
    def approved_derivative(self):
        review = self.request()
        self.approve(review)
        return disclosure.build_derivative(self.store, self.officer,
                                           review["id"],
                                           as_of_seq=self.original["as_of_seq"])

    def test_full_package_contains_the_contact_details_a_derivative_drops(self):
        packed = b"\n".join(self.original["files"].values())
        self.assertIn(EMAIL.encode(), packed)
        self.assertIn(CONTACT.encode(), packed)

    def test_derivative_removes_restricted_contacts_and_hidden_metadata(self):
        package = self.approved_derivative()
        packed = b"\n".join(package["files"].values())
        for secret in (EMAIL.encode(), CONTACT.encode(),
                       b"asha.preparer", b"rohan.reviewer@utility.example"):
            self.assertNotIn(secret, packed)
        case = package["files"]["case/case.json"].decode()
        self.assertIn("[WITHHELD]", case)
        self.assertIn('"email": "[WITHHELD]"', case)
        self.assertIn('"contact_ref": "[WITHHELD]"', case)
        self.assertIn('"device_facts": "[WITHHELD]"', case)
        index = package["index"]
        withheld = [e for e in index["entries"] if e["inclusion"] == "withheld"]
        self.assertTrue(withheld)
        self.assertTrue(all(e["category"] == "ORIGINAL_BYTES" for e in withheld))
        scope = package["files"]["readable/scope.md"].decode()
        self.assertIn(AUTHORITY, scope)
        self.assertIn("signed derivative", scope)

    def test_derivative_verification_is_limited_scope_not_verified(self):
        package = self.approved_derivative()
        events = json.loads(package["files"]["events/events.json"].decode())
        result = verify.verify_files(
            package["files"], trust_policy=self.policy(package),
            witnessed_checkpoint={"seq": package["as_of_seq"],
                                  "digest": events["journal_head_digest"]})
        self.assertEqual(result["verdicts"]["scope"], "limited")
        self.assertEqual(result["outcome"], "LIMITED_BY_SCOPE")
        self.assertFalse(package["claims_original_completeness"])

    def test_unapproved_omission_category_is_refused(self):
        review = self.request(categories=["CONTACT_DETAILS"])
        self.approve(review)
        with self.assertRaises(ApiError) as ctx:
            export_package.build_package(
                self.store, self.officer, project_id=self.pid,
                batch_id=self.batch["id"], profile="REDACTED",
                derivative_of_package_id=self.original["package_id"],
                redaction_categories=["ORIGINAL_BYTES"],
                disclosure_review_id=review["id"])
        self.assertEqual(ctx.exception.code, "OMISSION_NOT_AUTHORISED")
