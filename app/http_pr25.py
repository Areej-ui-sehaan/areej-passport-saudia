"""PR-25 HTTP surface: verifier releases, fixtures, kits and retirement.

Verification itself already runs over ``POST /v1/exports/{id}/verify``
(PR-24); this mixin publishes the *handover*: the checksum-pinned release,
the compatibility fixtures, the kit a recipient keeps after the vendor
leaves, and the retirement attestation (PRD 16, A08, ADR 34).
"""
from __future__ import annotations

from . import verifier_release as releases


class Pr25Handlers:
    # ------------------------------------------------------------ releases --
    def register_verifier_release(self, actor, params, query, body):
        return 201, releases.register_release(
            self.store, actor,
            verifier_version=body.get("verifier_version"),
            format_version=body.get("format_version") or "batch-passport-export/1",
            profiles=body.get("profiles"),
            release_ref=body.get("release_ref") or "",
            spec_ref=body.get("spec_ref") or "",
            supersedes_id=body.get("supersedes_id") or None,
            artefact_digest=body.get("artefact_digest") or "",
            note=body.get("note") or "")

    def list_verifier_releases(self, actor, params, query, body):
        return 200, {"items": releases.list_releases(
            self.store, actor, format_version=query.get("format_version"),
            status=query.get("status"))}

    def get_verifier_release(self, actor, params, query, body):
        return 200, releases.get_release(self.store, actor, params["release_id"])

    def retire_verifier_release(self, actor, params, query, body):
        return 200, releases.retire_release(
            self.store, actor, params["release_id"],
            attestation_ref=body.get("attestation_ref") or "",
            preserved_package_ids=body.get("preserved_package_ids"),
            trust_policy=body.get("trust_policy"))

    # ------------------------------------------------------------ fixtures --
    def register_archive_fixture(self, actor, params, query, body):
        return 201, releases.register_fixture(
            self.store, actor,
            format_version=body.get("format_version") or "batch-passport-export/1",
            profile=body.get("profile") or "FULL",
            origin=body.get("origin") or "SELF",
            producer_ref=body.get("producer_ref") or "",
            expected_outcome=body.get("expected_outcome"),
            expected_reasons=body.get("expected_reasons"),
            package_id=body.get("package_id") or None,
            operation=body.get("operation") or None,
            note=body.get("note") or "")

    def list_archive_fixtures(self, actor, params, query, body):
        return 200, {"items": releases.list_fixtures(
            self.store, actor, format_version=query.get("format_version"),
            profile=query.get("profile"))}

    def verifier_compatibility(self, actor, params, query, body):
        return 200, releases.compatibility_report(self.store, actor)

    def verifier_coverage(self, actor, params, query, body):
        return 200, releases.coverage(self.store, actor, params["project_id"])

    # ---------------------------------------------------------------- kits --
    def publish_verifier_kit(self, actor, params, query, body):
        return 201, releases.publish_kit(
            self.store, actor, release_id=body.get("release_id"),
            project_id=body.get("project_id") or None,
            package_id=body.get("package_id") or None)

    def list_verifier_kits(self, actor, params, query, body):
        return 200, {"items": releases.list_kits(
            self.store, actor, release_id=query.get("release_id"))}

    def get_verifier_kit(self, actor, params, query, body):
        return 200, releases.get_kit(self.store, actor, params["kit_id"])

    def verifier_kit_bundle(self, actor, params, query, body):
        kit = releases.get_kit(self.store, actor, params["kit_id"])
        files = releases.load_kit_files(self.store, params["kit_id"])
        return 200, {"kit_id": kit["id"],
                     "checksums_digest": kit["checksums_digest"],
                     "file_count": len(files),
                     "self_check": kit["self_check"],
                     "files": releases.bundle_b64(files)}

    def verifier_kit_self_check(self, actor, params, query, body):
        releases.get_kit(self.store, actor, params["kit_id"])
        files = releases.load_kit_files(self.store, params["kit_id"])
        return 200, releases.self_check(files)
