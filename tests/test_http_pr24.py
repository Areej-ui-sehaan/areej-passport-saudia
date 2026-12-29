"""PR-24..PR-28 HTTP contract: exports, offline verification, retention,
disclosure reviews and exit delivery over the documented surface.

Fixture state is built through domain helpers; the asserted surface is HTTP:
status codes, JSON-serialisable bodies and the refusal codes.
"""
import base64
import json

from app import holds, projects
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
        self.assertEqual(body["release"], "pr-41")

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
             "categories": ["CONTACT_DETAILS"],
             "exemptions": [{"category": "CONTACT_DETAILS", "clause": "8(1)(j)",
                             "basis": "Personal contact details (fictional)"}]},
            token=self.officer_tok)
        self.assertEqual(status, 201, review)
        self.assertEqual(review["reviewer_capacity"],
                         "PUBLIC_INFORMATION_OFFICER")
        self.assertEqual(review["exemptions"][0]["clause"], "8(1)(j)")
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
        self.assertEqual(body["severability"], "PARTIAL_RELEASE")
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
             "instrument": "Pilot contract clause 7 (fictional)",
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
    def define_plan(self):
        return self.call(
            "POST", f"/v1/projects/{self.pid}/exit-plan",
            {"successor_org_id": UTIL_ORG,
             "transfer_responsibility": "Custodian keeps the verified copy "
                                        "(fictional)",
             "cost_responsibility": "Pilot contract bears exit cost (fictional)",
             "funding_ref": "Contract schedule 9 funding (fictional)"},
            token=self.records_tok)

    def test_exit_plan_is_defined_before_the_first_live_case(self):
        status, body = self.call("GET", f"/v1/projects/{self.pid}/exit-plan",
                                 token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "EXIT_PLAN_REQUIRED")
        self.assertEqual(body["next_actions"], ["DEFINE_EXIT_PLAN"])
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/exit-plan",
            {"transfer_responsibility": "Someone hands over something"},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, plan = self.define_plan()
        self.assertEqual(status, 201, plan)
        self.assertEqual(plan["status"], "active")
        self.assertEqual(plan["successor_org_id"], UTIL_ORG)
        status, fetched = self.call("GET", f"/v1/projects/{self.pid}/exit-plan",
                                    token=self.records_tok)
        self.assertEqual(status, 200, fetched)
        self.assertEqual(fetched["id"], plan["id"])
        # A revised plan supersedes the first without deleting it.
        status, second = self.call(
            "POST", f"/v1/projects/{self.pid}/exit-plan",
            {"successor_org_id": UTIL_ORG,
             "transfer_responsibility": "Revised hand-over (fictional)",
             "cost_responsibility": "Pilot contract bears exit cost (fictional)",
             "funding_ref": "Contract schedule 9 funding (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 201, second)
        self.assertEqual(second["supersedes_id"], plan["id"])
        status, fetched = self.call("GET", f"/v1/projects/{self.pid}/exit-plan",
                                    token=self.records_tok)
        self.assertEqual(fetched["id"], second["id"])
        status, horizon = self.call(
            "GET", f"/v1/projects/{self.pid}/retention-horizon",
            token=self.records_tok)
        self.assertEqual(status, 200, horizon)
        self.assertIn(horizon["basis"],
                      {"LONGEST_DATED_OBLIGATION", "NO_DATED_OBLIGATION"})

    def test_delivery_acceptance_closure_and_custodian_verification(self):
        status, plan = self.define_plan()
        self.assertEqual(status, 201, plan)
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/exit-deliveries",
            {"destinations": [CUSTODIAN, CONTRACTOR],
             "verifier_ref": "bp-verify/1.0 (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, delivery = self.call(
            "POST", f"/v1/projects/{self.pid}/exit-deliveries",
            {"destinations": [CUSTODIAN, CONTRACTOR],
             "verifier_ref": "bp-verify/1.0 (fictional)",
             "verifier_support_until": "2035-12-31"},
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
        self.assertEqual(closed["custodian_org_id"], UTIL_ORG)
        self.assertEqual(closed["verifier_support_until"], "2035-12-31T00:00:00Z")
        # Closure ends the billed organisation's sessions; it cannot re-verify
        # anything itself.
        status, body = self.call(
            "POST", f"/v1/exit-deliveries/{delivery['id']}/verify", {},
            token=self.admin_tok)
        self.assertEqual(status, 401, body)
        status, verified = self.call(
            "POST", f"/v1/exit-deliveries/{delivery['id']}/verify", {},
            token=self.records_tok)
        self.assertEqual(status, 200, verified)
        self.assertTrue(verified["account_closed"])
        self.assertEqual(verified["outcome"], "INDETERMINATE_TRUST")
        self.assertEqual(verified["custodian_org_id"], UTIL_ORG)
        self.assertTrue(verified["independence"]["designated_custodian"])
        self.assertEqual(verified["independence"]["post_closure_funding_ref"],
                         "Contract schedule 9 funding (fictional)")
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


class TestExportJobsOverHttp(Pr24HttpFixture):
    """PRD §17: the request yields a 202 job; entitlement is rechecked twice."""

    def request_job(self, **body):
        body.setdefault("purpose", "DISPUTE")
        status, job = self.call("POST", f"/v1/projects/{self.pid}/export-jobs",
                                body, token=self.records_tok)
        self.assertEqual(status, 202, job)
        return job

    def test_request_returns_a_queued_job_with_a_frozen_cutoff(self):
        job = self.request_job()
        self.assertTrue(job["id"].startswith("EXJ-"))
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["purpose"], "DISPUTE")
        self.assertEqual(job["audience"], [UTIL_ORG])
        self.assertEqual(job["profile"], "FULL")
        self.assertEqual(job["download_count"], 0)
        self.assertIsInstance(job["as_of_seq"], int)
        status, body = self.call("GET", f"/v1/export-jobs/{job['id']}",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["as_of_seq"], job["as_of_seq"])
        self.assertIsNone(body["package_id"])

    def test_job_assembly_and_download_round_trip(self):
        job = self.request_job()
        status, body = self.call("GET", f"/v1/export-jobs/{job['id']}/download",
                                 token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "JOB_NOT_ASSEMBLED")
        self.assertEqual(body["job_status"], "queued")
        status, assembled = self.call(
            "POST", f"/v1/export-jobs/{job['id']}/assemble", {},
            token=self.records_tok)
        self.assertEqual(status, 200, assembled)
        self.assertEqual(assembled["status"], "assembled")
        self.assertTrue(assembled["package_id"].startswith("PKG-"))
        status, bundle = self.call("GET",
                                   f"/v1/export-jobs/{job['id']}/download",
                                   token=self.records_tok)
        self.assertEqual(status, 200, bundle)
        self.assertEqual(bundle["job_id"], job["id"])
        self.assertEqual(bundle["package_id"], assembled["package_id"])
        self.assertIn("readable/verify.md", bundle["files"])
        raw = base64.b64decode(bundle["files"]["case/case.json"])
        self.assertEqual(json.loads(raw)["project"]["id"], self.pid)
        status, again = self.call("GET", f"/v1/export-jobs/{job['id']}",
                                  token=self.records_tok)
        self.assertEqual(again["status"], "downloaded")
        self.assertEqual(again["download_count"], 1)

    def test_request_refusals_stay_specific(self):
        status, body = self.call("POST", f"/v1/projects/{self.pid}/export-jobs",
                                 {"purpose": ""}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, body = self.call("POST", f"/v1/projects/{self.pid}/export-jobs",
                                 {"purpose": "BECAUSE_I_ASKED"},
                                 token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "INVALID_EXPORT_PURPOSE")
        self.assertIn("COURT_ORDER", body["purposes"])
        status, body = self.call("POST", f"/v1/projects/{self.pid}/export-jobs",
                                 {"purpose": "DISPUTE", "audience": ["ORG-GHOST"]},
                                 token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "AUDIENCE_NOT_APPROVED")
        status, body = self.call("POST", f"/v1/projects/{self.pid}/export-jobs",
                                 {"purpose": "DISPUTE", "profile": "PUBLIC"},
                                 token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "JOB_PROFILE_UNSUPPORTED")

    def test_a_downloader_outside_the_audience_is_refused(self):
        job = self.request_job()
        self.call("POST", f"/v1/export-jobs/{job['id']}/assemble", {},
                  token=self.records_tok)
        status, body = self.call("GET", f"/v1/export-jobs/{job['id']}/download",
                                 token=self.admin_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "AUDIENCE_EXCLUDED")
        self.assertEqual(body["checked_at"], "download")
        self.assertEqual(body["audience"], [UTIL_ORG])

    def test_lapsed_entitlement_is_named_and_datable(self):
        job = self.request_job()
        self.call("POST", f"/v1/export-jobs/{job['id']}/assemble", {},
                  token=self.records_tok)
        from app import auth
        admin = actor(self.store, MEERA)
        for grant_id in [r["id"] for r in self.store.q(
                "SELECT id FROM grants WHERE person_id=? AND revoked_at IS NULL",
                (KABIR,))]:
            auth.revoke_grant(self.store, admin, grant_id)
        status, body = self.call("GET", f"/v1/export-jobs/{job['id']}/download",
                                 token=self.records_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "ENTITLEMENT_LAPSED")
        self.assertEqual(body["checked_at"], "download")
        self.assertEqual(body["next_actions"], ["REQUEST_NEW_GRANT"])
        # The officer who is still entitled can still read the job and download.
        status, body = self.call("GET", f"/v1/export-jobs/{job['id']}",
                                 token=self.officer_tok)
        self.assertEqual(status, 200, body)
        status, body = self.call("GET", f"/v1/export-jobs/{job['id']}/download",
                                 token=self.officer_tok)
        self.assertEqual(status, 200, body)

    def test_jobs_are_listed_per_project_and_ghosts_are_concealed(self):
        first = self.request_job(purpose="AUDIT")
        second = self.request_job(purpose="EXIT")
        status, body = self.call("GET", f"/v1/projects/{self.pid}/export-jobs",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual([j["id"] for j in body["items"]],
                         [first["id"], second["id"]])
        status, body = self.call("GET", "/v1/export-jobs/EXJ-GHOST",
                                 token=self.records_tok)
        self.assertEqual(status, 404, body)
        self.assertEqual(body["code"], "NOT_FOUND")
        status, body = self.call("GET", "/v1/projects/PRJ-GHOST/export-jobs",
                                 token=self.records_tok)
        self.assertEqual(status, 404, body)

    def test_the_pilot_export_route_still_returns_a_job_id(self):
        package = self.build_export()
        self.assertTrue(package["job_id"].startswith("EXJ-"))
        status, job = self.call("GET", f"/v1/export-jobs/{package['job_id']}",
                                token=self.records_tok)
        self.assertEqual(status, 200, job)
        self.assertEqual(job["status"], "assembled")
        self.assertEqual(job["package_id"], package["package_id"])
        status, exports = self.call("GET", f"/v1/projects/{self.pid}/exports",
                                    token=self.records_tok)
        self.assertEqual([p["id"] for p in exports["items"]],
                         [package["package_id"]])


class TestRetentionLifecycleOverHttp(Pr24HttpFixture):
    """PRD 23 over HTTP: schedule dimensions, review, approval, disposal
    evidence, conflict segregation and restore-applies-the-ledger."""

    CLASSES = ("CASE_RECORD", "EVIDENCE_ORIGINALS", "SIGNER_IDENTITY",
               "RECEIPTS_AND_DISPUTES")

    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id",
            (self.pid,))["id"]
        # The seeded pilot carries a protective stop on this batch.  A stop is
        # itself a hold (PR-18), so retirement can only be authorised once the
        # utility has documented its review and released it.
        for row in self.store.q("SELECT id FROM holds WHERE batch_id=? AND "
                                "status IN ('protective','confirmed')",
                                (self.batch_id,)):
            holds.release_hold(self.store, actor(self.store, MEERA), row["id"],
                               release_kind="mistaken_concern",
                               reason="Documented utility review (fictional)",
                               basis_ref="Utility review UR-26 (fictional)")

    def schedule(self, record_class, minimum_days=0, **extra):
        body = {"record_class": record_class, "trigger_kind": "RECORDED",
                "minimum_days": minimum_days,
                "instrument": "Pilot contract clause 7 (fictional)",
                "basis_ref": "Pilot schedule (fictional)"}
        body.update(extra)
        return self.call("POST", f"/v1/projects/{self.pid}/retention-schedules",
                         body, token=self.records_tok)

    def schedule_all(self, minimum_days=0):
        for record_class in self.CLASSES:
            status, body = self.schedule(record_class, minimum_days)
            self.assertEqual(status, 201, body)

    def request_retirement(self, token=None):
        status, body = self.call(
            "POST", f"/v1/batches/{self.batch_id}/disposition-requests",
            {"request_kind": "RETIREMENT",
             "reason": "Retention period complete (fictional)"},
            token=token or self.records_tok)
        return status, body

    def test_schedule_dimensions_and_log_floor(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/retention-schedules",
            {"record_class": "CASE_RECORD", "minimum_days": 30,
             "basis_ref": "Pilot schedule (fictional)"}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, body = self.schedule("ACCESS_LOGS", 30)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "LOG_RETENTION_BELOW_DIRECTION")
        self.assertEqual(body["minimum_days"], 180)
        status, body = self.schedule("CASE_RECORD", 30,
                                     trigger_date="2026-12-01")
        self.assertEqual(status, 201, body)
        self.assertEqual(body["trigger_date"], "2026-12-01T00:00:00Z")
        self.assertEqual(body["instrument"], "Pilot contract clause 7 (fictional)")

    def test_classification_queue_names_unscheduled_classes(self):
        status, queue = self.call(
            "GET", f"/v1/projects/{self.pid}/retention-classification",
            token=self.records_tok)
        self.assertEqual(status, 200, queue)
        self.assertFalse(queue["complete"])
        self.assertGreater(queue["queue_size"], 0)
        self.assertFalse(queue["research_grant"])
        self.assertEqual(queue["exceptions"][0]["status"], "UNCLASSIFIED")
        self.schedule_all()
        status, queue = self.call(
            "GET", f"/v1/projects/{self.pid}/retention-classification",
            token=self.records_tok)
        self.assertEqual(queue["queue_size"], 0)
        self.assertTrue(queue["complete"])

    def test_review_cannot_close_without_a_decided_schedule(self):
        status, review = self.call(
            "POST", f"/v1/batches/{self.batch_id}/retention-reviews",
            {"record_class": "EVIDENCE_ORIGINALS",
             "reason": "Disputed retention of originals (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 201, review)
        self.assertEqual(review["status"], "open")
        self.assertTrue(review["review_due_at"])
        status, body = self.call(
            "POST", f"/v1/retention-reviews/{review['id']}/resolve",
            {"resolution": "Considered resolved"}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "REVIEW_NEEDS_SCHEDULE")
        status, body = self.schedule("EVIDENCE_ORIGINALS")
        self.assertEqual(status, 201, body)
        status, resolved = self.call(
            "POST", f"/v1/retention-reviews/{review['id']}/resolve",
            {"resolution": "Originals retained under the pilot schedule"},
            token=self.records_tok)
        self.assertEqual(status, 200, resolved)
        self.assertEqual(resolved["status"], "resolved")
        status, listed = self.call(
            "GET", f"/v1/batches/{self.batch_id}/retention-reviews",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["items"][0]["status"], "resolved")

    def test_retirement_is_authorised_approved_and_executed(self):
        self.schedule_all()
        status, disposition = self.request_retirement()
        self.assertEqual(status, 201, disposition)
        self.assertEqual(disposition["outcome"], "AUTHORISED")
        self.assertEqual(disposition["state"], "awaiting_approval")
        status, body = self.call(
            "POST", f"/v1/dispositions/{disposition['id']}/execute", {},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DISPOSITION_NOT_APPROVED")
        status, body = self.call(
            "GET", f"/v1/dispositions/{disposition['id']}/certificate",
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DISPOSITION_NOT_EXECUTED")
        status, approved = self.call(
            "POST", f"/v1/dispositions/{disposition['id']}/approve",
            {"note": "Owner sign-off (fictional)"}, token=self.admin_tok)
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["approved_by_org"], EPC_ORG)
        status, executed = self.call(
            "POST", f"/v1/dispositions/{disposition['id']}/execute", {},
            token=self.records_tok)
        self.assertEqual(status, 200, executed)
        self.assertEqual(executed["state"], "executed")
        self.assertEqual(executed["checked_at"], "execution")
        certificate_id = executed["certificate"]["id"]
        self.assertTrue(certificate_id.startswith("DSC-"))
        status, evidence = self.call(
            "GET", f"/v1/dispositions/{disposition['id']}/certificate",
            token=self.records_tok)
        self.assertEqual(status, 200, evidence)
        self.assertEqual(evidence["id"], certificate_id)
        self.assertEqual(len(evidence["ledger_digest"]), 64)
        self.assertTrue(evidence["backup_state"]["restore_applies_ledger"])
        self.assertIn("EVIDENCE_ORIGINALS",
                      {row["record_class"] for row in evidence["disposed"]})

    def test_execution_rechecks_a_late_hold(self):
        self.schedule_all()
        status, disposition = self.request_retirement()
        self.assertEqual(status, 201, disposition)
        status, approved = self.call(
            "POST", f"/v1/dispositions/{disposition['id']}/approve", {},
            token=self.admin_tok)
        self.assertEqual(status, 200, approved)
        status, hold = self.call(
            "POST", f"/v1/projects/{self.pid}/preservation-holds",
            {"scope_ref": self.batch_id, "record_class": "CASE_RECORD",
             "reason": "Late preservation (fictional)"}, token=self.admin_tok)
        self.assertEqual(status, 201, hold)
        status, blocked = self.call(
            "POST", f"/v1/dispositions/{disposition['id']}/execute", {},
            token=self.records_tok)
        self.assertEqual(status, 200, blocked)
        self.assertEqual(blocked["state"], "blocked")
        self.assertEqual(blocked["checked_at"], "execution")
        self.assertIsNone(blocked["certificate"])
        self.assertIn("RETENTION_HELD_IN_FLIGHT",
                      {row["action"] for row in blocked["log"]})
        status, body = self.call(
            "GET", f"/v1/dispositions/{disposition['id']}/certificate",
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DISPOSITION_NOT_EXECUTED")

    def test_conflicting_instruction_is_referred_and_reads_are_segregated(self):
        self.schedule_all()
        status, hold = self.call(
            "POST", f"/v1/projects/{self.pid}/preservation-holds",
            {"scope_ref": self.batch_id, "record_class": "CASE_RECORD",
             "reason": "Utility hold during cancellation (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 201, hold)
        # The contractor seeks retirement while the utility holds the records.
        status, disposition = self.request_retirement(token=self.admin_tok)
        self.assertEqual(status, 201, disposition)
        self.assertEqual(disposition["outcome"], "RETAINED")
        conflict = disposition["conflict"]
        self.assertEqual(conflict["referred_to_org_id"], UTIL_ORG)
        self.assertEqual(conflict["hold_ids"], [hold["id"]])
        self.assertNotIn(EPC_ORG, conflict["segregated_to"])
        status, body = self.call("GET", f"/v1/batches/{self.batch_id}/retrieval",
                                 token=self.admin_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "ACCESS_SEGREGATED")
        self.assertEqual(body["referred_to_org_id"], UTIL_ORG)
        status, retrieval = self.call(
            "GET", f"/v1/batches/{self.batch_id}/retrieval", token=self.records_tok)
        self.assertEqual(status, 200, retrieval)
        self.assertTrue(retrieval["access"]["segregated"])
        status, listed = self.call(
            "GET", f"/v1/batches/{self.batch_id}/retention-conflicts",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["items"][0]["id"], conflict["id"])
        self.assertTrue(listed["items"][0]["holds_active"])
        status, body = self.call(
            "POST", f"/v1/retention-conflicts/{conflict['id']}/resolve",
            {"resolution": "Closing early"}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "HOLD_STILL_ACTIVE")

    def test_restore_applies_the_disposition_ledger(self):
        self.schedule_all()
        status, disposition = self.request_retirement()
        self.assertEqual(status, 201, disposition)
        self.call("POST", f"/v1/dispositions/{disposition['id']}/approve", {},
                  token=self.admin_tok)
        status, executed = self.call(
            "POST", f"/v1/dispositions/{disposition['id']}/execute", {},
            token=self.records_tok)
        self.assertEqual(status, 200, executed)
        status, restored = self.call(
            "POST", f"/v1/batches/{self.batch_id}/restore", {},
            token=self.records_tok)
        self.assertEqual(status, 200, restored)
        withheld = {row["record_class"] for row in restored["withheld_by_ledger"]}
        self.assertIn("EVIDENCE_ORIGINALS", withheld)
        self.assertEqual(restored["searchable"], [])
        status, retrieval = self.call(
            "GET", f"/v1/batches/{self.batch_id}/retrieval", token=self.records_tok)
        self.assertEqual(status, 200, retrieval)
        self.assertTrue(retrieval["records"]["EVIDENCE_ORIGINALS"]
                        ["withheld_by_ledger"])
        self.assertEqual(retrieval["disposition"]["searchable_classes"], [])


class TestDisclosureProcedureOverHttp(Pr24HttpFixture):
    """PRD 23 (RTI ss.8, 10, 11) over HTTP: the exemption each withheld
    category relies on, the severability decision, and third-party notice."""

    def request_review(self, **body):
        package = body.pop("package", None) or self.build_export()
        body.setdefault("purpose", "PUBLIC_AUTHORITY")
        body.setdefault("authority_ref", "RTI Act 2005 (fictional)")
        body.setdefault("designated_reviewer_person", KABIR)
        body.setdefault("designated_reviewer_org", UTIL_ORG)
        body.setdefault("categories", ["CONTACT_DETAILS"])
        body.setdefault("exemptions", [
            {"category": "CONTACT_DETAILS", "clause": "8(1)(j)",
             "basis": "Personal contact details (fictional)"}])
        return self.call(
            "POST", f"/v1/exports/{package['package_id']}/disclosure-reviews",
            body, token=self.officer_tok)

    def test_exemptions_are_required_and_recorded(self):
        status, body = self.call(
            "POST", f"/v1/exports/{self.build_export()['package_id']}"
            "/disclosure-reviews",
            {"purpose": "PUBLIC_AUTHORITY", "authority_ref": "RTI (fictional)",
             "designated_reviewer_person": KABIR,
             "designated_reviewer_org": UTIL_ORG,
             "categories": ["CONTACT_DETAILS"]}, token=self.officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "EXEMPTION_REQUIRED")
        self.assertEqual(body["categories"], ["CONTACT_DETAILS"])
        self.assertIn("8(1)(j)", body["allowed_clauses"])
        status, review = self.request_review()
        self.assertEqual(status, 201, review)
        self.assertEqual(review["reviewer_capacity"],
                         "PUBLIC_INFORMATION_OFFICER")
        status, exemptions = self.call(
            "GET", f"/v1/disclosure-reviews/{review['id']}/exemptions",
            token=self.records_tok)
        self.assertEqual(status, 200, exemptions)
        self.assertEqual(exemptions["items"][0]["clause"], "8(1)(j)")
        status, detail = self.call("GET", f"/v1/disclosure-reviews/{review['id']}",
                                   token=self.records_tok)
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["third_party_procedure"], "NONE_RECORDED")

    def test_severability_is_recorded_with_the_decision(self):
        status, review = self.request_review()
        self.assertEqual(status, 201, review)
        status, body = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN, "severability": "WITHHELD_IN_FULL"},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "SEVERABILITY_REASON_REQUIRED")
        status, body = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN, "severability": "WOBBLY"},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "VALIDATION_FAILED")
        status, approved = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN, "severability": "WITHHELD_IN_FULL",
             "severability_refusal": "One exempt file, no severable part "
                                     "(fictional)"}, token=self.records_tok)
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["severability"], "WITHHELD_IN_FULL")
        self.assertEqual(approved["decision_basis"]["severability_clause"], "10")
        self.assertIn("RTI", approved["authority_ref"])

    def test_third_party_notice_and_representation(self):
        status, review = self.request_review(third_parties=[EPC_ORG])
        self.assertEqual(status, 201, review)
        self.assertEqual(review["third_party_procedure"], "NOTICE_SERVED")
        self.assertEqual(review["third_parties"][0]["organisation_id"], EPC_ORG)
        status, body = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "THIRD_PARTY_WINDOW_OPEN")
        self.assertEqual(body["organisation_id"], EPC_ORG)
        status, body = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/representations",
            {"organisation_id": EPC_ORG, "outcome": "NO_OBJECTION",
             "representation_ref": "Contractor reply (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "NOT_THE_THIRD_PARTY")
        status, representation = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/representations",
            {"organisation_id": EPC_ORG, "outcome": "NO_OBJECTION",
             "representation_ref": "Contractor reply (fictional)"},
            token=self.admin_tok)
        self.assertEqual(status, 200, representation)
        self.assertEqual(representation["representation_outcome"], "NO_OBJECTION")
        status, listed = self.call(
            "GET", f"/v1/disclosure-reviews/{review['id']}/third-parties",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertTrue(listed["items"][0]["responded_at"])
        status, approved = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN}, token=self.records_tok)
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["decision_basis"]["third_party_outcomes"],
                         [{"organisation_id": EPC_ORG,
                           "outcome": "NO_OBJECTION",
                           "confidentiality_mark": False}])

    def test_objection_and_mark_are_answered_on_the_statute(self):
        status, review = self.request_review(third_parties=[EPC_ORG])
        self.assertEqual(status, 201, review)
        status, body = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/representations",
            {"organisation_id": EPC_ORG, "outcome": "OBJECTION",
             "representation_ref": "Contractor objection (fictional)",
             "basis": "Commercial confidence under s.8(1)(d) (fictional)",
             "confidentiality_mark": True}, token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["confidentiality_mark"])
        status, refused = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN}, token=self.records_tok)
        self.assertEqual(status, 422, refused)
        self.assertEqual(refused["code"], "OBJECTION_OVERRIDE_REQUIRED")
        status, refused = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN, "override_clause": "8(2)",
             "override_basis": "Larger public interest (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 422, refused)
        self.assertEqual(refused["code"], "MARK_IS_NOT_A_DECISION")
        status, approved = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/decision",
            {"decision": "APPROVED", "decision_ref": "Review note (fictional)",
             "second_check_person": ROHAN, "override_clause": "8(2)",
             "override_basis": "Larger public interest (fictional)",
             "mark_treatment": "MARK_RECORDED_NOT_DETERMINATIVE"},
            token=self.records_tok)
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["mark_treatment"],
                         "MARK_RECORDED_NOT_DETERMINATIVE")
        status, derivative = self.call(
            "POST", f"/v1/disclosure-reviews/{review['id']}/derivative", {},
            token=self.officer_tok)
        self.assertEqual(status, 201, derivative)
        self.assertFalse(derivative["claims_original_completeness"])
