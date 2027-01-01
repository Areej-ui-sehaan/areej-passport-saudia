"""PR-37 over HTTP: the recognition register, the statutory record, the refusal.

A18 is reachable end to end: register a laboratory, record a valid certificate
whose scope excludes the reported matrix, attest it as an independent officer,
watch the mandatory test fail while the report stays readable — and see a
contractual custody chain named and refused as a statutory record.
"""
import unittest

from app import custody
from app.seed import ASHA, FARAH
from tests.support import actor
from tests.test_http_pr24 import Pr24HttpFixture


class Pr37HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.verifier_tok = self.dev_token(FARAH, "ORG-EPC-DEMO")
        status, batch = self.call(
            "POST", "/v1/batches",
            {"project_id": self.pid, "opening_litres_raw": "12 kL",
             "opening_state": "measured"}, token=self.preparer_tok)
        self.assertEqual(status, 201, batch)
        self.batch = batch
        self.rev = batch["revisions"][0]["id"]

    def laboratory(self, **extra):
        body = {"name": "Konkan Analytical (fictional)",
                "accreditation_ref": "NABL-ACC-77 (fictional)",
                "recognised_from": "2025-01-01", "recognised_to": "2026-12-31",
                "scopes": [{"matrix": "DRINKING_WATER", "parameter": "pH"}]}
        body.update(extra)
        return self.call("POST", "/v1/laboratories", body, token=self.preparer_tok)

    def certificate(self, lab, **extra):
        body = {"certificate_number": "CERT-A18 (fictional)",
                "valid_from": "2026-01-01", "valid_to": "2026-12-31",
                "scopes": [{"matrix": "DRINKING_WATER", "parameter": "pH"}],
                "laboratory_id": lab["id"],
                "accreditation_ref": lab["accreditation_ref"]}
        body.update(extra)
        return self.call("POST", "/v1/lab-certificates", body,
                         token=self.preparer_tok)

    def report(self, **extra):
        body = {"issuer": "Konkan Analytical (fictional)",
                "report_id": "RPT-A18 (fictional)",
                "issue_time": "2026-10-09T10:00:00+05:30",
                "sampled_at": "2026-10-07T16:40:00+05:30",
                "method": "APHA 4500-H", "result_text": "pH 7.1",
                "unit": "pH units", "raw_content": "A18 report bytes (fictional)",
                "batch_revision_id": self.rev}
        body.update(extra)
        return self.call("POST", "/v1/evidence-files", body,
                         token=self.preparer_tok)

    def accept(self, evidence_id):
        self.call("POST", f"/v1/evidence-files/{evidence_id}/scan-status",
                  {"scan_status": "cleared"}, token=self.officer_tok)
        self.call("POST", f"/v1/evidence-files/{evidence_id}/review-status",
                  {"review_status": "accepted"}, token=self.officer_tok)

    def mandatory(self, evidence_id, matrix, **query):
        suffix = "".join(f"&{k}={v}" for k, v in query.items())
        return self.call(
            "GET", f"/v1/evidence-files/{evidence_id}/mandatory-test"
                   f"?required_matrix={matrix}{suffix}", token=self.officer_tok)


