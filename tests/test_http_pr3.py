"""PR-3 HTTP contract: policy approval, seal, stale signing, decisions, PR-38."""
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, MEERA, NIKHIL, ROHAN, UTIL_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture

RULE = {"rule_code": "QTY_HTTP", "evaluator_kind": "QUANTITY_PRESENT",
        "stage": "SUBMISSION", "checklist": "contractor", "severity": "mandatory",
        "clause_ref": "Demo cl. HTTP (fictional)",
        "required_evidence": "batch_quantities row (fictional)",
        "reason_text": "qty required",
        "resolver": "Preparer",
        "test_cases": [{"name": "measured", "expected_outcome": "satisfied"}]}


class TestPr3Http(HttpFixture):
    def _policy(self):
        officer = self.dev_token(MEERA, UTIL_ORG)
        reviewer = self.dev_token(ROHAN, UTIL_ORG, mfa=True)
        status, pol = self.call("POST", "/v1/policies", {
            "policy_key": "HTTP-POL-1", "jurisdiction": "IN-MH (fictional)",
            "instrument_ref": "Demo instrument (fictional)",
            "rules": [RULE]}, token=officer)
        self.assertEqual(status, 201, pol)
        status, _ = self.call("POST", f"/v1/policies/{pol['id']}/submit-approval",
                              {}, token=officer)
        self.assertEqual(status, 200)
        status, body = self.call("POST", f"/v1/policies/{pol['id']}/approve", {},
                                 token=officer)
        self.assertEqual(status, 403, body)  # creator cannot self-approve
        self.assertEqual(body["code"], "INDEPENDENT_APPROVAL_REQUIRED")
        status, active = self.call("POST", f"/v1/policies/{pol['id']}/approve", {},
                                   token=reviewer)
        self.assertEqual((status, active["status"]), (200, "active"), active)
        return active

    def _sealed_batch(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        pid = project_id(self.store)
        for role, spec in (
                ("ehs_lead", {"organisation_id": EPC_ORG,
                              "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"}),
                ("consent_holder", {"organisation_id": "ORG-DEV-DEMO",
                                    "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
                                    "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})):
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
        self.assertEqual(status, 200)
        # PR-07 (ADR 12): explicit declaration of none before sealing.
        status, _ = self.call(
            "POST", f"/v1/revisions/{rev}/declaration-assertion",
            {"assertion": "none"}, token=preparer)
        self.assertEqual(status, 200)
        status, sub = self.call("POST", f"/v1/revisions/{rev}/seal", {
            "destination": "Utility review desk (fictional)"}, token=preparer)
        self.assertEqual(status, 201, sub)
        return preparer, batch, rev, sub

    def test_policy_checks_seal_sign_and_stale_over_http(self):
        self._policy()
        preparer, batch, rev, sub = self._sealed_batch()
        # Lost-response retry: same sealed submission, duplicate flagged.
        status, again = self.call("POST", f"/v1/revisions/{rev}/seal", {
            "destination": "Utility review desk (fictional)"}, token=preparer)
        self.assertEqual((status, again["id"], again["duplicate"]), (200, sub["id"], True))
        signatory = self.dev_token(NIKHIL, EPC_ORG, mfa=True)
        status, chal = self.call("POST", "/v1/signing/challenges", {
            "revision_id": rev, "intent": "SUBMITTER_ATTESTATION"}, token=signatory)
        self.assertEqual(status, 201, chal)
        # Second tab creates a successor revision...
        status, rev2 = self.call("POST", f"/v1/batches/{batch['id']}/revisions", {
            "kind": "material", "change_reason": "second tab edit (fictional)"},
            token=preparer)
        self.assertEqual(status, 201, rev2)
        # ...old challenge now fails stale (412), signer must review current.
        status, body = self.call("POST", "/v1/signing/complete", {
            "challenge_id": chal["challenge_id"],
            "challenge_token": chal["challenge_token"]}, token=signatory)
        self.assertEqual((status, body["code"]), (412, "REVISION_SUPERSEDED"), body)
        self.assertEqual(body["current_revision"], 2)

    def test_decision_and_native_evidence_over_http(self):
        preparer, batch, rev, sub = self._sealed_batch()
        status, body = self.call("POST", "/v1/decisions", {
            "revision_id": rev, "submission_id": sub["id"], "intent": "RECEIPT",
            "issuer_org_id": UTIL_ORG}, token=self.dev_token(ROHAN, UTIL_ORG))
        self.assertEqual(status, 201, body)
        self.assertFalse(body["is_authorisation"])
        status, body = self.call("POST", "/v1/decisions", {
            "revision_id": rev, "intent": "EXTERNAL_AUTHORISATION",
            "issuer_org_id": EPC_ORG, "external_ref": "EXT-SELF (fictional)"},
            token=preparer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "RECORDER_CANNOT_BE_ISSUER")
        status, art = self.call("POST", "/v1/signed-artefacts", {
            "artefact_kind": "REGULATOR_ISSUED_DOCUMENT",
            "issuer_org_id": ISSUER_ORG, "raw_content": "order bytes (fictional)",
            "batch_revision_id": rev}, token=preparer)
        self.assertEqual(status, 201, art)
        self.assertEqual(art["recorder_person_id"], ASHA)
        self.assertEqual(art["device_facts"], "unknown")
        status, inv = self.call(
            "GET", f"/v1/section63-inventory?batch_revision_id={rev}", token=preparer)
        self.assertEqual(status, 200, inv)
        self.assertGreaterEqual(len(inv["regulator_issued_documents"]), 1)
        self.assertIn("does not certify", inv["disclaimer"])
