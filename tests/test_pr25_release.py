"""PR-25 handover (PRD 16, A08): checksum-pinned verifier releases,
compatibility fixtures, the offline kit and retirement attestation.

Acceptance beyond the three verifier probes: a recipient must be able to
run the published verifier offline, see the example verify and see each
deliberately failed fixture fail for its documented reason — and a release
cannot be retired before a successor has been tested against the preserved
original.
"""
import base64
import json
import os
import subprocess
import tempfile

from app import export_package, verifier_release, verify
from app.errors import ApiError
from app.seed import ASHA, KABIR
from tests.support import actor
from tests.test_pr24_export import ExportFixture


class ReleaseFixture(ExportFixture):
    def setUp(self):
        super().setUp()
        self.package = self.build()
        self.files = export_package.load_files(self.store, self.package["package_id"])

    def release(self, **kw):
        kw.setdefault("verifier_version", verify.VERIFIER_VERSION)
        kw.setdefault("profiles", ["FULL"])
        kw.setdefault("release_ref", "Pinned verifier release 1 (fictional)")
        kw.setdefault("spec_ref", "docs/pr-25.md#handover")
        return verifier_release.register_release(self.store, self.records, **kw)

    def failed_copy(self, operation):
        return verifier_release.apply_failure(self.files, operation)

    def fixture(self, operation=None, **kw):
        files = kw.pop("files", None)
        if files is None:
            files = self.failed_copy(operation or "flip_byte")
        result = verify.verify_files(files)
        kw.setdefault("format_version", verify.FORMAT_VERSION)
        kw.setdefault("profile", "FULL")
        kw.setdefault("origin", "INDEPENDENT")
        kw.setdefault("producer_ref", "Independent records reviewer (fictional)")
        kw.setdefault("expected_outcome", result["outcome"])
        kw.setdefault("expected_reasons", [r["code"] for r in result["reasons"]])
        kw.setdefault("files", files)
        return verifier_release.register_fixture(self.store, self.records, **kw)

    def all_fixtures(self, origin="INDEPENDENT", files=None):
        made = []
        for operation in verifier_release.FAILED_CASES.values():
            copy = (verifier_release.apply_failure(files, operation)
                    if files is not None else self.failed_copy(operation))
            made.append(self.fixture(files=copy, origin=origin,
                                     producer_ref="Independent reviewer (fictional)"
                                     if origin == "INDEPENDENT" else "Self test"))
        return made

    def independent_bundle(self):
        """A second, distinct package: independence is about the bytes."""
        from app import holds
        holds.record_hold(self.store, self.preparer, batch_id=self.batch["id"],
                          revision_id=self.rev, scope_type="BATCH",
                          kind="reported_direction", source="call",
                          concern_text="Second probe (fictional)",
                          occurred_at="2026-12-22T09:00:00+00:00")
        package = self.build()
        return package, export_package.load_files(self.store, package["package_id"])

    def publish(self, **kw):
        kw.setdefault("release_id", self.release()["id"])
        kw.setdefault("project_id", self.pid)
        kw.setdefault("package_id", self.package["package_id"])
        return verifier_release.publish_kit(self.store, self.records, **kw)


