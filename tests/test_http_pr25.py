"""PR-25 HTTP contract: pinned verifier releases, fixtures, the handover kit,
retirement and coverage (PRD 16, A08).

Fixture state is built through domain helpers; the asserted surface is HTTP —
status codes, JSON-serialisable bodies and refusal codes.
"""
import base64
import json

from app import cases, projects
from app.seed import ASHA, EPC_ORG, FARAH, KABIR, UTIL_ORG
from tests.support import actor, project_id
from tests.test_http_api import HttpFixture

DEV_ORG = "ORG-DEV-DEMO"


class Pr25HttpFixture(HttpFixture):
    def setUp(self):
        super().setUp()
        self.pid = project_id(self.store)
        admin = actor(self.store, FARAH)
        preparer = actor(self.store, ASHA)
        projects.set_party(self.store, admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, admin, self.pid, "consent_holder", {
            "organisation_id": DEV_ORG,
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        self.batch = cases.create_batch(
            self.store, preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured",
            event_purpose="COMMISSIONING_DISCHARGE")
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, preparer, revision_id=self.rev, raw="12 kL",
                           state="measured", measurement_source="Gauge (fictional)")
        cases.set_declaration_assertion(self.store, preparer, revision_id=self.rev,
                                        assertion="none")
        self.records_tok = self.dev_token(KABIR, UTIL_ORG)
        self.admin_tok = self.dev_token(FARAH, EPC_ORG)
        self.preparer_tok = self.dev_token(ASHA, EPC_ORG)
        status, package = self.call("POST", f"/v1/projects/{self.pid}/exports",
                                    {}, token=self.records_tok)
        self.assertEqual(status, 201, package)
        self.package = package

    def release(self, **body):
        body.setdefault("verifier_version", "bp-verify/1.0")
        body.setdefault("profiles", ["FULL"])
        body.setdefault("release_ref", "Pinned verifier release (fictional)")
        status, release = self.call("POST", "/v1/verifier-releases", body,
                                    token=self.records_tok)
        self.assertEqual(status, 201, release)
        return release

    def fixture(self, operation, expected_outcome, expected_reasons, **body):
        body.setdefault("format_version", "batch-passport-export/1")
        body.setdefault("profile", "FULL")
        body.setdefault("origin", "INDEPENDENT")
        body.setdefault("producer_ref", "Independent reviewer (fictional)")
        body.setdefault("package_id", self.package["package_id"])
        body.setdefault("operation", operation)
        body.setdefault("expected_outcome", expected_outcome)
        body.setdefault("expected_reasons", expected_reasons)
        status, fixture = self.call("POST", "/v1/archive-fixtures", body,
                                    token=self.records_tok)
        self.assertEqual(status, 201, fixture)
        return fixture

    def all_fixtures(self):
        return [
            self.fixture("flip_byte", "FAILED_INTEGRITY", ["DIGEST_MISMATCH"]),
            self.fixture("remove_attachment", "INCOMPLETE",
                         ["MISSING_REQUIRED_FILE"]),
            self.fixture("omit_timestamp_chain", "INDETERMINATE_TRUST",
                         ["TIMESTAMP_TRUST_CHAIN_MISSING"]),
        ]


class TestReleaseOverHttp(Pr25HttpFixture):
    def test_health_reports_the_amendment(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-43")
        self.assertEqual(body["amendment"], "pr-25")

    def test_release_registration_and_listing(self):
        release = self.release()
        self.assertEqual(release["format_version"], "batch-passport-export/1")
        self.assertEqual(release["profiles"], ["FULL"])
        status, listed = self.call("GET", "/v1/verifier-releases",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertIn(release["id"], [r["id"] for r in listed["items"]])
        status, detail = self.call(
            "GET", f"/v1/verifier-releases/{release['id']}", token=self.records_tok)
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["kits"], [])
        status, body = self.call("GET", "/v1/verifier-releases/VRL-GHOST",
                                 token=self.records_tok)
        self.assertEqual(status, 404, body)

    def test_unsupported_format_is_a_422_with_the_supported_list(self):
        status, body = self.call(
            "POST", "/v1/verifier-releases",
            {"verifier_version": "bp-verify/9.0",
             "format_version": "batch-passport-export/9",
             "release_ref": "Imaginary"}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "FORMAT_NOT_SUPPORTED")
        self.assertEqual(body["supported_formats"], ["batch-passport-export/1"])

    def test_release_administration_is_role_and_mfa_gated(self):
        status, body = self.call(
            "POST", "/v1/verifier-releases",
            {"verifier_version": "bp-verify/1.0", "profiles": ["FULL"],
             "release_ref": "Preparer attempt"}, token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        weak = self.dev_token(KABIR, UTIL_ORG, mfa=False)
        status, body = self.call(
            "POST", "/v1/verifier-releases",
            {"verifier_version": "bp-verify/1.0", "profiles": ["FULL"],
             "release_ref": "No MFA"}, token=weak)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "MFA_REQUIRED")


class TestFixturesOverHttp(Pr25HttpFixture):
    def test_fixture_must_fail_as_documented(self):
        status, body = self.call(
            "POST", "/v1/archive-fixtures",
            {"format_version": "batch-passport-export/1", "profile": "FULL",
             "origin": "INDEPENDENT", "producer_ref": "Reviewer (fictional)",
             "package_id": self.package["package_id"],
             "operation": "flip_byte",
             "expected_outcome": "VERIFIED_WITHIN_SCOPE"},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "FIXTURE_EXPECTATION_MISMATCH")
        self.assertEqual(body["actual_outcome"], "FAILED_INTEGRITY")
        status, body = self.call(
            "POST", "/v1/archive-fixtures",
            {"format_version": "batch-passport-export/1", "profile": "FULL",
             "origin": "SELF", "producer_ref": "Self check",
             "package_id": self.package["package_id"],
             "operation": "shred_everything", "expected_outcome": "INVALID"},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "FIXTURE_OPERATION_UNKNOWN")

    def test_fixtures_and_compatibility_report(self):
        self.all_fixtures()
        status, listed = self.call("GET", "/v1/archive-fixtures",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed["items"]), 3)
        status, report = self.call("GET", "/v1/verifier-compatibility",
                                   token=self.records_tok)
        self.assertEqual(status, 200, report)
        entry = report["formats"][0]
        full = next(p for p in entry["profiles"] if p["profile"] == "FULL")
        self.assertEqual(full["independent_fixtures"], 3)
        self.assertEqual(full["gaps"], [])
        self.assertTrue(full["covered"])


class TestKitOverHttp(Pr25HttpFixture):
    def test_kit_publish_read_bundle_and_self_check(self):
        self.all_fixtures()
        release = self.release()
        status, body = self.call(
            "POST", "/v1/verifier-kits",
            {"release_id": release["id"], "project_id": self.pid},
            token=self.records_tok)
        self.assertEqual(status, 201, body)
        self.assertTrue(body["self_check"]["ok"], body["self_check"])
        kit_id = body["id"]
        self.assertEqual(body["release_id"], release["id"])

        status, kit = self.call("GET", f"/v1/verifier-kits/{kit_id}",
                                token=self.records_tok)
        self.assertEqual(status, 200, kit)
        self.assertNotIn("content", kit["files"][0])

        status, bundle = self.call("GET", f"/v1/verifier-kits/{kit_id}/bundle",
                                   token=self.records_tok)
        self.assertEqual(status, 200, bundle)
        checksums = json.loads(base64.b64decode(bundle["files"]["checksums.json"]))
        self.assertEqual(checksums["checksums_digest"], bundle["checksums_digest"])
        self.assertIn("SPEC.md", bundle["files"])

        status, check = self.call(
            "POST", f"/v1/verifier-kits/{kit_id}/self-check", {},
            token=self.records_tok)
        self.assertEqual(status, 200, check)
        self.assertTrue(check["ok"])
        status, listed = self.call("GET", "/v1/verifier-kits",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["items"][0]["id"], kit_id)

    def test_kit_publication_refuses_gaps_and_ghosts(self):
        release = self.release()
        status, body = self.call(
            "POST", "/v1/verifier-kits",
            {"release_id": release["id"], "project_id": self.pid},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "KIT_NOT_PUBLISHABLE")
        self.assertIn("NO_INDEPENDENT_FIXTURE", body["gaps"])
        status, body = self.call(
            "POST", "/v1/verifier-kits", {"release_id": "VRL-GHOST"},
            token=self.records_tok)
        self.assertEqual(status, 404, body)
        status, body = self.call("GET", "/v1/verifier-kits/VKT-GHOST",
                                 token=self.records_tok)
        self.assertEqual(status, 404, body)


class TestRetirementOverHttp(Pr25HttpFixture):
    def test_retirement_needs_a_successor_and_the_preserved_original(self):
        self.all_fixtures()
        old = self.release()
        status, body = self.call(
            "POST", f"/v1/verifier-releases/{old['id']}/retire",
            {"attestation_ref": "Migration attestation (fictional)",
             "preserved_package_ids": [self.package["package_id"]]},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NO_SUPPORTED_SUCCESSOR")
        new = self.release(verifier_version="bp-verify/1.1",
                           supersedes_id=old["id"])
        status, retired = self.call(
            "POST", f"/v1/verifier-releases/{old['id']}/retire",
            {"attestation_ref": "Migration attestation (fictional)",
             "preserved_package_ids": [self.package["package_id"]]},
            token=self.records_tok)
        self.assertEqual(status, 200, retired)
        self.assertEqual(retired["status"], "retired")
        self.assertEqual(retired["preserved_tests"][0]["successor_release_id"],
                         new["id"])
        self.assertEqual(retired["preserved_tests"][0]["outcome"],
                         "INDETERMINATE_TRUST")

    def test_coverage_endpoint_reports_supported_profiles(self):
        status, before = self.call(
            "GET", f"/v1/projects/{self.pid}/verifier-coverage",
            token=self.records_tok)
        self.assertEqual(status, 200, before)
        self.assertFalse(before["covered"])
        self.release()
        status, after = self.call(
            "GET", f"/v1/projects/{self.pid}/verifier-coverage",
            token=self.records_tok)
        self.assertEqual(status, 200, after)
        full = after["profiles"][0]
        self.assertTrue(full["verifier_retained"])
        self.assertFalse(after["covered"])  # REDACTED is still uncovered
