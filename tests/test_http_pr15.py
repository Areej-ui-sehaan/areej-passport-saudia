"""PR-15 HTTP contract: sealed-only challenges, TTL validation, second-tab
stale completion (PRD acceptance scenario), health marker."""
from app.seed import ASHA, EPC_ORG, FARAH, NIKHIL
from tests.support import project_id
from tests.test_http_api import HttpFixture

DEST = "Utility review desk (fictional)"


class TestPr15Http(HttpFixture):
    def _setup(self, preparer, admin, seal=True):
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
        if seal:
            status, sub = self.call("POST", f"/v1/revisions/{rev}/seal",
                                    {"destination": DEST}, token=preparer)
            self.assertEqual(status, 201, sub)
        return batch, rev

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-22")

    def test_unsealed_challenge_refused_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        signatory = self.dev_token(NIKHIL, EPC_ORG, mfa=True)
        _, rev = self._setup(preparer, admin, seal=False)
        status, body = self.call("POST", "/v1/signing/challenges", {
            "revision_id": rev, "intent": "SUBMITTER_ATTESTATION"},
            token=signatory)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "REVISION_NOT_SEALED")

    def test_garbage_ttl_refused_not_500_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        signatory = self.dev_token(NIKHIL, EPC_ORG, mfa=True)
        _, rev = self._setup(preparer, admin, seal=True)
        status, body = self.call("POST", "/v1/signing/challenges", {
            "revision_id": rev, "intent": "SUBMITTER_ATTESTATION",
            "ttl_minutes": "abc"}, token=signatory)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "VALIDATION_FAILED")

    def test_second_tab_edit_makes_completion_stale_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        signatory = self.dev_token(NIKHIL, EPC_ORG, mfa=True)
        batch, rev = self._setup(preparer, admin, seal=True)
        status, chal = self.call("POST", "/v1/signing/challenges", {
            "revision_id": rev, "intent": "SUBMITTER_ATTESTATION"},
            token=signatory)
        self.assertEqual(status, 201, chal)
        # Second tab: successor revision after the preview.
        status, rev2 = self.call(
            "POST", f"/v1/batches/{batch['id']}/revisions",
            {"kind": "material", "change_reason": "second tab (fictional)"},
            token=preparer)
        self.assertEqual(status, 201, rev2)
        status, body = self.call("POST", "/v1/signing/complete", {
            "challenge_id": chal["challenge_id"],
            "challenge_token": chal["challenge_token"]}, token=signatory)
        self.assertEqual(status, 412, body)
        self.assertEqual(body["code"], "REVISION_SUPERSEDED")
        self.assertEqual(body["current_revision"], 2)
