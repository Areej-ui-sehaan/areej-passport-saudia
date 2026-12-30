"""PR-16 HTTP contract: issuer resolution, expired-window reliance,
health marker."""
from app.seed import ASHA, EPC_ORG, FARAH, MEERA, UTIL_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture

DEST = "Utility review desk (fictional)"


class TestPr16Http(HttpFixture):
    def _rev(self, preparer, admin):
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
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": pid, "opening_litres_raw": "12 kL",
            "opening_state": "measured"}, token=preparer)
        self.assertEqual(status, 201, batch)
        rev = batch["revisions"][0]["id"]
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
        return rev

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-56")

    def test_ghost_issuer_org_refused_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        rev = self._rev(preparer, admin)
        status, body = self.call("POST", "/v1/decisions", {
            "revision_id": rev, "intent": "RECEIPT",
            "issuer_org_id": "ORG-GHOST"}, token=preparer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ISSUER_ORG_UNKNOWN")

    def test_expired_authorisation_never_relies_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        officer = self.dev_token(MEERA, UTIL_ORG)
        rev = self._rev(preparer, admin)
        status, dec = self.call("POST", "/v1/decisions", {
            "revision_id": rev, "intent": "EXTERNAL_AUTHORISATION",
            "issuer_org_id": UTIL_ORG, "external_ref": "EXT-OLD-HTTP (fictional)",
            "effective_to": "2020-01-01", "conditions": []}, token=preparer)
        self.assertEqual(status, 201, dec)
        self.assertEqual(dec["reliance_status"], "blocked_expired")
        status, verified = self.call(
            "POST", f"/v1/decisions/{dec['id']}/verify", {}, token=officer)
        self.assertEqual(status, 200, verified)
        self.assertEqual(verified["verification_status"], "verified")
        self.assertEqual(verified["reliance_status"], "blocked_expired")
