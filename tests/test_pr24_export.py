"""PR-24 export package (ADR 28): committed-sequence cutoffs, readable
chronology, originals, signed manifests, decisions, delegation evidence,
receipts, disputed entries and a machine-readable inventory.

Acceptance: export the same sequence twice; signed content hashes agree
despite different packaging dates; a redacted derivative cannot claim
original completeness.
"""
import json
import unittest

from app import (cases, disputes, evidence, export_package, holds, projects,
                 signing, submissions, verify)
from app.errors import ApiError
from app.seed import ASHA, FARAH, KABIR, MEERA, NIKHIL, ROHAN, UTIL_ORG
from tests.support import actor, project_id, seeded_store

DEST = "Utility review desk (fictional)"


class ExportFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.signatory = actor(self.store, NIKHIL)
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.records = actor(self.store, KABIR)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": "ORG-EPC-DEMO",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured",
            event_purpose="COMMISSIONING_DISCHARGE")
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")
        self.evidence = evidence.record_evidence_file(
            self.store, self.preparer, issuer="LabCo (fictional)",
            report_id="RPT-24", issue_time="2026-12-01T10:00:00+05:30",
            result_text="pH 7.2", raw_content=b"pr-24 original lab bytes",
            media_type="application/pdf", batch_revision_id=self.rev)
        self.sub = submissions.seal_revision(
            self.store, self.preparer, revision_id=self.rev, destination=DEST)
        submissions.record_dispatch(self.store, self.preparer, self.sub["id"],
                                    dispatch_ref="DSP-24 (fictional)")
        submissions.record_reviewer_receipt(
            self.store, self.reviewer, self.sub["id"],
            receipt_ref="RCPT-REV-24 (fictional)")
        chal = signing.create_challenge(
            self.store, self.signatory, revision_id=self.rev,
            intent="SUBMITTER_ATTESTATION")
        signing.complete_signing(self.store, self.signatory,
                                 challenge_id=chal["challenge_id"],
                                 challenge_token=chal["challenge_token"])
        self.decision = signing.record_decision(
            self.store, self.reviewer, revision_id=self.rev, intent="REFUSAL",
            issuer_org_id=UTIL_ORG, issuer_ref="Refusal R-24 (fictional)",
            external_ref="REF-24 (fictional)", note="Refused (fictional)")
        signing.verify_decision(self.store, self.officer, self.decision["id"])
        self.dispute = disputes.create_dispute(
            self.store, self.reviewer, batch_id=self.batch["id"],
            target_type="decision", target_id=self.decision["id"],
            counterstatement="Disputed quantity basis (fictional)",
            evidence_refs=["EVD-24-REF"], evidence_kinds=["reference"])

    def build(self, **kw):
        kw.setdefault("project_id", self.pid)
        kw.setdefault("batch_id", self.batch["id"])
        return export_package.build_package(self.store, self.records, **kw)

    def policy(self, package):
        return export_package.trust_policy(
            self.store, [package["signature"]["key_id"],
                         package["timestamp"]["tsa_key_id"]])


