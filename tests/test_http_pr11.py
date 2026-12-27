"""PR-11 HTTP contract: policy versioning fields, shape validation,
independent + MFA approval over /v1."""
from app.seed import ASHA, EPC_ORG, MEERA, ROHAN, UTIL_ORG
from tests.test_http_api import HttpFixture


def _rule(code="QTY", kind="QUANTITY_PRESENT"):
    return {"rule_code": code, "evaluator_kind": kind, "stage": "SUBMISSION",
            "checklist": "shared", "severity": "mandatory",
            "clause_ref": f"Test clause {code} (fictional)",
            "required_evidence": "batch_quantities row (fictional)",
            "reason_text": f"{code} is required.", "resolver": "Preparer",
            "params": {},
            "test_cases": [{"name": "boundary", "expected_outcome": "satisfied"},
                           {"name": "unknown input", "expected_outcome": "unknown"}]}


class TestPr11Http(HttpFixture):
    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-30")

    def test_missing_jurisdiction_refused_over_http(self):
        officer = self.dev_token(MEERA, UTIL_ORG)
        status, body = self.call("POST", "/v1/policies", {
            "policy_key": "TEST-HTTP11-NOJUR", "rules": [_rule()]},
            token=officer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")

    def test_malformed_rules_refused_not_500(self):
        officer = self.dev_token(MEERA, UTIL_ORG)
        status, body = self.call("POST", "/v1/policies", {
            "policy_key": "TEST-HTTP11-SHAPE", "jurisdiction": "IN-MH (fictional)",
            "instrument_ref": "Test (fictional)", "rules": ["nope"]},
            token=officer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "POLICY_RULE_INVALID")

    def test_independent_approval_flow_over_http(self):
        officer = self.dev_token(MEERA, UTIL_ORG)
        reviewer = self.dev_token(ROHAN, UTIL_ORG)
        status, pol = self.call("POST", "/v1/policies", {
            "policy_key": "TEST-HTTP11-FLOW", "jurisdiction": "IN-MH (fictional)",
            "instrument_ref": "Test (fictional)", "rules": [_rule()]},
            token=officer)
        self.assertEqual(status, 201, pol)
        status, submitted = self.call(
            "POST", f"/v1/policies/{pol['id']}/submit-approval", {}, token=officer)
        self.assertEqual(status, 200, submitted)
        status, body = self.call(
            "POST", f"/v1/policies/{pol['id']}/approve", {}, token=officer)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "INDEPENDENT_APPROVAL_REQUIRED")
        status, approved = self.call(
            "POST", f"/v1/policies/{pol['id']}/approve", {}, token=reviewer)
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["status"], "active")
