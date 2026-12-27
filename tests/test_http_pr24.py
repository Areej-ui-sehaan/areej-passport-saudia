"""PR-24..PR-28 HTTP contract: exports, offline verification, retention,
disclosure reviews and exit delivery over the documented surface.

Fixture state is built through domain helpers; the asserted surface is HTTP:
status codes, JSON-serialisable bodies and the refusal codes.
"""
import base64
import json

from app import projects
from app.seed import ASHA, EPC_ORG, FARAH, KABIR, MEERA, ROHAN, UTIL_ORG
from tests.support import actor, project_id
from tests.test_http_api import HttpFixture

DEV_ORG = "ORG-DEV-DEMO"
CUSTODIAN = {"organisation_id": UTIL_ORG, "role": "UTILITY_CUSTODIAN"}
CONTRACTOR = {"organisation_id": EPC_ORG, "role": "CONTRACTOR_RECORDS"}


class Pr24HttpFixture(HttpFixture):
    def setUp(self):
        super().setUp()
        self.pid = project_id(self.store)
        admin = actor(self.store, FARAH)
        projects.set_party(self.store, admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, admin, self.pid, "consent_holder", {
            "organisation_id": DEV_ORG,
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, admin, self.pid, "designated_reviewer", {
            "organisation_id": UTIL_ORG, "person_id": KABIR,
            "delegation_ref": "Utility records delegation (fictional)"})
        self.records_tok = self.dev_token(KABIR, UTIL_ORG)
        self.admin_tok = self.dev_token(FARAH, EPC_ORG)
        self.officer_tok = self.dev_token(MEERA, UTIL_ORG)
        self.preparer_tok = self.dev_token(ASHA, EPC_ORG)

    def build_export(self, **body):
        body.setdefault("profile", "FULL")
        status, package = self.call("POST", f"/v1/projects/{self.pid}/exports",
                                    body, token=self.records_tok)
        self.assertEqual(status, 201, package)
        return package


class TestExportOverHttp(Pr24HttpFixture):
    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-28")

    def test_export_bundle_and_verification_round_trip(self):
        package = self.build_export()
        status, body = self.call("GET", f"/v1/exports/{package['package_id']}",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertNotIn("files", body)
        self.assertEqual(body["content_digest"], package["content_digest"])

        status, bundle = self.call(
            "GET", f"/v1/exports/{package['package_id']}/bundle",
            token=self.records_tok)
        self.assertEqual(status, 200, bundle)
        self.assertIn("index.json", bundle["files"])
        raw = base64.b64decode(bundle["files"]["index.json"])
        self.assertEqual(json.loads(raw)["content_digest"],
                         package["content_digest"])
        self.assertEqual(bundle["verifier_version"], "bp-verify/1.0")

        status, verified = self.call(
            "POST", f"/v1/exports/{package['package_id']}/verify", {},
            token=self.records_tok)
        self.assertEqual(status, 200, verified)
        self.assertEqual(verified["outcome"], "INDETERMINATE_TRUST")
        status, listed = self.call(
            "GET", f"/v1/exports/{package['package_id']}/verifications",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["items"][0]["outcome"], "INDETERMINATE_TRUST")

        status, exports = self.call("GET", f"/v1/projects/{self.pid}/exports",
                                    token=self.records_tok)
        self.assertEqual(status, 200, exports)
        self.assertTrue(exports["items"])

    def test_concealed_unknown_and_bad_cutoff(self):
        status, body = self.call("GET", "/v1/exports/PKG-GHOST",
                                 token=self.records_tok)
        self.assertEqual(status, 404, body)
        self.assertEqual(body["code"], "NOT_FOUND")
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/exports",
            {"as_of_seq": 10 ** 9}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "CUTOFF_NOT_COMMITTED")

    def test_export_requires_mfa_and_the_right_action(self):
        weak = self.dev_token(KABIR, UTIL_ORG, mfa=False)
        status, body = self.call("POST", f"/v1/projects/{self.pid}/exports",
                                 {}, token=weak)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "MFA_REQUIRED")
        status, body = self.call("POST", f"/v1/projects/{self.pid}/exports",
                                 {}, token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        self.assertIn(body["code"], {"ACTION_NOT_PERMITTED", "OUT_OF_SCOPE"})

    def test_redacted_derivative_requires_authority(self):
        original = self.build_export()
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/exports",
            {"profile": "REDACTED",
             "derivative_of_package_id": original["package_id"]},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")


class TestDisclosureOverHttp(Pr24HttpFixture):
    def test_public_authority_review_and_derivative(self):
        original = self.build_export()
        status, body = self.call(
            "POST", f"/v1/exports/{original['package_id']}/disclosure-reviews",
            {"purpose": "PUBLIC_AUTHORITY",
             "designated_reviewer_person": KABIR,
             "designated_reviewer_org": UTIL_ORG,
             "categories": ["CONTACT_DETAILS"]}, token=self.officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, review = self.call(
            "POST", f"/v1/exports/{original['package_id']}/disclosure-reviews",
            {"purpose": "PUBLIC_AUTHORITY",
             "authority_ref": "RTI Act 2005 s.10 (fictional)",
             "designated_reviewer_person": KABIR,
             "designated_reviewer_org": UTIL_ORG,
             "categories": ["CONTACT_DETAILS"]}, token=self.officer_tok)
        self.assertEqual(status, 201, review)
        status, body = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/derivative", {},
            token=self.officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DISCLOSURE_NOT_APPROVED")
        status, body = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN}, token=self.officer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "NOT_THE_DESIGNATED_REVIEWER")
        status, body = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN}, token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "approved")
        status, derivative = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/derivative", {},
            token=self.officer_tok)
        self.assertEqual(status, 201, derivative)
        self.assertEqual(derivative["profile"], "REDACTED")
        self.assertFalse(derivative["claims_original_completeness"])

    def test_field_classifications_listing(self):
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/field-classifications",
            token=self.records_tok)
        self.assertEqual(status, 200, body)
        by_field = {row["field_ref"]: row["classification"]
                    for row in body["items"]}
        self.assertEqual(by_field["person.email"], "restricted")
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/field-classifications",
            {"field_ref": "hold.issuer_ref", "classification": "shared",
             "reason": "Stop source", "authority_ref": "Schedule (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 201, body)


class TestRetentionOverHttp(Pr24HttpFixture):
    def test_schedules_holds_and_retrieval(self):
        status, schedule = self.call(
            "POST", f"/v1/projects/{self.pid}/retention-schedules",
            {"record_class": "CASE_RECORD", "trigger_kind": "RECORDED",
             "minimum_days": 30,
             "basis_ref": "Pilot schedule (fictional)"}, token=self.records_tok)
        self.assertEqual(status, 201, schedule)
        self.assertEqual(schedule["minimum_days"], 30)
        status, listed = self.call(
            "GET", f"/v1/projects/{self.pid}/retention-schedules",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["items"][0]["id"], schedule["id"])
        batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id",
            (self.pid,))["id"]
        status, hold = self.call(
            "POST", f"/v1/projects/{self.pid}/preservation-holds",
            {"scope_ref": batch_id, "record_class": "CASE_RECORD",
             "reason": "Preservation request (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 201, hold)
        status, body = self.call(
            "POST", f"/v1/preservation-holds/{hold['id']}/release",
            {"reason": "Contractor release"}, token=self.admin_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "FOREIGN_RETENTION_HOLD")
        status, body = self.call(
            "POST", f"/v1/preservation-holds/{hold['id']}/release",
            {"reason": "Owner release"}, token=self.records_tok)
        self.assertEqual(status, 200, body)
        status, body = self.call(
            "POST", f"/v1/batches/{batch_id}/disposition-requests",
            {"request_kind": "CONTRACT_CANCELLATION",
             "reason": "Cancelled during a stop (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 201, body)
        self.assertIn(body["outcome"], {"AUTHORISED", "RETAINED"})
        status, obligations = self.call(
            "GET", f"/v1/batches/{batch_id}/retention-obligations",
            token=self.records_tok)
        self.assertEqual(status, 200, obligations)
        status, retrieval = self.call("GET", f"/v1/batches/{batch_id}/retrieval",
                                      token=self.records_tok)
        self.assertEqual(status, 200, retrieval)
        self.assertTrue(retrieval["retrievable"])


class TestExitOverHttp(Pr24HttpFixture):
    def test_delivery_acceptance_closure_and_custodian_verification(self):
        status, delivery = self.call(
            "POST", f"/v1/projects/{self.pid}/exit-deliveries",
            {"destinations": [CUSTODIAN, CONTRACTOR],
             "verifier_ref": "bp-verify/1.0 (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 201, delivery)
        self.assertEqual(len(delivery["destinations"]), 2)
        status, listed = self.call(
            "GET", f"/v1/projects/{self.pid}/exit-deliveries",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        status, body = self.call(
            "POST", f"/v1/exit-deliveries/{delivery['id']}/accept",
            {"acceptance_ref": "Contractor accepting utility copy",
             "destination_role": "UTILITY_CUSTODIAN"}, token=self.admin_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "NOT_A_DESTINATION")
        status, body = self.call(
            "POST", f"/v1/exit-deliveries/{delivery['id']}/accept",
            {"acceptance_ref": "Utility receipt (fictional)",
             "destination_role": "UTILITY_CUSTODIAN"}, token=self.records_tok)
        self.assertEqual(status, 200, body)
        status, body = self.call(
            "POST", f"/v1/exit-deliveries/{delivery['id']}/deactivate",
            {"deactivation_ref": "Billing closure (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DELIVERY_NOT_ACCEPTED")
        status, body = self.call(
            "POST", f"/v1/exit-deliveries/{delivery['id']}/accept",
            {"acceptance_ref": "Contractor receipt (fictional)",
             "destination_role": "CONTRACTOR_RECORDS"}, token=self.admin_tok)
        self.assertEqual(status, 200, body)
        status, closed = self.call(
            "POST", f"/v1/exit-deliveries/{delivery['id']}/deactivate",
            {"deactivation_ref": "Billing closure (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["status"], "account_closed")
        status, verified = self.call(
            "POST", f"/v1/exit-deliveries/{delivery['id']}/verify", {},
            token=self.records_tok)
        self.assertEqual(status, 200, verified)
        self.assertTrue(verified["account_closed"])
        self.assertEqual(verified["outcome"], "INDETERMINATE_TRUST")
        status, body = self.call(
            "GET", f"/v1/exit-deliveries/{delivery['id']}", token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["deactivation_ref"], "Billing closure (fictional)")

    def test_exit_requires_mfa_and_both_destinations(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/exit-deliveries",
            {"destinations": [CUSTODIAN]}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DESTINATIONS_REQUIRED")
        weak = self.dev_token(KABIR, UTIL_ORG, mfa=False)
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/exit-deliveries",
            {"destinations": [CUSTODIAN, CONTRACTOR]}, token=weak)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "MFA_REQUIRED")
        status, body = self.call("GET", "/v1/exit-deliveries/EXD-GHOST",
                                 token=self.records_tok)
        self.assertEqual(status, 404, body)
