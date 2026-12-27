"""PR-6 HTTP contract: PR-06 quantity capture over /v1 - unit retention,
rate-basis gate, window originals, negative-rate refusal."""
from app.seed import ASHA, EPC_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture


class TestPr6Http(HttpFixture):
    def _revision(self, token):
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": project_id(self.store),
            "opening_litres_raw": "12 kL", "opening_state": "measured"},
            token=token)
        self.assertEqual(status, 201, batch)
        return batch["revisions"][0]["id"]

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-30")

    def test_unit_retention_and_window_originals_over_http(self):
        token = self.dev_token(ASHA, EPC_ORG)
        rev = self._revision(token)
        status, body = self.call("POST", f"/v1/revisions/{rev}/quantity", {
            "raw": "12 kL", "state": "measured",
            "proposed_interval_start": "2026-10-07T00:00:00+05:30",
            "proposed_interval_end": "2026-10-08T00:00:00+05:30",
            "time_zone": "Asia/Kolkata", "precision": "100 L"}, token=token)
        self.assertEqual(status, 200, body)
        q = body["quantity"]
        self.assertEqual(q["unit"], "KL")
        self.assertEqual(q["requested_litres"], "12000")
        self.assertEqual(q["proposed_interval_start_raw"],
                         "2026-10-07T00:00:00+05:30")

    def test_rate_basis_gate_and_negative_rate_over_http(self):
        token = self.dev_token(ASHA, EPC_ORG)
        rev = self._revision(token)
        window = {"proposed_interval_start": "2026-10-07T00:00:00+05:30",
                  "proposed_interval_end": "2026-10-08T00:00:00+05:30"}
        # Interval alone no longer suffices: the instrument rate basis is
        # part of the capture contract (PRD: confirm the definition/basis).
        status, body = self.call("POST", f"/v1/revisions/{rev}/quantity",
                                 {"raw": "120 KLD", **window}, token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, body = self.call("POST", f"/v1/revisions/{rev}/quantity", {
            "rate_unit": "KLD", "rate_value": "-120",
            "rate_basis": "meter KLD basis (fictional)", **window}, token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NEGATIVE_QUANTITY")
        status, body = self.call("POST", f"/v1/revisions/{rev}/quantity", {
            "raw": "2 MLD", "rate_basis": "portal MLD basis (fictional)",
            **window}, token=token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["quantity"]["requested_litres"], "2000000")
        self.assertEqual(body["quantity"]["rate_value"], "2")
