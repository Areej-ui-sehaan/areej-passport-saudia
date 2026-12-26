"""HTTP contract tests: error shape, concealed 404, A01 search/export
denials, idempotency, dev-mode gate, and the seeded A15 assessment."""
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from app.http_api import Router, make_handler
from app.seed import FARAH, MEERA, ROHAN
from tests.support import current_version_id, grant_id_for, seeded_store


class HttpFixture(unittest.TestCase):
    dev_mode = True

    def setUp(self):
        self.store = seeded_store()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.store, self.dev_mode))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, token=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def dev_token(self, person_id, org_id, mfa=True):
        status, body = self.call("POST", "/v1/dev/sessions", {
            "person_id": person_id, "acting_org_id": org_id, "mfa_verified": mfa})
        self.assertEqual(status, 201, body)
        return body["token"]


class TestContract(HttpFixture):
    def test_health_and_error_shape(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["status"]), (200, "ok"))
        status, body = self.call("GET", "/v1/me")
        self.assertEqual(status, 401)
        self.assertEqual(body["code"], "SESSION_EXPIRED")
        for key in ("code", "message", "correlation_id", "retryable", "next_actions"):
            self.assertIn(key, body)

    def test_me_shows_explicit_acting_organisation(self):
        token = self.dev_token(FARAH, "ORG-EPC-DEMO")
        status, me = self.call("GET", "/v1/me", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(me["acting_organisation"]["id"], "ORG-EPC-DEMO")
        self.assertIn("org_admin", me["roles"])
        self.assertTrue(me["mfa_verified"])

    def test_forwarded_invite_over_http(self):
        admin = self.dev_token(FARAH, "ORG-EPC-DEMO")
        status, inv = self.call("POST", "/v1/invitations", {
            "email": "intended@epc.example", "role": "contractor_preparer"}, token=admin)
        self.assertEqual(status, 201, inv)
        # Forwarded holder with a different email: refused, no session.
        status, body = self.call("POST", "/v1/invitations/accept", {
            "token": inv["token"], "email": "forwarder@example.com",
            "display_name": "Forwarder"})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "INVITE_RECIPIENT_MISMATCH")
        # Intended recipient activates and sees only their own organisation.
        status, body = self.call("POST", "/v1/invitations/accept", {
            "token": inv["token"], "email": "intended@epc.example",
            "display_name": "Intended Preparer", "mfa_verified": True})
        self.assertEqual(status, 201, body)
        status, me = self.call("GET", "/v1/me", token=body["session_token"])
        self.assertEqual(status, 200)
        self.assertEqual(me["acting_organisation"]["id"], "ORG-EPC-DEMO")

    def test_concealed_404_identical_for_missing_and_foreign(self):
        # Bootstrap an unrelated organisation + admin.
        status, org_body = self.call("POST", "/v1/organisations", {
            "legal_name": "UnrelatedCo (fictional)", "display_name": "UnrelatedCo",
            "org_type": "other", "admin_email": "boss@unrelated.example"})
        self.assertEqual(status, 201, org_body)
        outsider = self.dev_token(org_body["bootstrap_admin"]["person_id"],
                                  org_body["organisation"]["id"])
        demo_project = self.store.q1(
            "SELECT id FROM projects WHERE programme='IN-MH-TTC-DEMO'")["id"]
        s1, b1 = self.call("GET", f"/v1/projects/{demo_project}", token=outsider)
        s2, b2 = self.call("GET", "/v1/projects/PRJ-DOESNOTEXIST", token=outsider)
        self.assertEqual((s1, s2), (404, 404))
        for key in ("code", "message", "retryable", "next_actions"):
            self.assertEqual(b1[key], b2[key], key)
        # Search/export leak neither rows nor counts of invisible records.
        status, found = self.call("GET", "/v1/search?q=TTC", token=outsider)
        self.assertEqual((status, found["visible_count"], found["items"]), (200, 0, []))
        status, body = self.call("GET", f"/v1/projects/{demo_project}/export-metadata",
                                 token=outsider)
        self.assertEqual(status, 404)

    def test_cross_org_search_and_assessment_for_participant(self):
        reviewer = self.dev_token(ROHAN, "ORG-UTIL-DEMO")
        status, found = self.call("GET", "/v1/search?q=TTC", token=reviewer)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(found["visible_count"], 1)
        status, result = self.call("POST", "/v1/assessments", {
            "profile_version_id": current_version_id(self.store),
            "stream_category": "INDUSTRIAL_COMMISSIONING"}, token=reviewer)
        self.assertEqual(status, 201, result)
        self.assertEqual(result["status"], "REVIEW_REQUIRED")  # A15 baseline

    def test_revoked_grant_over_http_removes_visibility(self):
        officer = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        reviewer = self.dev_token(ROHAN, "ORG-UTIL-DEMO")
        status, _ = self.call("GET", "/v1/search?q=TTC", token=reviewer)
        self.assertEqual(status, 200)
        status, body = self.call("POST", f"/v1/grants/{grant_id_for(self.store, ROHAN)}/revoke",
                                 {}, token=officer)
        self.assertEqual(status, 200, body)
        status, found = self.call("GET", "/v1/search?q=TTC", token=reviewer)
        self.assertEqual(found["visible_count"], 0)

    def test_idempotency_replay_and_conflict(self):
        admin = self.dev_token(FARAH, "ORG-EPC-DEMO")
        headers = {"Idempotency-Key": "TEST-KEY-1"}
        payload = {"name": "Idempotent fictional project"}
        s1, b1 = self.call("POST", "/v1/projects", payload, token=admin, headers=headers)
        s2, b2 = self.call("POST", "/v1/projects", payload, token=admin, headers=headers)
        self.assertEqual((s1, s2), (201, 201))
        self.assertEqual(b1["id"], b2["id"])  # one submission, replayed response
        s3, b3 = self.call("POST", "/v1/projects", {"name": "Different project"},
                           token=admin, headers=headers)
        self.assertEqual(s3, 409)
        self.assertEqual(b3["code"], "IDEMPOTENCY_CONFLICT")

    def test_ui_served_without_data(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=10) as resp:
            html = resp.read().decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("never grants permission to discharge", html)
        self.assertNotIn("session_token", html)


class TestDevModeDisabled(unittest.TestCase):
    def test_dev_session_mint_refused_when_dev_mode_off(self):
        router = Router(seeded_store(), dev_mode=False)
        with self.assertRaises(Exception) as ctx:
            router.dispatch("POST", "/v1/dev/sessions", {}, json.dumps({
                "person_id": FARAH, "acting_org_id": "ORG-EPC-DEMO",
                "mfa_verified": True}).encode())
        self.assertEqual(getattr(ctx.exception, "code", None), "DEV_MODE_DISABLED")


if __name__ == "__main__":
    unittest.main()
