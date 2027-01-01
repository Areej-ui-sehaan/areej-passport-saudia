"""PR-10 evidence audit tests (ADR 15): forced quarantine/review start
state, human review gate, monotonic scan, byte-digest authority,
correction-chain integrity, superseded versions satisfy nothing, and
decision flagging on correction."""
import unittest

from app import cases, evidence, policies, signing
from app.seed import ASHA, FARAH, MEERA, ROHAN, UTIL_ORG
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store
from tests.test_policies import rule
from tests import clock


class Pr10Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.verifier = actor(self.store, FARAH)   # evidence_verify holder
        self.officer = actor(self.store, MEERA)
        self.reviewer = actor(self.store, ROHAN)
        self.pid = project_id(self.store)
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]

    def _record(self, **kw):
        payload = dict(issuer="LabCo (fictional)", report_id="RPT-1",
                       issue_time="2026-10-08T10:00:00+05:30",
                       method="APHA 4500", result_text="pH 7.1", unit="mg/L",
                       raw_content=b"report v1 bytes",
                       batch_revision_id=self.rev)
        payload.update(kw)
        return evidence.record_evidence_file(self.store, self.preparer, **payload)

    def _cert(self, number="NABL-DEMO-1"):
        return evidence.record_lab_certificate(
            self.store, self.preparer, certificate_number=number,
            valid_from="2025-01-01", valid_to="2026-12-31",
            scopes=[{"matrix": "WASTEWATER"}])

    def _make_usable(self, ev, cert=None):
        cert = cert or self._cert()
        evidence.set_scan_status(self.store, self.verifier, ev["id"], "cleared")
        evidence.set_review_status(self.store, self.verifier, ev["id"], "accepted")
        evidence.attest_evidence(self.store, self.verifier, evidence_id=ev["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="WASTEWATER")
        return cert


class TestImportStartState(Pr10Fixture):
    def test_import_forces_quarantine_and_pending(self):
        ev = self._record(scan_status="cleared", review_status="accepted")
        self.assertEqual(ev["scan_status"], "quarantined")
        self.assertEqual(ev["review_status"], "pending")

    def test_digest_mismatch_refused_and_digest_only_length(self):
        with self.assertRaises(ApiError) as ctx:
            self._record(raw_digest="0" * 64)
        self.assertEqual(ctx.exception.code, "DIGEST_MISMATCH")
        digest, _ = evidence.describe_bytes(b"report v1 bytes")
        ev = self._record(report_id="RPT-DIGEST", raw_content=None,
                          raw_digest=digest, file_length=15)
        self.assertEqual(ev["raw_digest"], digest)
        self.assertEqual(ev["file_length"], 15)

    def test_immutable_version_must_be_positive(self):
        with self.assertRaises(ApiError) as ctx:
            self._record(immutable_version=0)
        self.assertEqual(ctx.exception.code, "IMMUTABLE_VERSION_INVALID")

    def test_future_issue_time_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self._record(issue_time=clock.instant(days=1))
        self.assertEqual(ctx.exception.code, "TIME_INCONSISTENT")


class TestCorrectionChain(Pr10Fixture):
    def test_cross_report_supersede_refused(self):
        v1 = self._record()
        with self.assertRaises(ApiError) as ctx:
            self._record(report_id="RPT-OTHER", raw_content=b"other bytes",
                         supersedes_id=v1["id"])
        self.assertEqual(ctx.exception.code, "SUPERSEDES_MISMATCH")
        kept = evidence.get_evidence_file(self.store, self.preparer, v1["id"])
        self.assertEqual(kept["review_status"], "pending")

    def test_forked_correction_refused(self):
        v1 = self._record()
        self._record(raw_content=b"v2a bytes", supersedes_id=v1["id"])
        with self.assertRaises(ApiError) as ctx:
            self._record(raw_content=b"v2b bytes", supersedes_id=v1["id"])
        self.assertEqual(ctx.exception.code, "EVIDENCE_ALREADY_SUPERSEDED")

    def test_unknown_supersede_target_refused(self):
        # Unknown and out-of-scope targets are indistinguishable (concealed).
        with self.assertRaises(ApiError) as ctx:
            self._record(supersedes_id="EVD-NOPE")
        self.assertEqual(ctx.exception.status, 404)

    def test_both_versions_preserved_and_diff(self):
        v1 = self._record()
        v2 = self._record(raw_content=b"report v2 corrected bytes",
                          result_text="pH 7.4 corrected",
                          supersedes_id=v1["id"])
        kept = evidence.get_evidence_file(self.store, self.preparer, v1["id"])
        self.assertEqual(kept["raw_digest"], v1["raw_digest"])
        self.assertEqual(kept["result_text"], "pH 7.1")
        self.assertEqual(kept["review_status"], "superseded")
        diff = evidence.diff_evidence_files(self.store, self.preparer, v2["id"])
        self.assertTrue(diff["both_preserved"])
        self.assertTrue(diff["raw_digest_changed"])
        self.assertEqual(v2["immutable_version"], 2)


class TestUsableEvidenceGate(Pr10Fixture):
    def test_review_gate_blocks_until_accepted(self):
        ev = self._record()
        cert = self._cert()
        evidence.set_scan_status(self.store, self.verifier, ev["id"], "cleared")
        evidence.attest_evidence(self.store, self.verifier, evidence_id=ev["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="WASTEWATER")
        mt = evidence.mandatory_evidence_test(
            self.store, self.preparer, ev["id"], required_matrix="WASTEWATER")
        self.assertFalse(mt["satisfied"])
        self.assertIn("EVIDENCE_NOT_REVIEWED", [b["code"] for b in mt["blockers"]])
        evidence.set_review_status(self.store, self.verifier, ev["id"], "in_review")
        evidence.set_review_status(self.store, self.verifier, ev["id"], "accepted")
        mt = evidence.mandatory_evidence_test(
            self.store, self.preparer, ev["id"], required_matrix="WASTEWATER")
        self.assertTrue(mt["satisfied"])

    def test_rejected_review_satisfies_nothing(self):
        ev = self._record()
        self._make_usable(ev)
        evidence.set_review_status(self.store, self.verifier, ev["id"], "accepted")  # idempotent
        with self.assertRaises(ApiError):
            evidence.set_review_status(self.store, self.verifier, ev["id"], "rejected")

    def test_rejected_from_in_review_blocks(self):
        ev = self._record()
        cert = self._cert()
        evidence.set_scan_status(self.store, self.verifier, ev["id"], "cleared")
        evidence.attest_evidence(self.store, self.verifier, evidence_id=ev["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="WASTEWATER")
        evidence.set_review_status(self.store, self.verifier, ev["id"], "in_review")
        evidence.set_review_status(self.store, self.verifier, ev["id"], "rejected")
        mt = evidence.mandatory_evidence_test(
            self.store, self.preparer, ev["id"], required_matrix="WASTEWATER")
        self.assertFalse(mt["satisfied"])

    def test_superseded_version_satisfies_nothing(self):
        v1 = self._record()
        cert = self._make_usable(v1)
        mt = evidence.mandatory_evidence_test(
            self.store, self.preparer, v1["id"], required_matrix="WASTEWATER")
        self.assertTrue(mt["satisfied"])
        self._record(raw_content=b"report v2 corrected bytes",
                     supersedes_id=v1["id"])
        mt = evidence.mandatory_evidence_test(
            self.store, self.preparer, v1["id"], required_matrix="WASTEWATER")
        self.assertFalse(mt["satisfied"])
        self.assertIn("EVIDENCE_SUPERSEDED", [b["code"] for b in mt["blockers"]])
        self.assertTrue(mt["report_preserved"])
        with self.assertRaises(ApiError) as ctx:
            evidence.attest_evidence(self.store, self.verifier, evidence_id=v1["id"],
                                     certificate_id=cert["id"],
                                     matrix_reported="WASTEWATER")
        self.assertEqual(ctx.exception.code, "EVIDENCE_SUPERSEDED")


class TestScanAndSealed(Pr10Fixture):
    def test_scan_backward_refused_same_status_idempotent(self):
        ev = self._record()
        evidence.set_scan_status(self.store, self.verifier, ev["id"], "cleared")
        again = evidence.set_scan_status(self.store, self.verifier, ev["id"], "cleared")
        self.assertEqual(again["scan_status"], "cleared")
        with self.assertRaises(ApiError) as ctx:
            evidence.set_scan_status(self.store, self.verifier, ev["id"], "scanned")
        self.assertEqual(ctx.exception.code, "SCAN_STATUS_BACKWARD")

    def test_sealed_revision_refuses_scan_review_attest(self):
        ev = self._record()
        cert = self._cert()
        self.store.conn.execute(
            "UPDATE batch_revisions SET sealed_at='2026-10-09T00:00:00Z' WHERE id=?",
            (self.rev,))
        self.store.conn.commit()
        for label, fn in (
                ("scan", lambda: evidence.set_scan_status(
                    self.store, self.verifier, ev["id"], "cleared")),
                ("review", lambda: evidence.set_review_status(
                    self.store, self.verifier, ev["id"], "accepted")),
                ("attest", lambda: evidence.attest_evidence(
                    self.store, self.verifier, evidence_id=ev["id"],
                    certificate_id=cert["id"], matrix_reported="WASTEWATER"))):
            with self.subTest(label=label):
                with self.assertRaises(ApiError) as ctx:
                    fn()
                self.assertEqual(ctx.exception.code, "REVISION_SEALED")


class TestDecisionFlagging(Pr10Fixture):
    def _decision(self, verified=True):
        dec = signing.record_decision(
            self.store, self.preparer, revision_id=self.rev,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=UTIL_ORG,
            external_ref="EXT-DEMO-1")
        if verified:
            signing.verify_decision(self.store, self.officer, dec["id"])
        return dec

    def test_correction_flags_verified_decision_and_reliance_protocol(self):
        v1 = self._record()
        dec = self._decision()
        other_batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="3 kL", opening_state="measured")
        other = signing.record_decision(
            self.store, self.preparer,
            revision_id=other_batch["revisions"][0]["id"],
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=UTIL_ORG,
            external_ref="EXT-OTHER")
        v2 = self._record(raw_content=b"corrected bytes", supersedes_id=v1["id"])
        self.assertEqual(v2["flagged_decision_ids"], [dec["id"]])
        flagged = signing.get_decision(self.store, self.preparer, dec["id"])
        self.assertTrue(flagged["flagged_for_review"])
        self.assertEqual(flagged["flagged_evidence_ids"], [v1["id"]])
        self.assertEqual(flagged["reliance_status"], "flagged_for_review")
        untouched = signing.get_decision(self.store, self.preparer, other["id"])
        self.assertFalse(untouched["flagged_for_review"])
        # First re-verify surfaces the flag and withholds reliance; the
        # second (post-review) verify clears it and restores reliance.
        once = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(once["reliance_status"], "flagged_for_review")
        self.assertTrue(once["flagged_for_review"])
        twice = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertFalse(twice["flagged_for_review"])
        self.assertEqual(twice["reliance_status"],
                         "verified_external_authorisation")

    def test_unverified_decision_flagged_then_two_step_verify(self):
        v1 = self._record()
        dec = self._decision(verified=False)
        self._record(raw_content=b"corrected bytes", supersedes_id=v1["id"])
        flagged = signing.get_decision(self.store, self.preparer, dec["id"])
        self.assertTrue(flagged["flagged_for_review"])
        once = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(once["reliance_status"], "flagged_for_review")
        twice = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(twice["reliance_status"],
                         "verified_external_authorisation")
        self.assertFalse(twice["flagged_for_review"])


class TestPolicyIntegration(Pr10Fixture):
    def test_superseded_only_evidence_does_not_satisfy_policy(self):
        pol = policies.create_policy_version(
            self.store, self.officer, policy_key="TEST-EV",
            jurisdiction="IN-MH (fictional)", instrument_ref="Test (fictional)",
            rules=[rule("EV", "EVIDENCE_MANDATORY",
                        params={"required_matrix": "WASTEWATER"})])
        policies.submit_for_approval(self.store, self.officer, pol["id"])
        policies.approve_policy(self.store, self.reviewer, pol["id"])
        v1 = self._record()
        self._make_usable(v1)
        run = policies.run_checks(self.store, self.preparer, revision_id=self.rev,
                                  stage="SUBMISSION", checklist="contractor",
                                  policy_key="TEST-EV")
        ev_rule = [r for r in run["results"] if r["rule_code"] == "EV"][0]
        self.assertEqual(ev_rule["outcome"], "satisfied")
        self._record(raw_content=b"corrected bytes", supersedes_id=v1["id"])
        run = policies.run_checks(self.store, self.preparer, revision_id=self.rev,
                                  stage="SUBMISSION", checklist="contractor",
                                  policy_key="TEST-EV")
        ev_rule = [r for r in run["results"] if r["rule_code"] == "EV"][0]
        self.assertNotEqual(ev_rule["outcome"], "satisfied")


if __name__ == "__main__":
    unittest.main()
