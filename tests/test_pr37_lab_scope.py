"""PR-37 / A18: scope, dates and recognition verified independently.

A18 asks for three things and each is a different failure mode:

* a **valid** certificate whose **scope excludes** the reported matrix — the
  report is preserved, the mandatory test fails (`LAB_SCOPE_NOT_ESTABLISHED`);
* recognition checked **independently** of the certificate's own letterhead — a
  laboratory recognised for one matrix is not recognised for another, and a
  withdrawn or lapsed recognition cannot be vouched for by the paper;
* an **ordinary split record cannot satisfy a required official reference** —
  contractual custody and a statutory record are two different kinds of thing,
  and the platform names which one it is looking at.

The tests also hold the "preserve" half of the acceptance: the report survives
every failed test, and a documented deficiency stays in the history after it is
resolved.
"""
from __future__ import annotations

import unittest

from app import custody, evidence
from app.errors import ApiError
from app.seed import ASHA, FARAH, MEERA
from tests.support import actor, project_id, seeded_store
from app import cases
from tests import clock


class LabFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)      # EPC sender, records documents
        self.verifier = actor(self.store, FARAH)     # EPC admin, verifies scope
        self.officer = actor(self.store, MEERA)      # utility officer
        self.pid = project_id(self.store)
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]

    def laboratory(self, **kw):
        body = dict(name="Konkan Analytical (fictional)",
                    accreditation_ref="NABL-ACC-77 (fictional)",
                    recognised_from="2025-01-01", recognised_to="2026-12-31",
                    scopes=[{"matrix": "DRINKING_WATER", "parameter": "pH"}])
        body.update(kw)
        return evidence.record_laboratory(self.store, self.preparer, **body)

    def certificate(self, lab=None, **kw):
        body = dict(certificate_number="CERT-A18 (fictional)",
                    valid_from="2026-01-01", valid_to="2026-12-31",
                    scopes=[{"matrix": "DRINKING_WATER", "parameter": "pH"}])
        if lab is not None:
            body.setdefault("laboratory_id", lab["id"])
            body.setdefault("accreditation_ref", lab["accreditation_ref"])
        body.update(kw)
        return evidence.record_lab_certificate(self.store, self.preparer, **body)

    def report(self, **kw):
        body = dict(issuer="Konkan Analytical (fictional)",
                    report_id="RPT-A18 (fictional)",
                    issue_time="2026-10-09T10:00:00+05:30",
                    sampled_at="2026-10-07T16:40:00+05:30",
                    method="APHA 4500-H", result_text="pH 7.1", unit="pH units",
                    raw_content=b"A18 report bytes (fictional)",
                    batch_revision_id=self.rev)
        body.update(kw)
        return evidence.record_evidence_file(self.store, self.preparer, **body)

    def accepted(self, report_id):
        evidence.set_scan_status(self.store, self.officer, report_id, "cleared")
        evidence.set_review_status(self.store, self.officer, report_id, "accepted")


