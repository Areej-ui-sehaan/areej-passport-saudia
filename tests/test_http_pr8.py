"""PR-8 HTTP contract: PR-08 lineage split coherence and merge over /v1."""
from app.seed import ASHA, EPC_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture


class TestPr8Http(HttpFixture):
    def _batch(self, token, opening="12 kL"):
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": project_id(self.store),
            "opening_litres_raw": opening, "opening_state": "measured"},
            token=token)
        self.assertEqual(status, 201, batch)
        return batch

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-65")

    def test_split_mismatch_and_self_split_refused_over_http(self):
        token = self.dev_token(ASHA, EPC_ORG)
        parent = self._batch(token, "12 kL")
        child = self._batch(token, "50 kL")
        status, body = self.call("POST", f"/v1/batches/{parent['id']}/splits", {
            "child_batch_id": child["id"], "allocated_litres_raw": "1 kL"},
            token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "SPLIT_ALLOCATION_MISMATCH")
        status, body = self.call("POST", f"/v1/batches/{parent['id']}/splits", {
            "child_batch_id": parent["id"], "allocated_litres_raw": "1 kL"},
            token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "SPLIT_SELF")

    def test_merge_and_lineage_over_http(self):
        token = self.dev_token(ASHA, EPC_ORG)
        survivor = self._batch(token, "8 kL")
        merged = self._batch(token, "4 kL")
        status, body = self.call("POST", f"/v1/batches/{survivor['id']}/merge", {
            "merged_batch_id": merged["id"], "reason": ""}, token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, out = self.call("POST", f"/v1/batches/{survivor['id']}/merge", {
            "merged_batch_id": merged["id"],
            "reason": "tanks combined (fictional)"}, token=token)
        self.assertEqual(status, 201, out)
        status, lineage = self.call("GET", f"/v1/batches/{merged['id']}/lineage",
                                    token=token)
        self.assertEqual(status, 200, lineage)
        self.assertEqual(lineage["child_batches"][0]["relation"], "merge")
        self.assertEqual(lineage["child_batches"][0]["child_batch_id"],
                         survivor["id"])
        status, got = self.call("GET", f"/v1/batches/{merged['id']}", token=token)
        self.assertEqual(got["status"], "closed")