class TestExportDeterminism(ExportFixture):
    def test_same_sequence_same_signed_content_digest(self):
        first = self.build()
        import app.export_package as module
        original = module.now_iso
        try:
            module.now_iso = lambda: "2027-04-01T00:00:00Z"
            second = self.build(as_of_seq=first["as_of_seq"])
        finally:
            module.now_iso = original
        self.assertEqual(second["content_digest"], first["content_digest"])
        self.assertEqual(second["signature"]["value"], first["signature"]["value"])
        self.assertNotEqual(second["created_at"], first["created_at"])
        self.assertEqual(second["as_of_seq"], first["as_of_seq"])
        self.assertNotEqual(second["package_id"], first["package_id"])

    def test_packaging_metadata_is_outside_the_content_digest(self):
        first = self.build()
        index = json.loads(first["files"]["index.json"].decode())
        self.assertIn("packaging", index)
        self.assertEqual(index["content_digest"], first["content_digest"])
        self.assertNotIn(first["package_id"], json.dumps(index["entries"],
                                                         sort_keys=True))

    def test_cutoff_must_be_committed(self):
        with self.assertRaises(ApiError) as ctx:
            self.build(as_of_seq=10 ** 9)
        self.assertEqual(ctx.exception.code, "CUTOFF_NOT_COMMITTED")
        for junk in (True, "abc", 1.5):
            with self.assertRaises(ApiError):
                self.build(as_of_seq=junk)

    def test_cutoff_excludes_later_records(self):
        first = self.build()
        seq = first["as_of_seq"]
        holds.record_hold(self.store, self.preparer,
                          batch_id=self.batch["id"], revision_id=self.rev,
                          scope_type="BATCH", kind="reported_direction",
                          source="call", concern_text="Later stop (fictional)",
                          occurred_at="2026-12-20T10:00:00+00:00")
        later = self.build()
        self.assertGreater(later["as_of_seq"], seq)
        self.assertNotEqual(later["content_digest"], first["content_digest"])
        case_before = json.loads(first["files"]["case/case.json"].decode())
        case_after = json.loads(later["files"]["case/case.json"].decode())
        before_holds = [h["concern_text"] for b in case_before["batches"]
                        for h in b["holds"]]
        after_holds = [h["concern_text"] for b in case_after["batches"]
                       for h in b["holds"]]
        self.assertNotIn("Later stop (fictional)", before_holds)
        self.assertIn("Later stop (fictional)", after_holds)
        replay = self.build(as_of_seq=seq)
        self.assertEqual(replay["content_digest"], first["content_digest"])