class TestScopeExcludesMatrix(LabFixture):
    def test_a_valid_certificate_out_of_scope_preserves_the_report_and_fails(self):
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        out = evidence.attest_evidence(
            self.store, self.verifier, evidence_id=report["id"],
            certificate_id=cert["id"], matrix_reported="WASTEWATER")
        self.assertEqual(out["status"], "out_of_scope")
        self.assertEqual(out["verification"]["reasons"], ["MATRIX_NOT_IN_SCOPE"])
        # The certificate is genuinely valid — the *scope* is what fails.
        self.assertEqual(out["verification"]["scope"]["reasons"],
                         ["MATRIX_NOT_IN_SCOPE"])
        test = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"], required_matrix="WASTEWATER")
        self.assertFalse(test["satisfied"])
        self.assertEqual([b["code"] for b in test["blockers"]],
                         ["LAB_SCOPE_NOT_ESTABLISHED"])
        # Preserved: the bytes, the digest and the report's own text survive.
        kept = evidence.get_evidence_file(self.store, self.officer, report["id"])
        self.assertTrue(kept["original_bytes_retained"])
        self.assertEqual(kept["raw_digest"], report["raw_digest"])
        self.assertEqual(kept["result_text"], "pH 7.1")
        self.assertEqual(kept["attestations"][0]["status"], "out_of_scope")

    def test_an_in_scope_report_on_the_same_certificate_is_satisfied(self):
        cert = self.certificate(self.laboratory())
        report = self.report()
        self.accepted(report["id"])
        verdict = evidence.attest_evidence(
            self.store, self.verifier, evidence_id=report["id"],
            certificate_id=cert["id"], matrix_reported="DRINKING_WATER")
        self.assertEqual(verdict["status"], "in_scope")
        test = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"],
            required_matrix="DRINKING_WATER")
        self.assertTrue(test["satisfied"], test["blockers"])
        self.assertEqual(test["requirement_kind"], "laboratory_scope")

    def test_the_superseded_version_stays_preserved_but_satisfies_nothing(self):
        cert = self.certificate(self.laboratory())
        first = self.report(result_text="pH 7.1")
        self.accepted(first["id"])
        evidence.attest_evidence(self.store, self.verifier,
                                 evidence_id=first["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="DRINKING_WATER")
        # The corrected copy is the same document sampled at the same instant: without the
        # sample time it would be stamped "now", which no fixed certificate window can cover
        # (PR-70 — that was the failure this fixture caused at midnight).
        corrected = self.report(result_text="pH 7.4 corrected",
                                raw_content=b"corrected bytes (fictional)",
                                supersedes_id=first["id"])
        self.accepted(corrected["id"])
        evidence.attest_evidence(self.store, self.verifier,
                                 evidence_id=corrected["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="DRINKING_WATER")
        old = evidence.mandatory_evidence_test(
            self.store, self.officer, first["id"],
            required_matrix="DRINKING_WATER")
        self.assertFalse(old["satisfied"])
        self.assertIn("EVIDENCE_SUPERSEDED",
                      [b["code"] for b in old["blockers"]])
        self.assertTrue(old["report_preserved"])
        new = evidence.mandatory_evidence_test(
            self.store, self.officer, corrected["id"],
            required_matrix="DRINKING_WATER")
        self.assertTrue(new["satisfied"], new["blockers"])


class TestDatesAreTheTestDates(LabFixture):
    def test_the_scope_is_checked_at_the_sampling_date_not_the_issue_date(self):
        cert = self.certificate(
            self.laboratory(), certificate_number="CERT-DATES (fictional)",
            valid_from="2026-01-01", valid_to="2026-10-08")
        # Sampled inside the validity window, issued after it closed.
        report = self.report(issue_time="2026-10-12T10:00:00+05:30",
                             sampled_at="2026-10-07T16:40:00+05:30")
        verdict = evidence.verify_lab_scope(
            self.store, report["id"], cert["id"], "DRINKING_WATER")
        self.assertEqual(verdict["status"], "in_scope", verdict["reasons"])
        self.assertEqual(verdict["as_of"], "2026-10-07T11:10:00Z")
        self.assertEqual(verdict["as_of_basis"], "sampled")
        # The same certificate *is* expired if you ask about the issue date.
        by_issue = evidence.verify_lab_scope(
            self.store, report["id"], cert["id"], "DRINKING_WATER",
            as_of="2026-10-12T04:30:00Z")
        self.assertEqual(by_issue["status"], "out_of_scope")
        self.assertIn("CERTIFICATE_EXPIRED", by_issue["reasons"])

    def test_a_report_with_no_sampling_date_falls_back_and_says_so(self):
        cert = self.certificate(self.laboratory())
        report = self.report(sampled_at=None)
        verdict = evidence.verify_lab_scope(
            self.store, report["id"], cert["id"], "DRINKING_WATER")
        self.assertEqual(verdict["as_of_basis"], "issued")
        self.assertEqual(verdict["as_of"], "2026-10-09T04:30:00Z")

    def test_sampling_and_test_dates_are_ordered_and_not_in_the_future(self):
        with self.assertRaises(ApiError) as ctx:
            self.report(sampled_at="2026-10-07T16:40:00+05:30",
                        tested_at="2026-10-06T16:40:00+05:30")
        self.assertEqual(ctx.exception.code, "TIME_INCONSISTENT")
        with self.assertRaises(ApiError) as future:
            self.report(sampled_at=clock.instant(days=1))
        self.assertEqual(future.exception.code, "TIME_INCONSISTENT")


class TestRecognitionIsIndependent(LabFixture):
    def test_a_laboratory_recognised_for_one_matrix_is_not_recognised_for_another(self):
        lab = self.laboratory()
        cert = self.certificate(lab, scopes=[{"matrix": "WASTEWATER"}])
        report = self.report()
        verdict = evidence.verify_lab_scope(
            self.store, report["id"], cert["id"], "WASTEWATER",
            require_recognition=True)
        # The certificate claims the matrix; the register does not.
        self.assertEqual(verdict["status"], "out_of_scope")
        self.assertEqual(verdict["reasons"], ["RECOGNITION_SCOPE_MISMATCH"])
        self.assertEqual(verdict["recognition"]["status"], "recognised")
        self.assertFalse(verdict["recognition"]["covers_matrix"])
        self.assertFalse(verdict["recognition_established"])

    def test_recognition_is_not_required_unless_the_question_needs_it(self):
        lab = self.laboratory()
        cert = self.certificate(lab, scopes=[{"matrix": "WASTEWATER"}])
        report = self.report()
        lenient = evidence.verify_lab_scope(
            self.store, report["id"], cert["id"], "WASTEWATER")
        self.assertEqual(lenient["status"], "in_scope")
        self.assertEqual(lenient["reasons"], [])
        self.assertEqual(lenient["recognition"]["reasons"],
                         ["RECOGNITION_SCOPE_MISMATCH"])

    def test_a_withdrawn_recognition_cannot_be_vouched_for_by_the_certificate(self):
        lab = self.laboratory(scopes=[{"matrix": "WASTEWATER"}])
        cert = self.certificate(lab, scopes=[{"matrix": "WASTEWATER"}])
        report = self.report()
        self.accepted(report["id"])
        evidence.attest_evidence(self.store, self.verifier, evidence_id=report["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="WASTEWATER",
                                 require_recognition=True)
        evidence.withdraw_laboratory_recognition(
            self.store, self.verifier, lab["id"],
            basis_ref="NABL suspension notice (fictional)")
        test = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"], required_matrix="WASTEWATER",
            requirement_kind="statutory")
        codes = [b["code"] for b in test["blockers"]]
        self.assertIn("LAB_RECOGNITION_NOT_ESTABLISHED", codes)
        failure = [b for b in test["blockers"]
                   if b["code"] == "LAB_RECOGNITION_NOT_ESTABLISHED"][0]
        self.assertEqual(failure["laboratories"][0]["recognition_status"], "withdrawn")
        self.assertEqual(failure["laboratories"][0]["reasons"],
                         ["LAB_RECOGNITION_WITHDRAWN"])

    def test_a_lapsed_recognition_is_checked_at_the_test_date(self):
        lab = self.laboratory(recognised_from="2024-01-01",
                              recognised_to="2025-12-31",
                              scopes=[{"matrix": "WASTEWATER"}])
        cert = self.certificate(lab, scopes=[{"matrix": "WASTEWATER"}])
        report = self.report()
        verdict = evidence.verify_lab_scope(
            self.store, report["id"], cert["id"], "WASTEWATER",
            require_recognition=True)
        self.assertIn("LAB_RECOGNITION_EXPIRED", verdict["reasons"])
        self.assertEqual(verdict["recognition"]["status"], "expired")

    def test_a_certificate_must_cite_the_recognition_on_file(self):
        lab = self.laboratory()
        with self.assertRaises(ApiError) as missing:
            evidence.record_lab_certificate(
                self.store, self.preparer, certificate_number="CERT-NOACC",
                scopes=[{"matrix": "DRINKING_WATER"}], laboratory_id=lab["id"])
        self.assertEqual(missing.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as wrong:
            evidence.record_lab_certificate(
                self.store, self.preparer, certificate_number="CERT-WRONGACC",
                scopes=[{"matrix": "DRINKING_WATER"}], laboratory_id=lab["id"],
                accreditation_ref="NABL-GHOST-1")
        self.assertEqual(wrong.exception.code, "ACCREDITATION_MISMATCH")

    def test_an_unregistered_laboratory_has_no_independent_standing(self):
        cert = self.certificate()          # no laboratory at all
        report = self.report()
        verdict = evidence.verify_lab_scope(
            self.store, report["id"], cert["id"], "DRINKING_WATER",
            require_recognition=True)
        self.assertEqual(verdict["recognition"]["status"], "unrecorded")
        self.assertIn("LAB_RECOGNITION_UNRECORDED", verdict["reasons"])

    def test_the_register_refuses_duplicates_and_requires_accreditation(self):
        self.laboratory()
        with self.assertRaises(ApiError) as dup:
            self.laboratory()
        self.assertEqual(dup.exception.code, "LABORATORY_ALREADY_RECORDED")
        with self.assertRaises(ApiError) as no_acc:
            evidence.record_laboratory(
                self.store, self.preparer, name="Other lab (fictional)",
                accreditation_ref="", scopes=[{"matrix": "WASTEWATER"}])
        self.assertEqual(no_acc.exception.code, "MISSING_BASIS")


class TestIndependence(LabFixture):
    def test_the_recorder_of_the_report_cannot_verify_it(self):
        cert = self.certificate(self.laboratory())
        # The recorder here holds `evidence_verify` as well: the refusal is about
        # independence, not about permission.
        report = evidence.record_evidence_file(
            self.store, self.verifier, issuer="Konkan Analytical (fictional)",
            report_id="RPT-SELF (fictional)", issue_time="2026-10-09T10:00:00+05:30",
            sampled_at="2026-10-07T16:40:00+05:30",
            raw_content=b"self-recorded report (fictional)",
            batch_revision_id=self.rev)
        with self.assertRaises(ApiError) as ctx:
            evidence.attest_evidence(
                self.store, self.verifier, evidence_id=report["id"],
                certificate_id=cert["id"], matrix_reported="DRINKING_WATER")
        self.assertEqual(ctx.exception.code, "VERIFIER_MUST_DIFFER")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.extra["field"], "recorded_by")

    def test_the_recorder_of_the_certificate_cannot_verify_it(self):
        # The verifier records the certificate, then tries to attest against it.
        cert = evidence.record_lab_certificate(
            self.store, self.verifier, certificate_number="CERT-SELF",
            valid_from="2026-01-01", valid_to="2026-12-31",
            scopes=[{"matrix": "DRINKING_WATER"}])
        report = self.report()
        with self.assertRaises(ApiError) as ctx:
            evidence.attest_evidence(
                self.store, self.verifier, evidence_id=report["id"],
                certificate_id=cert["id"], matrix_reported="DRINKING_WATER")
        self.assertEqual(ctx.exception.code, "VERIFIER_MUST_DIFFER")
        self.assertEqual(ctx.exception.extra["field"], "certificate.recorded_by")

    def test_the_attestation_records_who_verified_and_as_of_what(self):
        cert = self.certificate(self.laboratory())
        report = self.report()
        out = evidence.attest_evidence(
            self.store, self.verifier, evidence_id=report["id"],
            certificate_id=cert["id"], matrix_reported="DRINKING_WATER")
        self.assertEqual(out["attestation_id"][:4], "ATT-")
        row = self.store.q1(
            "SELECT verified_by, as_of, as_of_basis, recognition_status, "
            "reasons_json FROM evidence_attestations WHERE id=?",
            (out["attestation_id"],))
        self.assertEqual(row["verified_by"], FARAH)
        self.assertEqual(row["as_of"], "2026-10-07T11:10:00Z")
        self.assertEqual(row["as_of_basis"], "sampled")
        self.assertEqual(row["recognition_status"], "recognised")
        self.assertEqual(row["reasons_json"], "[]")


class TestContractualCustodyIsNotAStatutoryRecord(LabFixture):
    def custody_chain(self):
        sample = custody.create_sample(
            self.store, self.preparer, batch_revision_id=self.rev,
            collection_actor="Field technician (fictional)",
            source_time="2026-10-07T16:40:00+05:30", seal_ref="SEAL-1")
        custody.record_handoff(self.store, self.preparer, sample_id=sample["id"],
                               sender_assertion="Handed to courier (fictional)")
        return sample

    def test_a_custody_chain_is_named_and_refused_as_a_statutory_record(self):
        self.custody_chain()
        report = self.report()
        self.accepted(report["id"])
        test = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"], required_matrix="WASTEWATER",
            requirement_kind="statutory")
        codes = [b["code"] for b in test["blockers"]]
        self.assertIn("CUSTODY_RECORD_IS_NOT_A_STATUTORY_RECORD", codes)
        refusal = [b for b in test["blockers"]
                   if b["code"] == "CUSTODY_RECORD_IS_NOT_A_STATUTORY_RECORD"][0]
        self.assertEqual(refusal["record_kind"], "CONTRACTUAL_CUSTODY")
        self.assertTrue(refusal["handoff_ids"])
        self.assertIsNone(test["official_reference"])

    def test_a_statutory_record_names_its_provision_and_issuer(self):
        report = self.report()
        with self.assertRaises(ApiError) as ctx:
            evidence.record_official_reference(
                self.store, self.preparer, requirement_kind="statutory",
                reference="MPCB-W-21/2026 (fictional)", evidence_id=report["id"])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.assertIn("statutory_basis", ctx.exception.extra["missing_field"])
        record = evidence.record_official_reference(
            self.store, self.preparer, requirement_kind="statutory",
            statutory_basis="Water Act 1974 s.21 (fictional citation)",
            issuer_ref="MPCB (fictional)",
            reference="MPCB-W-21/2026 (fictional)",
            exceptions_text="Analysis outside the consent limit (fictional)",
            evidence_id=report["id"])
        self.assertTrue(record["is_statutory"])
        self.assertEqual(record["exceptions_text"],
                         "Analysis outside the consent limit (fictional)")

    def test_a_contractual_reference_is_stored_as_not_statutory(self):
        report = self.report()
        record = evidence.record_official_reference(
            self.store, self.preparer, requirement_kind="contractual",
            reference="Contract C-9 clause 14 (fictional)",
            evidence_id=report["id"])
        self.assertFalse(record["is_statutory"])
        test = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"], required_matrix="WASTEWATER",
            requirement_kind="statutory")
        self.assertIsNone(test["official_reference"])
        self.assertIn("MISSING_OFFICIAL_REFERENCE",
                      [b["code"] for b in test["blockers"]])

    def test_a_statutory_requirement_still_needs_the_scope(self):
        cert = self.certificate(self.laboratory())
        report = self.report()
        self.accepted(report["id"])
        evidence.attest_evidence(self.store, self.verifier, evidence_id=report["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="DRINKING_WATER")
        evidence.record_official_reference(
            self.store, self.preparer, requirement_kind="statutory",
            statutory_basis="Water Act 1974 s.21 (fictional citation)",
            issuer_ref="MPCB (fictional)", reference="MPCB-W-21/2026 (fictional)",
            evidence_id=report["id"])
        ok = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"],
            required_matrix="DRINKING_WATER", requirement_kind="statutory")
        self.assertTrue(ok["satisfied"], ok["blockers"])
        self.assertEqual(ok["official_reference"]["reference"],
                         "MPCB-W-21/2026 (fictional)")
        # The same record does not make the *other* matrix any less excluded.
        bad = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"],
            required_matrix="WASTEWATER", requirement_kind="statutory")
        self.assertFalse(bad["satisfied"])
        self.assertIn("LAB_SCOPE_NOT_ESTABLISHED",
                      [b["code"] for b in bad["blockers"]])

    def test_a_contractual_requirement_is_answered_by_the_chain_alone(self):
        report = self.report()
        self.accepted(report["id"])
        before = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"], required_matrix="WASTEWATER",
            requirement_kind="contractual")
        self.assertFalse(before["satisfied"])
        self.assertIn("CUSTODY_RECORD_MISSING",
                      [b["code"] for b in before["blockers"]])
        sample = self.custody_chain()
        handoff = self.store.q1(
            "SELECT id FROM custody_handoffs WHERE sample_id=?", (sample["id"],))
        custody.accept_handoff(self.store, self.officer, handoff_id=handoff["id"],
                               acceptance_ref="Store receipt SR-1 (fictional)")
        after = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"], required_matrix="WASTEWATER",
            requirement_kind="contractual")
        self.assertTrue(after["satisfied"], after["blockers"])
        self.assertEqual(after["basis"], "CONTRACTUAL_CUSTODY")


