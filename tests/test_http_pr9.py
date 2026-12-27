"""PR-9 HTTP contract: PR-09 custody receipt binding and disposition."""
from app.seed import ASHA, EPC_ORG, FARAH, MEERA, UTIL_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture


class TestPr9Http(HttpFixture):
    def _batch_rev(self, token):
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": project_id(self.store),
            "opening_litres_raw": "12 kL", "opening_state": "measured"},
            token=token)
        self.assertEqual(status, 201, batch)
        return batch["revisions"][0]["id"]

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-18")

    def test_named_recipient_binding_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG)
        recipient = self.dev_token(MEERA, UTIL_ORG)
        rev = self._batch_rev(preparer)
        status, sample = self.call("POST", "/v1/samples", {
            "batch_revision_id": rev,
            "collection_actor": "Field tech (fictional)",
            "source_time": "2026-10-07T16:40:00+05:30",
            "location_ref": "P-2 sampling point (fictional)",
            "storage_ref": "STO-HTTP-1 (fictional)",
            "custodian": "Field tech (fictional)"}, token=preparer)
        self.assertEqual(status, 201, sample)
        self.assertEqual(sample["storage_ref"], "STO-HTTP-1 (fictional)")
        status, sent = self.call(
            "POST", f"/v1/samples/{sample['id']}/handoffs", {
                "sender_assertion": "dispatched to lab (fictional)",
                "intended_recipient": MEERA}, token=preparer)
        self.assertEqual(status, 201, sent)
        self.assertEqual(sent["handoffs"][0]["sender_org"], EPC_ORG)
        hid = sent["handoffs"][0]["id"]
        # EPC org-admin holds the accept grant but is not the named recipient.
        status, body = self.call(
            "POST", f"/v1/custody-handoffs/{hid}/accept",
            {"acceptance_ref": "WRONG-PARTY"}, token=admin)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "WRONG_RECIPIENT")
        status, accepted = self.call(
            "POST", f"/v1/custody-handoffs/{hid}/accept",
            {"acceptance_ref": "LAB-ACK-HTTP"}, token=recipient)
        self.assertEqual(status, 200, accepted)
        self.assertEqual(accepted["custodian"], MEERA)
        status, comp = self.call(
            "GET", f"/v1/revisions/{rev}/custody-completeness",
            token=preparer)
        self.assertTrue(comp["complete"])
        status, done = self.call(
            "POST", f"/v1/samples/{sample['id']}/final-disposition",
            {"final_disposition": "analysed (fictional)"}, token=preparer)
        self.assertEqual(status, 200, done)
        self.assertEqual(done["status"], "closed")

    def test_sender_only_and_bare_denial_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        recipient = self.dev_token(MEERA, UTIL_ORG)
        rev = self._batch_rev(preparer)
        status, sample = self.call("POST", "/v1/samples", {
            "batch_revision_id": rev,
            "collection_actor": "Field tech (fictional)",
            "source_time": "2026-10-07T16:40:00+05:30"}, token=preparer)
        self.assertEqual(status, 201, sample)
        status, sent = self.call(
            "POST", f"/v1/samples/{sample['id']}/handoffs",
            {"sender_assertion": "dispatched"}, token=preparer)
        self.assertEqual(status, 201, sent)
        hid = sent["handoffs"][0]["id"]
        status, comp = self.call(
            "GET", f"/v1/revisions/{rev}/custody-completeness",
            token=preparer)
        self.assertFalse(comp["complete"])  # sender assertion only
        status, body = self.call(
            "POST", f"/v1/custody-handoffs/{hid}/accept",
            {"acceptance_ref": "DENY-HTTP", "receipt_status": "denied"},
            token=recipient)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