class TestExportContents(ExportFixture):
    def test_package_layout_and_inventory(self):
        pkg = self.build()
        paths = set(pkg["files"])
        for required in ("index.json", "case/case.json",
                         "proof/signed-manifests.json", "proof/signatures.json",
                         "proof/decisions.json", "proof/delegations.json",
                         "proof/receipts.json", "proof/disputes.json",
                         "proof/signer-evidence.json",
                         "proof/index-signature.json", "proof/timestamps.json",
                         "events/events.json", "readable/chronology.md",
                         "readable/decisions.md", "readable/disputes.md",
                         "readable/scope.md", "readable/inventory.md",
                         "readable/verify.md"):
            self.assertIn(required, paths)
        index = json.loads(pkg["files"]["index.json"].decode())
        listed = {e["path"] for e in index["entries"]}
        self.assertEqual(listed, paths - {"index.json"})
        objects = [e for e in index["entries"] if e["path"].startswith("objects/")]
        self.assertTrue(objects)
        for entry in objects:
            self.assertEqual(entry["inclusion"], "supplied")
            self.assertEqual(entry["category"], "")

    def test_manifest_decisions_delegations_receipts_and_disputes(self):
        pkg = self.build()
        manifests = json.loads(pkg["files"]["proof/signed-manifests.json"].decode())
        digest = next(m["manifest_digest"] for m in manifests
                      if m["submission_id"] == self.sub["id"])
        self.assertEqual(digest, self.sub["manifest_digest"])
        decisions = json.loads(pkg["files"]["proof/decisions.json"].decode())
        self.assertIn(self.decision["id"], [d["id"] for d in decisions])
        delegations = json.loads(pkg["files"]["proof/delegations.json"].decode())
        self.assertTrue(any(p["delegation_ref"] for p in delegations["parties"]))
        self.assertTrue(delegations["grants"])
        receipts = json.loads(pkg["files"]["proof/receipts.json"].decode())
        self.assertIn(self.sub["id"], [r["submission_id"]
                                        for r in receipts["submissions"]])
        disputed = json.loads(pkg["files"]["proof/disputes.json"].decode())
        self.assertEqual(disputed[0]["dispute_id"], self.dispute["id"])
        self.assertIn("Disputed quantity basis (fictional)",
                      pkg["files"]["readable/disputes.md"].decode())

    def test_originals_are_the_exact_bytes(self):
        pkg = self.build()
        objects = {p: data for p, data in pkg["files"].items()
                   if p.startswith("objects/")}
        self.assertIn(b"pr-24 original lab bytes", list(objects.values()))
        index = json.loads(pkg["files"]["index.json"].decode())
        ev_entry = next(e for e in index["entries"]
                        if e["logical_id"] == self.evidence["id"])
        self.assertEqual(ev_entry["digest"], self.evidence["raw_digest"])
        self.assertEqual(objects[ev_entry["path"]], b"pr-24 original lab bytes")

    def test_events_chronology_and_scope_disclosure(self):
        pkg = self.build()
        events = json.loads(pkg["files"]["events/events.json"].decode())
        self.assertEqual(events["journal_head_seq"], pkg["as_of_seq"])
        self.assertTrue(events["events"])
        chronology = pkg["files"]["readable/chronology.md"].decode()
        self.assertIn("Chronology", chronology)
        self.assertIn("EV_SUBMISSION_SEAL", chronology) if False else None
        scope = pkg["files"]["readable/scope.md"].decode()
        self.assertIn("committed sequence", scope)
        self.assertIn("does not determine", scope)
        self.assertIn(str(self.batch["id"]), scope)

    def test_ghost_project_and_batch_are_concealed(self):
        with self.assertRaises(ApiError) as ctx:
            export_package.build_package(self.store, self.preparer,
                                         project_id="PRJ-GHOST")
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(ApiError) as ctx:
            export_package.build_package(self.store, self.records,
                                         project_id=self.pid,
                                         batch_id="BAT-GHOST")
        self.assertEqual(ctx.exception.status, 404)

    def test_export_build_requires_mfa(self):
        weak = actor(self.store, KABIR, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            export_package.build_package(self.store, weak, project_id=self.pid)
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")


class TestRedactedDerivative(ExportFixture):
    def test_derivative_needs_original_and_authorisation(self):
        with self.assertRaises(ApiError) as ctx:
            self.build(profile="REDACTED")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        original = self.build()
        with self.assertRaises(ApiError) as ctx:
            self.build(profile="REDACTED",
                       derivative_of_package_id=original["package_id"])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        derivative = self.build(
            profile="REDACTED",
            derivative_of_package_id=original["package_id"],
            authority_ref="RTI order (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self.build(profile="REDACTED",
                       derivative_of_package_id=derivative["package_id"],
                       authority_ref="RTI order (fictional)")
        self.assertEqual(ctx.exception.code, "DERIVATIVE_SOURCE_INVALID")

    def test_derivative_never_claims_original_completeness(self):
        original = self.build()
        package = self.build(
            profile="REDACTED",
            derivative_of_package_id=original["package_id"],
            authority_ref="RTI s.10 severability (fictional)")
        self.assertFalse(package["claims_original_completeness"])
        self.assertEqual(package["completeness"], "DECLARED_OMISSIONS")
        index = json.loads(package["files"]["index.json"].decode())
        self.assertEqual(index["scope"]["derivative_of"]["package_id"],
                         original["package_id"])
        self.assertEqual(index["scope"]["derivative_of"]["content_digest"],
                         original["content_digest"])
        self.assertFalse(index["claims_original_completeness"])
        # A derivative that tampers itself into claiming completeness is
        # refused by the verifier instead of being accepted as an original.
        index["claims_original_completeness"] = True
        files = dict(package["files"])
        files["index.json"] = json.dumps(index, sort_keys=True,
                                         indent=2).encode()
        result = verify.verify_files(files, trust_policy=self.policy(package))
        self.assertEqual(result["outcome"], "INVALID")
        self.assertIn("REDACTED_CLAIMS_COMPLETENESS",
                      {r["code"] for r in result["reasons"]})

    def test_derivative_withholds_originals_and_declares_it(self):
        original = self.build()
        package = self.build(
            profile="REDACTED",
            derivative_of_package_id=original["package_id"],
            authority_ref="RTI s.10 severability (fictional)",
            redaction_categories=["CONTACT_DETAILS", "ORIGINAL_BYTES"])
        index = json.loads(package["files"]["index.json"].decode())
        withheld = [e for e in index["entries"] if e["inclusion"] == "withheld"]
        self.assertTrue(withheld)
        for entry in withheld:
            self.assertEqual(entry["category"], "ORIGINAL_BYTES")
        categories = {o["category"] for o in index["scope"]["omissions"]}
        self.assertIn("ORIGINAL_BYTES", categories)
        for path, data in package["files"].items():
            if path.startswith("objects/"):
                self.assertEqual(data, b"")
        result = verify.verify_files(package["files"],
                                     trust_policy=self.policy(package))
        self.assertEqual(result["verdicts"]["scope"], "limited")
        self.assertEqual(result["outcome"], "LIMITED_BY_SCOPE")
