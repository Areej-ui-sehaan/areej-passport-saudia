"""PR-5 HTTP contract: PR-05 case identity over /v1 - verified-context
asset resolution, related batches, lineage, duplicate distinctness."""
from app.seed import ASHA, EPC_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture


class TestPr5Http(HttpFixture):
    def _batch(self, token, **extra):
        body = {"project_id": project_id(self.store),
                "opening_litres_raw": "12 kL", "opening_state": "measured",
                "event_purpose": "Commissioning water disposition (fictional)",
                "responsible_person_id": ASHA,
                "source": "Tank T-9 gauge (fictional)",
                "physical_boundary": "TTC-DC1 commissioning loop (fictional)"}
        body.update(extra)
        status, batch = self.call("POST", "/v1/batches", body, token=token)
        self.assertEqual(status, 201, batch)
        return batch

    def _bind_tank(self, token, batch, facility_id):
        rev = batch["revisions"][0]["id"]
        status, out = self.call("POST", f"/v1/revisions/{rev}/assets", {
            "facility_id": facility_id,
            "assets": [{"asset_type": "TANK", "external_id": "T-77"}]}, token=token)
        self.assertEqual(status, 200, out)
        return out

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-31")

    def test_verified_context_resolution_and_ambiguity_over_http(self):
        token = self.dev_token(ASHA, EPC_ORG)
        pid = project_id(self.store)
        b1, b2 = self._batch(token), self._batch(token)
        self._bind_tank(token, b1, "FAC-A")
        # Reuse on another site binds inside its verified context.
        self._bind_tank(token, b2, "FAC-B")
        # A scan without the facility pinned is ambiguous and blocks (422).
        status, body = self.call(
            "POST", f"/v1/projects/{pid}/asset-resolution",
            {"asset_type": "TANK", "external_id": "T-77"}, token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "AMBIGUOUS_ASSET_BINDING")
        self.assertEqual(sorted(body["candidate_facilities"]), ["FAC-A", "FAC-B"])
        # Pinned to FAC-B it resolves only there.
        status, body = self.call(
            "POST", f"/v1/projects/{pid}/asset-resolution",
            {"facility_id": "FAC-B", "asset_type": "TANK", "external_id": "t-77"},
            token=token)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["resolved"])
        self.assertEqual({c["facility_id"] for c in body["candidates"]}, {"FAC-B"})
        # Binding without a facility context is refused, never dropped.
        rev = b1["revisions"][0]["id"]
        status, body = self.call("POST", f"/v1/revisions/{rev}/assets", {
            "assets": [{"asset_type": "TANK", "external_id": "T-1"}]}, token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")

    def test_related_batch_lineage_and_distinctness_over_http(self):
        token = self.dev_token(ASHA, EPC_ORG)
        prior = self._batch(token)
        self._bind_tank(token, prior, "FAC-A")
        # Physical change -> new related batch linked to its predecessor.
        status, related = self.call("POST", f"/v1/batches/{prior['id']}/related", {
            "opening_litres_raw": "11 kL", "opening_state": "measured",
            "reason": "different tank after maintenance (fictional)"}, token=token)
        self.assertEqual(status, 201, related)
        status, lineage = self.call("GET", f"/v1/batches/{related['id']}/lineage",
                                    token=token)
        self.assertEqual(status, 200, lineage)
        self.assertEqual(lineage["prior_batches"][0]["prior_batch_id"], prior["id"])
        # A similar second case on the same asset raises a duplicate warning;
        # recording distinctness requires and logs a basis. Nothing merges.
        other = self._batch(token)
        self._bind_tank(token, other, "FAC-A")
        status, found = self.call("GET", f"/v1/batches/{prior['id']}/duplicates",
                                  token=token)
        self.assertEqual(status, 200, found)
        self.assertFalse(found["auto_merge"])
        self.assertIn(other["id"], [w["other_batch_id"] for w in found["warnings"]])
        status, body = self.call("POST", f"/v1/batches/{prior['id']}/distinctness",
                                 {"other_batch_id": other["id"], "basis": ""},
                                 token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, row = self.call("POST", f"/v1/batches/{prior['id']}/distinctness", {
            "other_batch_id": other["id"],
            "basis": "separate tank draws GS-1/GS-2 (fictional)"}, token=token)
        self.assertEqual(status, 201, row)
        self.assertEqual(row["reviewed_by_person"], ASHA)
        status, listed = self.call(
            "GET", f"/v1/batches/{prior['id']}/distinctness", token=token)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed["items"]), 1)

    def test_unresolved_responsible_person_refused_over_http(self):
        token = self.dev_token(ASHA, EPC_ORG)
        status, body = self.call("POST", "/v1/batches", {
            "project_id": project_id(self.store),
            "opening_litres_raw": "12 kL", "opening_state": "measured",
            "responsible_person_id": "PER-NOBODY-404"}, token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "RESPONSIBLE_PERSON_UNRESOLVED")
