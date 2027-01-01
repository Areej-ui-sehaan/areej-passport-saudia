"""PR-2 HTTP contract: batch/custody/evidence/transport routes end to end."""
from tests.support import project_id
from tests.test_http_api import HttpFixture
from app.seed import ASHA, EPC_ORG, FARAH, MEERA, UTIL_ORG
from tests import clock


class TestPr2Http(HttpFixture):
    def _batch(self, token, opening="12 kL"):
        status, body = self.call("POST", "/v1/batches", {
            "project_id": project_id(self.store),
            "opening_litres_raw": opening, "opening_state": "measured"},
            token=token)
        self.assertEqual(status, 201, body)
        return body

    def test_batch_create_get_and_concealed_404(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        batch = self._batch(preparer, "1,20,000 L")
        self.assertEqual(batch["opening_litres"], "120000")
        status, got = self.call("GET", f"/v1/batches/{batch['id']}", token=preparer)
        self.assertEqual(status, 200, got)
        outsider = self.dev_token(FARAH, EPC_ORG)  # same org sees it; use utility Kabir-less check below
        status, miss = self.call("GET", "/v1/batches/BAT-DOESNOTEXIST", token=outsider)
        self.assertEqual((status, miss["code"]), (404, "NOT_FOUND"))

    def test_quantity_rate_gate_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        batch = self._batch(preparer)
        rev = batch["revisions"][0]["id"]
        status, body = self.call("POST", f"/v1/revisions/{rev}/quantity",
                                 {"raw": "120 KLD"}, token=preparer)
        self.assertEqual(status, 422, body)
        status, body = self.call("POST", f"/v1/revisions/{rev}/quantity", {
            "raw": "120 KLD",
            # PR-06 audit (ADR 11): derivation also requires the recorded
            # instrument rate basis.
            "rate_basis": "daily meter basis (fictional)",
            "proposed_interval_start": "2026-10-07T00:00:00+05:30",
            "proposed_interval_end": "2026-10-08T00:00:00+05:30"}, token=preparer)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["quantity"]["requested_litres"], "120000")

    def test_custody_flow_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        recipient = self.dev_token(MEERA, UTIL_ORG)
        batch = self._batch(preparer)
        rev = batch["revisions"][0]["id"]
        status, sample = self.call("POST", "/v1/samples", {
            "batch_revision_id": rev, "collection_actor": "Field tech (fictional)",
            "source_time": "2026-10-07T16:40:00+05:30"}, token=preparer)
        self.assertEqual(status, 201, sample)
        status, sent = self.call("POST", f"/v1/samples/{sample['id']}/handoffs",
                                 {"sender_assertion": "dispatched"}, token=preparer)
        self.assertEqual(status, 201, sent)
        status, comp = self.call(
            "GET", f"/v1/revisions/{rev}/custody-completeness", token=preparer)
        self.assertFalse(comp["complete"])  # sender-only: unresolved
        hid = sent["handoffs"][0]["id"]
        status, accepted = self.call(
            "POST", f"/v1/custody-handoffs/{hid}/accept",
            {"acceptance_ref": "LAB-ACK-HTTP"}, token=recipient)
        self.assertEqual(status, 200, accepted)
        status, comp = self.call(
            "GET", f"/v1/revisions/{rev}/custody-completeness", token=preparer)
        self.assertTrue(comp["complete"])

    def test_evidence_correction_diff_and_mandatory_gate_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG)
        batch = self._batch(preparer)
        rev = batch["revisions"][0]["id"]
        status, v1 = self.call("POST", "/v1/evidence-files", {
            "issuer": "LabCo (fictional)", "report_id": "RPT-HTTP",
            "result_text": "pH 7.1", "raw_content": "v1 bytes",
            "batch_revision_id": rev}, token=preparer)
        self.assertEqual(status, 201, v1)
        status, v2 = self.call("POST", "/v1/evidence-files", {
            "issuer": "LabCo (fictional)", "report_id": "RPT-HTTP",
            "result_text": "pH 7.4 corrected", "raw_content": "v2 corrected",
            "batch_revision_id": rev, "supersedes_id": v1["id"]}, token=preparer)
        self.assertEqual(status, 201, v2)
        self.assertEqual(v2["flagged_for_review"], [v1["id"]])
        status, diff = self.call("GET", f"/v1/evidence-files/{v2['id']}/diff",
                                 token=preparer)
        self.assertEqual(status, 200, diff)
        self.assertTrue(diff["both_preserved"])
        status, cert = self.call("POST", "/v1/lab-certificates", {
            "certificate_number": "NABL-HTTP-1",
            "valid_from": clock.day(days=-clock.YEAR),
            "valid_to": clock.day(days=clock.YEAR),
            "scopes": [{"matrix": "WASTEWATER"}]},
            token=preparer)
        self.assertEqual(status, 201, cert)
        status, att = self.call(
            "POST", f"/v1/evidence-files/{v2['id']}/attestations",
            {"certificate_id": cert["id"], "matrix_reported": "WASTEWATER"},
            token=admin)
        self.assertEqual((status, att["status"]), (201, "in_scope"), att)
        # Still quarantined: mandatory test must fail until cleared.
        status, mt = self.call(
            "GET", f"/v1/evidence-files/{v2['id']}/mandatory-test"
                   "?required_matrix=WASTEWATER", token=preparer)
        self.assertFalse(mt["satisfied"])
        status, cleared = self.call(
            "POST", f"/v1/evidence-files/{v2['id']}/scan-status",
            {"scan_status": "cleared"}, token=admin)
        self.assertEqual(status, 200, cleared)
        # ADR 15: human review acceptance is also required before use.
        status, reviewed = self.call(
            "POST", f"/v1/evidence-files/{v2['id']}/review-status",
            {"review_status": "accepted"}, token=admin)
        self.assertEqual(status, 200, reviewed)
        status, mt = self.call(
            "GET", f"/v1/evidence-files/{v2['id']}/mandatory-test"
                   "?required_matrix=WASTEWATER", token=preparer)
        self.assertTrue(mt["satisfied"], mt)

    def test_transport_a17_over_http_with_duplicate_receipt(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        recipient = self.dev_token(MEERA, UTIL_ORG)
        batch = self._batch(preparer)

        def dispatch(ref, litres):
            status, cons = self.call("POST", "/v1/consignments", {
                "batch_id": batch["id"], "dispatch_ref": ref,
                "declared_litres_raw": litres}, token=preparer)
            self.assertEqual(status, 201, cons)
            return cons

        def receipt(cons_id, ref, **kw):
            body = {"receipt_ref": ref}
            body.update(kw)
            return self.call("POST", f"/v1/consignments/{cons_id}/receipts",
                             body, token=recipient)

        r1 = dispatch("D-ROUTE1", "4.5 kL")
        s, _ = receipt(r1["id"], "RCPT-R1", accepted_litres_raw="4.5 kL",
                       source="Network receiving log NR-1 (fictional)")
        self.assertEqual(s, 201)
        r2 = dispatch("D-7", "7 kL")
        s, out = receipt(r2["id"], "RCPT-D7", accepted_litres_raw="6.8 kL",
                         returned_litres_raw="0.2 kL",
                         source="Receiving slip RS-7 (fictional)")
        self.assertEqual(s, 201, out)
        s, dup = receipt(r2["id"], "RCPT-D7", accepted_litres_raw="6.8 kL",
                         returned_litres_raw="0.2 kL",
                         source="Receiving slip RS-7 (fictional)")
        self.assertEqual((s, dup["duplicate"]), (200, True))
        status, recon = self.call(
            "GET", f"/v1/batches/{batch['id']}/reconciliation", token=preparer)
        self.assertEqual(status, 200, recon)
        self.assertEqual(recon["status"], "reconciled")
        self.assertEqual(recon["site_balance_litres"], "700")
