"""PR-13 HTTP contract: seal coherence, dispatch/receipt integrity."""
from app.seed import ASHA, EPC_ORG, FARAH, MEERA, ROHAN, UTIL_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture

DEST = "Utility review desk (fictional)"


class TestPr13Http(HttpFixture):
    def _rev(self, token):
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": project_id(self.store),
            "opening_litres_raw": "12 kL", "opening_state": "measured"},
            token=token)
        self.assertEqual(status, 201, batch)
        return batch["revisions"][0]["id"]

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-44")

    def test_seal_without_destination_refused(self):
        token = self.dev_token(ASHA, EPC_ORG)
        rev = self._rev(token)
        status, body = self.call("POST", f"/v1/revisions/{rev}/seal", {},
                                 token=token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")

    def _sealed(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        pid = project_id(self.store)
        for role, spec in (
                ("ehs_lead", {"organisation_id": EPC_ORG,
                              "delegation_ref": "Delegation roster DEMO (fictional)"}),
                ("consent_holder", {"organisation_id": "ORG-DEV-DEMO",
                                    "legal_name_snapshot": "Konkan (fictional)",
                                    "delegation_ref": "Delegation roster DEMO (fictional)"})):
            status, body = self.call("PUT", f"/v1/projects/{pid}/parties/{role}",
                                     spec, token=admin)
            self.assertEqual(status, 200, body)
        rev = self._rev(preparer)
        status, _ = self.call("POST", f"/v1/revisions/{rev}/quantity", {
            "raw": "12 kL", "state": "measured",
            "measurement_source": "Tank gauge (fictional)"}, token=preparer)
        self.assertEqual(status, 200, _)
        status, _ = self.call(
            "POST", f"/v1/revisions/{rev}/declaration-assertion",
            {"assertion": "none"}, token=preparer)
        self.assertEqual(status, 200, _)
        status, sub = self.call("POST", f"/v1/revisions/{rev}/seal",
                                {"destination": DEST}, token=preparer)
        self.assertEqual(status, 201, sub)
        return preparer, sub

    def test_receipt_before_dispatch_and_overwrite_refused(self):
        officer = self.dev_token(MEERA, UTIL_ORG)
        reviewer = self.dev_token(ROHAN, UTIL_ORG)
        preparer, sub = self._sealed()
        status, body = self.call(
            "POST", f"/v1/submissions/{sub['id']}/official-receipt",
            {"official_ref": "OFF-EARLY"}, token=officer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NOT_DISPATCHED")
        status, _ = self.call(
            "POST", f"/v1/submissions/{sub['id']}/dispatch",
            {"dispatch_ref": "DSP-HTTP13"}, token=preparer)
        self.assertEqual(status, 201, _)
        status, first = self.call(
            "POST", f"/v1/submissions/{sub['id']}/reviewer-receipt",
            {"receipt_ref": "RVW-HTTP13-1"}, token=reviewer)
        self.assertEqual(status, 200, first)
        status, body = self.call(
            "POST", f"/v1/submissions/{sub['id']}/reviewer-receipt",
            {"receipt_ref": "RVW-HTTP13-2"}, token=reviewer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "RECEIPT_ALREADY_RECORDED")