class TestReleaseRegistry(ReleaseFixture):
    def test_release_requires_a_supported_format_and_a_reference(self):
        with self.assertRaises(ApiError) as ctx:
            self.release(format_version="batch-passport-export/9")
        self.assertEqual(ctx.exception.code, "FORMAT_NOT_SUPPORTED")
        self.assertEqual(ctx.exception.extra["supported_formats"],
                         [verify.FORMAT_VERSION])
        with self.assertRaises(ApiError) as ctx:
            self.release(release_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.release(profiles=["FULL", "INTERNAL"])
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        with self.assertRaises(ApiError) as ctx:
            self.release(verifier_version="")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        with self.assertRaises(ApiError) as ctx:
            self.release(artefact_digest="not-a-digest")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")

    def test_release_is_idempotent_and_a_pin_cannot_be_repointed(self):
        first = self.release()
        again = self.release()
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["id"], first["id"])
        with self.assertRaises(ApiError) as ctx:
            self.release(artefact_digest="a" * 64)
        self.assertEqual(ctx.exception.code, "RELEASE_VERSION_CONFLICT")

    def test_supersede_must_name_a_live_release_of_the_same_format(self):
        with self.assertRaises(ApiError) as ctx:
            self.release(supersedes_id="VRL-GHOST")
        self.assertEqual(ctx.exception.status, 404)
        old = self.release()
        new = self.release(verifier_version="bp-verify/1.1", supersedes_id=old["id"])
        self.assertEqual(new["supersedes_id"], old["id"])
        verifier_release.retire_release(
            self.store, self.records, old["id"],
            attestation_ref="Migration attestation (fictional)",
            preserved_package_ids=[self.package["package_id"]])
        with self.assertRaises(ApiError) as ctx:
            self.release(verifier_version="bp-verify/1.2", supersedes_id=old["id"])
        self.assertEqual(ctx.exception.code, "SUPERSEDED_RELEASE_RETIRED")

    def test_release_administration_needs_the_action_and_mfa(self):
        with self.assertRaises(ApiError) as ctx:
            verifier_release.register_release(
                self.store, actor(self.store, ASHA),
                verifier_version="bp-verify/1.0", profiles=["FULL"],
                release_ref="Preparer attempt")
        self.assertEqual(ctx.exception.status, 403)
        weak = actor(self.store, KABIR, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            verifier_release.register_release(
                self.store, weak, verifier_version="bp-verify/1.0",
                profiles=["FULL"], release_ref="No MFA")
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")

    def test_releases_are_listed_and_readable(self):
        release = self.release()
        listed = verifier_release.list_releases(self.store, self.records)
        self.assertIn(release["id"], [r["id"] for r in listed])
        detail = verifier_release.get_release(self.store, self.records, release["id"])
        self.assertEqual(detail["profiles"], ["FULL"])
        self.assertEqual(detail["kits"], [])
        with self.assertRaises(ApiError) as ctx:
            verifier_release.get_release(self.store, self.records, "VRL-GHOST")
        self.assertEqual(ctx.exception.status, 404)


class TestFixtures(ReleaseFixture):
    def test_fixture_origin_and_expectation_are_checked(self):
        with self.assertRaises(ApiError) as ctx:
            self.fixture(origin="VENDOR")
        self.assertEqual(ctx.exception.code, "INVALID_FIXTURE_ORIGIN")
        with self.assertRaises(ApiError) as ctx:
            self.fixture(producer_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.fixture(expected_outcome="LOOKS_FINE",
                         expected_reasons=[], files=self.failed_copy("flip_byte"))
        self.assertEqual(ctx.exception.code, "INVALID_EXPECTED_OUTCOME")
        with self.assertRaises(ApiError) as ctx:
            self.fixture(profile="INTERNAL")
        self.assertEqual(ctx.exception.code, "PROFILE_NOT_SUPPORTED")

    def test_a_fixture_that_does_not_fail_as_documented_is_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self.fixture(expected_outcome="VERIFIED_WITHIN_SCOPE",
                         expected_reasons=[], files=self.failed_copy("flip_byte"))
        self.assertEqual(ctx.exception.code, "FIXTURE_EXPECTATION_MISMATCH")
        self.assertEqual(ctx.exception.extra["actual_outcome"], "FAILED_INTEGRITY")
        with self.assertRaises(ApiError) as ctx:
            self.fixture(expected_reasons=["SOME_OTHER_CODE"],
                         files=self.failed_copy("remove_attachment"))
        self.assertEqual(ctx.exception.extra["missing_reasons"],
                         ["SOME_OTHER_CODE"])

    def test_fixture_is_idempotent_and_records_its_actual_behaviour(self):
        first = self.fixture("omit_timestamp_chain")
        self.assertEqual(first["actual_outcome"], "INDETERMINATE_TRUST")
        self.assertIn("TIMESTAMP_TRUST_CHAIN_MISSING", first["actual_reasons"])
        again = self.fixture("omit_timestamp_chain")
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["id"], first["id"])

    def test_fixture_can_bind_a_stored_package_and_must_match_its_profile(self):
        fixture = verifier_release.register_fixture(
            self.store, self.records, format_version=verify.FORMAT_VERSION,
            profile="FULL", origin="INDEPENDENT", producer_ref="Independent (fictional)",
            expected_outcome=verify.verify_files(self.files)["outcome"],
            package_id=self.package["package_id"])
        self.assertEqual(fixture["content_digest"], self.package["content_digest"])
        with self.assertRaises(ApiError) as ctx:
            verifier_release.register_fixture(
                self.store, self.records, format_version=verify.FORMAT_VERSION,
                profile="REDACTED", origin="INDEPENDENT",
                producer_ref="Independent (fictional)",
                expected_outcome="LIMITED_BY_SCOPE",
                package_id=self.package["package_id"])
        self.assertEqual(ctx.exception.code, "FIXTURE_PROFILE_MISMATCH")

    def test_compatibility_needs_an_independent_fixture_per_profile(self):
        report = verifier_release.compatibility_report(self.store, self.records)
        entry = report["formats"][0]
        self.assertIn("NO_SUPPORTED_RELEASE", entry["gaps"])
        self.release()
        self.all_fixtures(origin="SELF")
        entry = verifier_release.compatibility_report(self.store, self.records)["formats"][0]
        full = next(p for p in entry["profiles"] if p["profile"] == "FULL")
        self.assertEqual(full["fixtures"], 3)
        self.assertEqual(full["independent_fixtures"], 0)
        self.assertIn("NO_INDEPENDENT_FIXTURE", full["gaps"])
        self.assertFalse(entry["covered"])
        # Re-declaring a self-made fixture as independent is refused: the
        # origin is a claim about who produced the bytes.
        again = self.fixture("flip_byte", origin="INDEPENDENT",
                             producer_ref="Now says independent")
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["origin"], "SELF")
        # Independently produced fixtures must come from a distinct bundle.
        _package, files = self.independent_bundle()
        self.all_fixtures(files=files)
        entry = verifier_release.compatibility_report(self.store, self.records)["formats"][0]
        full = next(p for p in entry["profiles"] if p["profile"] == "FULL")
        self.assertEqual(full["independent_fixtures"], 3)
        self.assertEqual(full["gaps"], [])
        self.assertTrue(full["covered"])
        # The REDACTED profile of the same format is still uncovered.
        self.assertFalse(entry["covered"])


