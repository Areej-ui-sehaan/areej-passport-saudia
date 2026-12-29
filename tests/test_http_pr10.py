"""PR-10 HTTP contract: quarantine/review gates and decision flagging."""
from app.seed import ASHA, EPC_ORG, FARAH, MEERA, UTIL_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture


class TestPr10Http(HttpFixture):
    def _batch_rev(self, token):
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": project_id(self.store),
            "opening_litres_raw": "12 kL", "opening_state": "measured"},
            token=token)
        self.assertEqual(status, 201, batch)
        return batch["revisions"][0]["id"]

    def _import(self, token, rev, **extra):
        body = {"issuer": "LabCo (fictional)", "report_id": "RPT-HTTP10",
                "issue_time": "2026-10-08T10:00:00+05:30",
                "result_text": "pH 7.1", "raw_content": "v1 bytes",
                "batch_revision_id": rev}
        body.update(extra)
        status, ev = self.call("POST", "/v1/evidence-files", body, token=token)
        self.assertEqual(status, 201, ev)
        return ev

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-48")

    def test_import_cannot_self_clear_or_self_accept(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        rev = self._batch_rev(preparer)
        ev = self._import(preparer, rev, scan_status="cleared",
                          review_status="accepted")
        self.assertEqual(ev["scan_status"], "quarantined")
        self.assertEqual(ev["review_status"], "pending")

    def test_scan_and_review_gates_before_mandatory_passes(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG)
        rev = self._batch_rev(preparer)
        ev = self._import(preparer, rev)
        status, cert = self.call("POST", "/v1/lab-certificates", {
            "certificate_number": "NABL-HTTP10", "valid_from": "2026-01-01",
            "valid_to": "2027-12-31", "scopes": [{"matrix": "WASTEWATER"}]},
            token=preparer)
        self.assertEqual(status, 201, cert)
        status, att = self.call(
            "POST", f"/v1/evidence-files/{ev['id']}/attestations",
            {"certificate_id": cert["id"], "matrix_reported": "WASTEWATER"},
            token=admin)
        self.assertEqual((status, att["status"]), (201, "in_scope"), att)

        def mandatory():
            status, mt = self.call(
                "GET", f"/v1/evidence-files/{ev['id']}/mandatory-test"
                       "?required_matrix=WASTEWATER", token=preparer)
            self.assertEqual(status, 200, mt)
            return mt

        self.assertFalse(mandatory()["satisfied"])  # quarantined + unreviewed
        status, cleared = self.call(
            "POST", f"/v1/evidence-files/{ev['id']}/scan-status",
            {"scan_status": "cleared"}, token=admin)
        self.assertEqual(status, 200, cleared)
        self.assertFalse(mandatory()["satisfied"])  # still unreviewed
        status, reviewed = self.call(
            "POST", f"/v1/evidence-files/{ev['id']}/review-status",
            {"review_status": "accepted"}, token=admin)
        self.assertEqual(status, 200, reviewed)
        self.assertEqual(reviewed["review_status"], "accepted")
        self.assertTrue(mandatory()["satisfied"])

    def test_correction_flags_decision_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        officer = self.dev_token(MEERA, UTIL_ORG)
        rev = self._batch_rev(preparer)
        v1 = self._import(preparer, rev)
        status, dec = self.call("POST", "/v1/decisions", {
            "revision_id": rev, "intent": "EXTERNAL_AUTHORISATION",
            "issuer_org_id": UTIL_ORG, "external_ref": "EXT-HTTP10"},
            token=preparer)
        self.assertEqual(status, 201, dec)
        status, verified = self.call(
            "POST", f"/v1/decisions/{dec['id']}/verify", {}, token=officer)
        self.assertEqual(status, 200, verified)
        self.assertEqual(verified["reliance_status"],
                         "verified_external_authorisation")
        v2 = self._import(preparer, rev, raw_content="v2 corrected bytes",
                          result_text="pH 7.4 corrected",
                          supersedes_id=v1["id"])
        self.assertEqual(v2["flagged_decision_ids"], [dec["id"]])
        status, got = self.call("GET", f"/v1/decisions/{dec['id']}",
                                token=preparer)
        self.assertEqual(status, 200, got)
        self.assertTrue(got["flagged_for_review"])
        self.assertEqual(got["reliance_status"], "flagged_for_review")
        status, diff = self.call(
            "GET", f"/v1/evidence-files/{v2['id']}/diff", token=preparer)
        self.assertEqual(status, 200, diff)
        self.assertTrue(diff["raw_digest_changed"])
