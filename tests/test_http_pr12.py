"""PR-12 HTTP contract: precedence ordering and exception hygiene."""
from app.seed import ASHA, EPC_ORG, MEERA, UTIL_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture


class TestPr12Http(HttpFixture):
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
        self.assertEqual(body["release"], "pr-49")

    def test_exception_without_basis_refused_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        officer = self.dev_token(MEERA, UTIL_ORG)
        rev = self._batch_rev(preparer)
        status, body = self.call(
            "POST", f"/v1/revisions/{rev}/check-exceptions",
            {"rule_code": "QTY_PRESENT", "reason": "gauge outage (fictional)"},
            token=officer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")

    def test_seeded_run_orders_advisory_last(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        rev = self._batch_rev(preparer)
        status, run = self.call("POST", f"/v1/revisions/{rev}/checks", {},
                                token=preparer)
        self.assertEqual(status, 201, run)
        codes = [r["rule_code"] for r in run["results"]]
        self.assertIn("QTY_SOURCE_ADVISORY", codes)
        self.assertEqual(codes[-1], "QTY_SOURCE_ADVISORY")
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["evaluator_version"], "checks-v2")
