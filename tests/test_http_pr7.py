"""PR-7 HTTP contract: PR-07 declaration assertion and server-derived
restricted access over /v1 (client flags are never honoured)."""
from app import cases, policies
from app.seed import ASHA, EPC_ORG, FARAH, MEERA, ROHAN, UTIL_ORG
from tests.support import actor as svc_actor, project_id
from tests.test_http_api import HttpFixture
from tests.test_pr07_declaration import _rule


class TestPr7Http(HttpFixture):
    def _restricted_revision(self):
        svc = svc_actor(self.store, ASHA)
        batch = cases.create_batch(self.store, svc,
                                   project_id=project_id(self.store),
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        rev = batch["revisions"][0]["id"]
        cases.add_declaration(self.store, svc, revision_id=rev,
                              additive_name="Proprietary inhibitor (fictional)",
                              restricted_ref="RESTRICTED-DISCLOSURE-9")
        return rev

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-12")

    def test_client_access_flag_is_ignored_derived_from_actor(self):
        rev = self._restricted_revision()
        preparer = self.dev_token(ASHA, EPC_ORG)
        # Even with the legacy query flag, the preparer has no derived
        # restricted access server-side.
        status, body = self.call(
            "GET",
            f"/v1/revisions/{rev}/declaration-completeness"
            "?reviewer_can_access_restricted=true",
            token=preparer)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["complete"])
        self.assertEqual(body["blockers"][0]["code"],
                         "RESTRICTED_DISCLOSURE_INACCESSIBLE")
        # The authorised reviewer derives access from their grant.
        reviewer = self.dev_token(ROHAN, UTIL_ORG)
        status, body = self.call(
            "GET", f"/v1/revisions/{rev}/declaration-completeness",
            token=reviewer)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["complete"])

    def test_checks_endpoint_ignores_body_access_flag(self):
        officer = svc_actor(self.store, MEERA)
        reviewer_svc = svc_actor(self.store, ROHAN)
        pol = policies.create_policy_version(
            self.store, officer, policy_key="TEST-PR07-HTTP:DECL",
            jurisdiction="IN-MH (fictional)", instrument_ref="Test (fictional)",
            event_class="COMMISSIONING_DISCHARGE",
            rules=[_rule("DECLARATIONS_COMPLETE", "DECLARATIONS_COMPLETE")])
        policies.submit_for_approval(self.store, officer, pol["id"])
        policies.approve_policy(self.store, reviewer_svc, pol["id"])
        rev = self._restricted_revision()
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        status, run = self.call("POST", f"/v1/revisions/{rev}/checks", {
            "stage": "SUBMISSION", "checklist": "utility",
            "event_class": "COMMISSIONING_DISCHARGE",
            "reviewer_can_access_restricted": True}, token=admin)
        self.assertEqual(status, 201, run)
        outcome = {r["rule_code"]: r["outcome"] for r in run["results"]}
        self.assertEqual(outcome["DECLARATIONS_COMPLETE"], "unknown")
        reviewer = self.dev_token(ROHAN, UTIL_ORG)
        status, run = self.call("POST", f"/v1/revisions/{rev}/checks", {
            "stage": "SUBMISSION", "checklist": "utility",
            "event_class": "COMMISSIONING_DISCHARGE"}, token=reviewer)
        self.assertEqual(status, 201, run)
        outcome = {r["rule_code"]: r["outcome"] for r in run["results"]}
        self.assertEqual(outcome["DECLARATIONS_COMPLETE"], "satisfied")

    def test_none_assertion_over_http(self):
        svc = svc_actor(self.store, ASHA)
        batch = cases.create_batch(self.store, svc,
                                   project_id=project_id(self.store),
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        rev = batch["revisions"][0]["id"]
        preparer = self.dev_token(ASHA, EPC_ORG)
        status, body = self.call(
            "GET", f"/v1/revisions/{rev}/declaration-completeness",
            token=preparer)
        self.assertFalse(body["complete"])
        status, row = self.call(
            "POST", f"/v1/revisions/{rev}/declaration-assertion",
            {"assertion": "none",
             "basis": "no additives in loop (fictional)"}, token=preparer)
        self.assertEqual(status, 200, row)
        self.assertEqual(row["assertion"], "none")
        status, body = self.call(
            "GET", f"/v1/revisions/{rev}/declaration-completeness",
            token=preparer)
        self.assertTrue(body["complete"])
        status, body = self.call(
            "POST", f"/v1/revisions/{rev}/declaration-assertion",
            {"assertion": "maybe"}, token=preparer)
        self.assertEqual(status, 422, body)