class TestKit(ReleaseFixture):
    def test_kit_cannot_publish_without_independent_fixtures(self):
        release = self.release()
        with self.assertRaises(ApiError) as ctx:
            verifier_release.publish_kit(
                self.store, self.records, release_id=release["id"],
                project_id=self.pid, package_id=self.package["package_id"])
        self.assertEqual(ctx.exception.code, "KIT_NOT_PUBLISHABLE")
        self.assertIn("NO_INDEPENDENT_FIXTURE", ctx.exception.extra["gaps"])

    def test_published_kit_is_pinned_checked_and_delivered(self):
        self.all_fixtures()
        kit = self.publish()
        self.assertEqual(kit["file_count"], len(kit["files"]))
        self.assertTrue(kit["self_check"]["ok"], kit["self_check"])
        cases = {c["case"]: c for c in kit["self_check"]["checks"]}
        for expected in ("failed_integrity", "incomplete", "indeterminate_trust",
                         "substituted_trust_source"):
            self.assertTrue(cases[expected]["ok"], cases)
        self.assertNotEqual(cases["failed_integrity"]["actual"],
                            cases["incomplete"]["actual"])
        self.assertNotEqual(cases["incomplete"]["actual"],
                            cases["indeterminate_trust"]["actual"])
        paths = {f["path"] for f in kit["files"]}
        for required in ("SPEC.md", "RUN.md", "checksums.json", "run_verify.py",
                         "verifier/verify.py", "verifier/util.py",
                         "example/expected.json", "example/trust-policy.json"):
            self.assertIn(required, paths)
        self.assertTrue(any(p.startswith("example/package/") for p in paths))
        release = verifier_release.get_release(self.store, self.records,
                                               kit["release_id"])
        self.assertEqual(release["artefact_digest"], kit["checksums_digest"])
        self.assertTrue(release["pinned_at"])

    def test_pin_cannot_be_moved_by_republishing_different_bytes(self):
        self.all_fixtures()
        first = self.publish()
        _package, _files = self.independent_bundle()
        with self.assertRaises(ApiError) as ctx:
            verifier_release.publish_kit(
                self.store, self.records, release_id=first["release_id"],
                project_id=self.pid, package_id=_package["package_id"])
        self.assertEqual(ctx.exception.code, "RELEASE_PIN_CONFLICT")

    def test_kit_bundle_is_base64_and_self_check_detects_tampering(self):
        self.all_fixtures()
        kit = self.publish()
        bundle = verifier_release.bundle_b64(
            verifier_release.load_kit_files(self.store, kit["id"]))
        self.assertEqual(json.loads(base64.b64decode(bundle["checksums.json"]))
                         ["checksums_digest"], kit["checksums_digest"])
        files = verifier_release.load_kit_files(self.store, kit["id"])
        self.assertTrue(verifier_release.self_check(files)["ok"])
        files["SPEC.md"] = files["SPEC.md"] + b"\n"
        tampered = verifier_release.self_check(files)
        self.assertFalse(tampered["ok"])
        self.assertIn({"path": "SPEC.md", "problem": "checksum"},
                      tampered["problems"])

    def test_the_shipped_kit_runs_offline_from_an_extracted_directory(self):
        self.all_fixtures()
        kit = self.publish()
        files = verifier_release.load_kit_files(self.store, kit["id"])
        with tempfile.TemporaryDirectory() as tmp:
            for path, data in files.items():
                target = os.path.join(tmp, *path.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as handle:
                    handle.write(data)
            check = subprocess.run(["python3", "run_verify.py", "--self-check"],
                                   cwd=tmp, capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertTrue(json.loads(check.stdout)["ok"])
            run = subprocess.run(
                ["python3", "run_verify.py", "example/package",
                 "--policy", "example/trust-policy.json"],
                cwd=tmp, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)["outcome"],
                             "VERIFIED_WITHIN_SCOPE")
            blind = subprocess.run(["python3", "run_verify.py", "example/package"],
                                   cwd=tmp, capture_output=True, text=True)
            self.assertEqual(json.loads(blind.stdout)["outcome"],
                             "INDETERMINATE_TRUST")
            self.assertNotEqual(blind.returncode, 0)

    def test_kit_requires_a_matching_example_package(self):
        self.all_fixtures()
        release = self.release()
        with self.assertRaises(ApiError) as ctx:
            verifier_release.publish_kit(
                self.store, self.records, release_id=release["id"],
                project_id=self.pid, package_id="PKG-GHOST")
        self.assertEqual(ctx.exception.status, 404)
        # Without an explicit package the newest matching export is used.
        kit = verifier_release.publish_kit(
            self.store, self.records, release_id=release["id"], project_id=self.pid)
        self.assertEqual(kit["package_id"], self.package["package_id"])


class TestRetirement(ReleaseFixture):
    def test_retirement_needs_a_successor_attestation_and_preserved_original(self):
        release = self.release()
        with self.assertRaises(ApiError) as ctx:
            verifier_release.retire_release(
                self.store, self.records, release["id"],
                attestation_ref="Migration attestation (fictional)",
                preserved_package_ids=[self.package["package_id"]])
        self.assertEqual(ctx.exception.code, "NO_SUPPORTED_SUCCESSOR")
        self.release(verifier_version="bp-verify/1.1")
        with self.assertRaises(ApiError) as ctx:
            verifier_release.retire_release(
                self.store, self.records, release["id"], attestation_ref="",
                preserved_package_ids=[self.package["package_id"]])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            verifier_release.retire_release(
                self.store, self.records, release["id"],
                attestation_ref="Migration attestation (fictional)",
                preserved_package_ids=[])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_a_damaged_preserved_original_blocks_retirement(self):
        release = self.release()
        self.release(verifier_version="bp-verify/1.1")
        path = next(p for p in self.files if p.startswith("objects/"))
        with self.store.tx() as conn:
            conn.execute("UPDATE export_package_files SET content=? WHERE package_id=?"
                         " AND path=?", (b"damaged", self.package["package_id"], path))
        with self.assertRaises(ApiError) as ctx:
            verifier_release.retire_release(
                self.store, self.records, release["id"],
                attestation_ref="Migration attestation (fictional)",
                preserved_package_ids=[self.package["package_id"]])
        self.assertEqual(ctx.exception.code, "PRESERVED_ORIGINAL_UNVERIFIABLE")
        self.assertEqual(ctx.exception.extra["outcome"], "FAILED_INTEGRITY")

    def test_retirement_is_attested_and_blocks_further_kits(self):
        self.all_fixtures()
        old = self.release()
        self.publish(release_id=old["id"])
        new = self.release(verifier_version="bp-verify/1.1", supersedes_id=old["id"])
        retired = verifier_release.retire_release(
            self.store, self.records, old["id"],
            attestation_ref="Migration attestation (fictional)",
            preserved_package_ids=[self.package["package_id"]],
            trust_policy=self.policy(self.package))
        self.assertEqual(retired["status"], "retired")
        self.assertTrue(retired["retired_at"])
        self.assertEqual(retired["attestation_ref"], "Migration attestation (fictional)")
        self.assertEqual(retired["preserved_tests"][0]["successor_release_id"], new["id"])
        self.assertEqual(retired["preserved_tests"][0]["outcome"], "VERIFIED_WITHIN_SCOPE")
        with self.assertRaises(ApiError) as ctx:
            verifier_release.publish_kit(
                self.store, self.records, release_id=old["id"],
                project_id=self.pid, package_id=self.package["package_id"])
        self.assertEqual(ctx.exception.code, "RELEASE_RETIRED")
        with self.assertRaises(ApiError) as ctx:
            verifier_release.retire_release(
                self.store, self.records, old["id"],
                attestation_ref="Again (fictional)",
                preserved_package_ids=[self.package["package_id"]])
        self.assertEqual(ctx.exception.code, "RELEASE_ALREADY_RETIRED")

    def test_coverage_reports_retention_against_supported_releases(self):
        before = verifier_release.coverage(self.store, self.records, self.pid)
        self.assertFalse(before["covered"])
        self.assertFalse(before["profiles"][0]["verifier_retained"])
        self.release()
        partial = verifier_release.coverage(self.store, self.records, self.pid)
        full, redacted = partial["profiles"]
        self.assertTrue(full["verifier_retained"])
        self.assertEqual(full["latest_version"], "bp-verify/1.0")
        self.assertFalse(redacted["verifier_retained"])
        self.assertFalse(partial["covered"])
        self.release(verifier_version="bp-verify/1.1", profiles=["FULL", "REDACTED"])
        after = verifier_release.coverage(self.store, self.records, self.pid)
        self.assertTrue(after["covered"])
        self.assertEqual(after["profiles"][1]["latest_version"], "bp-verify/1.1")
        with self.assertRaises(ApiError) as ctx:
            verifier_release.coverage(self.store, self.records, "PRJ-GHOST")
        self.assertEqual(ctx.exception.status, 404)