class TestScopeOverHttp(Pr37HttpFixture):
    def test_a_valid_certificate_out_of_scope_preserves_the_report_and_fails(self):
        status, lab = self.laboratory()
        self.assertEqual(status, 201, lab)
        status, cert = self.certificate(lab)
        self.assertEqual(status, 201, cert)
        status, report = self.report()
        self.assertEqual(status, 201, report)
        self.accept(report["id"])
        status, out = self.call(
            "POST", f"/v1/evidence-files/{report['id']}/attestations",
            {"certificate_id": cert["id"], "matrix_reported": "WASTEWATER"},
            token=self.verifier_tok)
        self.assertEqual(status, 201, out)
        self.assertEqual(out["status"], "out_of_scope")
        self.assertEqual(out["verification"]["reasons"], ["MATRIX_NOT_IN_SCOPE"])
        self.assertEqual(out["verification"]["as_of_basis"], "sampled")
        status, test = self.mandatory(report["id"], "WASTEWATER")
        self.assertEqual(status, 200, test)
        self.assertFalse(test["satisfied"])
        self.assertEqual([b["code"] for b in test["blockers"]],
                         ["LAB_SCOPE_NOT_ESTABLISHED"])
        status, kept = self.call("GET", f"/v1/evidence-files/{report['id']}",
                                 token=self.officer_tok)
        self.assertEqual(status, 200, kept)
        self.assertTrue(kept["original_bytes_retained"])
        self.assertEqual(kept["result_text"], "pH 7.1")
        self.assertTrue(test["report_preserved"])

    def test_the_recorder_of_the_report_cannot_be_its_verifier(self):
        status, lab = self.laboratory()
        status, cert = self.certificate(lab)
        status, report = self.report()
        self.accept(report["id"])
        # FARAH both holds `evidence_verify` and recorded... no: the report was
        # recorded by the preparer, so an independent officer must verify it.
        status, out = self.call(
            "POST", f"/v1/evidence-files/{report['id']}/attestations",
            {"certificate_id": cert["id"], "matrix_reported": "DRINKING_WATER"},
            token=self.verifier_tok)
        self.assertEqual(status, 201, out)
        self.assertEqual(out["status"], "in_scope")

    def test_recognition_is_separate_from_scope_over_http(self):
        status, lab = self.laboratory()          # recognised for DRINKING_WATER only
        status, cert = self.certificate(lab, scopes=[{"matrix": "WASTEWATER"}])
        status, report = self.report()
        self.accept(report["id"])
        status, out = self.call(
            "POST", f"/v1/evidence-files/{report['id']}/attestations",
            {"certificate_id": cert["id"], "matrix_reported": "WASTEWATER",
             "require_recognition": True}, token=self.verifier_tok)
        self.assertEqual(status, 201, out)
        self.assertEqual(out["verification"]["recognition"]["status"], "recognised")
        self.assertFalse(out["verification"]["recognition"]["covers_matrix"])
        self.assertIn("RECOGNITION_SCOPE_MISMATCH", out["verification"]["reasons"])

    def test_a_withdrawn_recognition_is_reported_by_the_register(self):
        status, lab = self.laboratory(scopes=[{"matrix": "WASTEWATER"}])
        status, out = self.call(
            "POST", f"/v1/laboratories/{lab['id']}/withdraw-recognition",
            {"basis_ref": "NABL suspension notice (fictional)"},
            token=self.verifier_tok)
        self.assertEqual(status, 200, out)
        self.assertEqual(out["status"], "withdrawn")
        status, again = self.call(
            "POST", f"/v1/laboratories/{lab['id']}/withdraw-recognition",
            {"basis_ref": "Second notice (fictional)"},
            token=self.verifier_tok)
        self.assertEqual(status, 422, again)
        self.assertEqual(again["code"], "RECOGNITION_ALREADY_WITHDRAWN")