class TestDeficienciesArePreserved(LabFixture):
    def test_a_deficiency_blocks_reliance_and_survives_its_resolution(self):
        cert = self.certificate(self.laboratory())
        report = self.report()
        self.accepted(report["id"])
        evidence.attest_evidence(self.store, self.verifier, evidence_id=report["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="DRINKING_WATER")
        deficiency = evidence.record_deficiency(
            self.store, self.officer, subject_type="certificate",
            subject_id=cert["id"], code="ATTACHMENT_ILLEGIBLE",
            reason="The scanned scope annexure is unreadable (fictional).",
            source_ref="Review note RN-37 (fictional)")
        self.assertTrue(deficiency["open"])
        blocked = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"],
            required_matrix="DRINKING_WATER")
        self.assertFalse(blocked["satisfied"])
        self.assertIn("DEFICIENCY_PRESERVED",
                      [b["code"] for b in blocked["blockers"]])
        self.assertEqual(blocked["deficiencies"][0]["code"], "ATTACHMENT_ILLEGIBLE")
        evidence.resolve_deficiency(
            self.store, self.verifier, deficiency["id"],
            resolved_by_reference="Legible annexure supplied (fictional)")
        clarified = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"],
            required_matrix="DRINKING_WATER")
        self.assertTrue(clarified["satisfied"], clarified["blockers"])
        # Preserved: the deficiency is still in the history, marked closed.
        history = evidence.deficiencies_for(self.store, "certificate", cert["id"])
        self.assertEqual(len(history), 1)
        self.assertFalse(history[0]["open"])
        self.assertTrue(history[0]["preserved"])
        self.assertEqual(history[0]["resolved_by_reference"],
                         "Legible annexure supplied (fictional)")
        self.assertEqual(
            evidence.get_lab_certificate(self.store, self.officer, cert["id"])
            ["deficiencies"][0]["id"], deficiency["id"])

    def test_deficiency_codes_are_a_catalogue_not_free_text(self):
        report = self.report()
        with self.assertRaises(ApiError) as ctx:
            evidence.record_deficiency(
                self.store, self.officer, subject_type="evidence",
                subject_id=report["id"], code="SOMETHING_ELSE",
                reason="(fictional)")
        self.assertEqual(ctx.exception.code, "UNKNOWN_DEFICIENCY_CODE")
        self.assertIn("SCOPE_EXCLUDED", ctx.exception.extra["allowed"])
        with self.assertRaises(ApiError) as reason:
            evidence.record_deficiency(
                self.store, self.officer, subject_type="evidence",
                subject_id=report["id"], code="SCOPE_EXCLUDED", reason="")
        self.assertEqual(reason.exception.code, "MISSING_BASIS")

    def test_a_deficiency_needs_a_real_subject_and_one_resolution(self):
        with self.assertRaises(ApiError) as ghost:
            evidence.record_deficiency(
                self.store, self.officer, subject_type="evidence",
                subject_id="EVD-GHOST", code="SCOPE_EXCLUDED",
                reason="(fictional)")
        self.assertEqual(ghost.exception.status, 404)
        report = self.report()
        deficiency = evidence.record_deficiency(
            self.store, self.officer, subject_type="evidence",
            subject_id=report["id"], code="SCOPE_EXCLUDED",
            reason="Matrix not covered (fictional).")
        evidence.resolve_deficiency(self.store, self.verifier, deficiency["id"],
                                    resolved_by_reference="Corrected (fictional)")
        with self.assertRaises(ApiError) as again:
            evidence.resolve_deficiency(self.store, self.verifier, deficiency["id"],
                                        resolved_by_reference="Again (fictional)")
        self.assertEqual(again.exception.code, "DEFICIENCY_ALREADY_RESOLVED")

    def test_everything_wrong_with_a_report_is_readable_with_it(self):
        report = self.report()
        evidence.record_deficiency(
            self.store, self.officer, subject_type="evidence",
            subject_id=report["id"], code="ISSUER_UNVERIFIED",
            reason="Issuer could not be reached (fictional).")
        kept = evidence.get_evidence_file(self.store, self.officer, report["id"])
        self.assertEqual([d["code"] for d in kept["deficiencies"]],
                         ["ISSUER_UNVERIFIED"])
        self.assertTrue(kept["original_bytes_retained"])
        self.assertEqual(kept["official_references"], [])
        self.assertFalse(kept["is_statutory_record"])


class TestTheReplayIsReproducible(unittest.TestCase):
    def test_the_a18_command_replays_the_acceptance(self):
        import contextlib
        import io
        import tempfile
        from app.db import Store

        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = evidence._cli(["a18", "--db", f"{tmp}/a18.db"])
            text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("verification: out_of_scope", text)
        self.assertIn("MATRIX_NOT_IN_SCOPE", text)
        self.assertIn("(sampled date)", text)
        self.assertIn("satisfied=False blockers ['LAB_SCOPE_NOT_ESTABLISHED']", text)
        self.assertIn("CUSTODY_RECORD_IS_NOT_A_STATUTORY_RECORD", text)
        self.assertIn("report preserved: True", text)


if __name__ == "__main__":
    unittest.main()