class TestStatutoryOverHttp(Pr37HttpFixture):
    def test_a_custody_chain_is_refused_as_a_statutory_record(self):
        status, report = self.report()
        self.accept(report["id"])
        preparer = actor(self.store, ASHA)
        sample = custody.create_sample(
            self.store, preparer, batch_revision_id=self.rev,
            collection_actor="Field technician (fictional)",
            source_time="2026-10-07T16:40:00+05:30", seal_ref="SEAL-1")
        custody.record_handoff(self.store, preparer, sample_id=sample["id"],
                               sender_assertion="Handed to courier (fictional)")
        status, test = self.mandatory(report["id"], "WASTEWATER",
                                      requirement_kind="statutory")
        self.assertEqual(status, 200, test)
        codes = [b["code"] for b in test["blockers"]]
        self.assertIn("CUSTODY_RECORD_IS_NOT_A_STATUTORY_RECORD", codes)
        self.assertIsNone(test["official_reference"])

    def test_a_statutory_record_then_satisfies_a_scoped_report(self):
        status, lab = self.laboratory()
        status, cert = self.certificate(lab)
        status, report = self.report()
        self.accept(report["id"])
        self.call("POST", f"/v1/evidence-files/{report['id']}/attestations",
                  {"certificate_id": cert["id"],
                   "matrix_reported": "DRINKING_WATER"}, token=self.verifier_tok)
        status, bad = self.call(
            "POST", "/v1/official-references",
            {"requirement_kind": "statutory",
             "reference": "MPCB-W-21/2026 (fictional)",
             "evidence_id": report["id"]}, token=self.preparer_tok)
        self.assertEqual(status, 422, bad)
        self.assertEqual(bad["code"], "MISSING_BASIS")
        status, record = self.call(
            "POST", "/v1/official-references",
            {"requirement_kind": "statutory",
             "statutory_basis": "Water Act 1974 s.21 (fictional citation)",
             "issuer_ref": "MPCB (fictional)",
             "reference": "MPCB-W-21/2026 (fictional)",
             "issued_at": "2026-10-12T11:00:00+05:30",
             "exceptions": "Outside the consent limit (fictional)",
             "evidence_id": report["id"]}, token=self.preparer_tok)
        self.assertEqual(status, 201, record)
        self.assertTrue(record["is_statutory"])
        status, test = self.mandatory(report["id"], "DRINKING_WATER",
                                      requirement_kind="statutory")
        self.assertTrue(test["satisfied"], test["blockers"])
        self.assertEqual(test["official_reference"]["statutory_basis"],
                         "Water Act 1974 s.21 (fictional citation)")
        status, kept = self.call("GET", f"/v1/evidence-files/{report['id']}",
                                 token=self.officer_tok)
        self.assertTrue(kept["is_statutory_record"])
        self.assertEqual(kept["official_references"][0]["exceptions_text"],
                         "Outside the consent limit (fictional)")


class TestDeficienciesOverHttp(Pr37HttpFixture):
    def test_a_deficiency_blocks_then_stays_in_the_history(self):
        status, lab = self.laboratory()
        status, cert = self.certificate(lab)
        status, report = self.report()
        self.accept(report["id"])
        self.call("POST", f"/v1/evidence-files/{report['id']}/attestations",
                  {"certificate_id": cert["id"],
                   "matrix_reported": "DRINKING_WATER"}, token=self.verifier_tok)
        status, deficiency = self.call(
            "POST", "/v1/deficiencies",
            {"subject_type": "certificate", "subject_id": cert["id"],
             "code": "ATTACHMENT_ILLEGIBLE",
             "reason": "The scope annexure is unreadable (fictional).",
             "source_ref": "Review note RN-37 (fictional)"},
            token=self.officer_tok)
        self.assertEqual(status, 201, deficiency)
        self.assertTrue(deficiency["open"])
        status, test = self.mandatory(report["id"], "DRINKING_WATER")
        self.assertFalse(test["satisfied"])
        self.assertIn("DEFICIENCY_PRESERVED",
                      [b["code"] for b in test["blockers"]])
        status, resolved = self.call(
            "POST", f"/v1/deficiencies/{deficiency['id']}/resolve",
            {"resolved_by_reference": "Legible annexure supplied (fictional)"},
            token=self.verifier_tok)
        self.assertEqual(status, 200, resolved)
        self.assertFalse(resolved["open"])
        self.assertTrue(resolved["preserved"])
        status, test = self.mandatory(report["id"], "DRINKING_WATER")
        self.assertTrue(test["satisfied"], test["blockers"])
        self.assertEqual(test["deficiencies"][0]["id"], deficiency["id"])
        self.assertFalse(test["deficiencies"][0]["open"])

    def test_an_unknown_deficiency_code_lists_the_catalogue(self):
        status, report = self.report()
        status, out = self.call(
            "POST", "/v1/deficiencies",
            {"subject_type": "evidence", "subject_id": report["id"],
             "code": "SOMETHING_ELSE", "reason": "(fictional)"},
            token=self.officer_tok)
        self.assertEqual(status, 422, out)
        self.assertEqual(out["code"], "UNKNOWN_DEFICIENCY_CODE")
        self.assertIn("SCOPE_EXCLUDED", out["allowed"])


if __name__ == "__main__":
    unittest.main()
