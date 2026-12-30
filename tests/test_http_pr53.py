"""PR-53 HTTP contract: §31's pilot register over the API.

Fixture state is built through the domain helpers the earlier PRs established;
everything asserted here is HTTP — status codes, JSON bodies and the refusal codes
the release meeting reads.  The register's own rules (the six owners, the defaults,
the re-signature state) are pinned by `tests/test_pr52_signoff.py`; this module pins
that the same refusals survive the trip over the wire.
"""
import unittest

from app import pilot_signoff
from app.seed import EPC_ORG, FARAH, KABIR, MEERA
from tests.test_http_pr24 import Pr24HttpFixture

DECISION = {
    "area": "OPERATIONS",
    "decision": ("Authorise live dependence for the 2027 window on the staffed "
                 "roster, with the direct procedure kept as the fallback."),
    "owner_person": MEERA,
    "owner_role": "utility_decision_officer",
    "evidence": ["ROSTER-2027", "A11-DRILL"],
    "effective_from": "2026-12-01T00:00:00+00:00",
    "requirement_ids": ["PR-17", "PR-31"],
    "changes_when": "A11",
}


class Pr53HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.pilot_url = f"/v1/projects/{self.pid}/pilot"

    # -- helpers ---------------------------------------------------------
    def pilot(self, token=None):
        status, body = self.call("GET", self.pilot_url,
                                 token=token or self.admin_tok)
        self.assertEqual(status, 200, body)
        return body

    def area_of(self, body, area):
        return {row["area"]: row for row in body["areas"]}[area]

    def sign(self, token=None, **overrides):
        """Sign as the named owner; the operations owner holds the officer token."""
        payload = dict(DECISION)
        payload.update(overrides)
        return self.call("POST", "/v1/pilot/decisions", payload,
                         token=token or self.officer_tok)

    def sign_operations(self):
        status, body = self.sign()
        self.assertEqual(status, 201, body)
        return body

    def approve(self, capabilities=None, token=None, **overrides):
        payload = {"release_ref": "REL-H53",
                   "approvers": [MEERA, FARAH]}
        if capabilities is not None:
            payload["capabilities"] = capabilities
        payload.update(overrides)
        return self.call("POST", f"{self.pilot_url}/approvals", payload,
                         token=token or self.admin_tok)


class TestPilotStateOverHttp(Pr53HttpFixture):
    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-55")

    def test_the_register_needs_a_session(self):
        status, body = self.call("GET", self.pilot_url)
        self.assertEqual(status, 401, body)

    def test_the_state_is_a_proposed_baseline_with_six_rows(self):
        body = self.pilot()
        self.assertEqual(body["state"], "PROPOSED_BASELINE")
        self.assertFalse(body["approved"])
        self.assertEqual([row["area"] for row in body["areas"]],
                         list(pilot_signoff.AREA_ORDER))
        self.assertEqual(len(body["adr_log"]), 6)
        self.assertIn("Do not mark the pilot approved", body["rule"])
        self.assertEqual(body["participation"]["mode"], "TWO_PARTY")
        self.assertEqual(body["baseline"]["version_no"], 0)

    def test_every_default_travels_with_the_capability_it_withholds(self):
        body = self.pilot()
        ehs = self.area_of(body, "EHS")
        self.assertEqual(ehs["state"], "UNRESOLVED_DEFAULT")
        self.assertEqual(ehs["withheld"], ["current_decision_display"])
        self.assertIn("Historical replay only", ehs["default"])
        self.assertIn("discovery_record", ehs["missing_evidence"])

    def test_one_area_reads_on_its_own(self):
        status, body = self.call("GET", f"{self.pilot_url}/areas/OPERATIONS",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["area"], "OPERATIONS")
        self.assertTrue(body["evidence_present"], body["missing_evidence"])
        self.assertEqual(body["next_action"]["action"], "RECORD_DECISION")

    def test_an_unknown_area_is_refused(self):
        status, body = self.call("GET", f"{self.pilot_url}/areas/MARKETING",
                                 token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "AREA_UNKNOWN")
        self.assertIn("RESEARCH", body["allowed"])

    def test_the_capabilities_say_whose_default_withholds_them(self):
        status, body = self.call("GET", f"{self.pilot_url}/capabilities",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        rows = {row["capability"]: row for row in body["capabilities"]}
        self.assertEqual(len(rows), 9)
        self.assertEqual(rows["current_decision_display"]["area"], "EHS")
        self.assertEqual(rows["current_decision_display"]["report_as"],
                         "HISTORICAL_REPLAY_ONLY")
        status, one = self.call(
            "GET", f"{self.pilot_url}/capabilities/research_layer_3",
            token=self.admin_tok)
        self.assertEqual(status, 200, one)
        self.assertFalse(one["authorised"])
        self.assertEqual(one["area"], "RESEARCH")

    def test_an_unknown_capability_is_refused(self):
        status, body = self.call(
            "GET", f"{self.pilot_url}/capabilities/model_training",
            token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "CAPABILITY_UNKNOWN")

    def test_an_unknown_project_is_concealed(self):
        status, body = self.call("GET", "/v1/projects/PRJ-NOPE/pilot",
                                 token=self.admin_tok)
        self.assertEqual(status, 404, body)
        self.assertEqual(body["code"], "NOT_FOUND")

    def test_the_decision_log_is_the_six_adrs_with_their_triggers(self):
        status, body = self.call("GET", "/v1/pilot/decision-log",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual([row["adr"] for row in body["decisions"]],
                         [f"ADR-0{index}" for index in range(1, 7)])
        self.assertTrue(all(row["reopen_when"] for row in body["decisions"]))
        self.assertIn("Do not mark the pilot approved", body["rule"])


class TestDecisionsOverHttp(Pr53HttpFixture):
    def test_a_decision_is_recorded_and_lifts_only_its_own_default(self):
        row = self.sign_operations()
        self.assertEqual(row["area"], "OPERATIONS")
        self.assertEqual(row["state"], "ACCEPTED")
        self.assertEqual(row["recorded_by"], MEERA)
        body = self.pilot()
        self.assertEqual(self.area_of(body, "OPERATIONS")["state"],
                         "AUTHORISED")
        self.assertEqual(self.area_of(body, "EHS")["state"],
                         "UNRESOLVED_DEFAULT")
        status, capability = self.call(
            "GET", f"{self.pilot_url}/capabilities/live_dependence",
            token=self.admin_tok)
        self.assertEqual(status, 200, capability)
        self.assertTrue(capability["authorised"])

    def test_a_decision_minuted_for_someone_else_is_refused(self):
        status, body = self.call("POST", "/v1/pilot/decisions", dict(DECISION),
                                 token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NOT_THE_OWNER")
        self.assertEqual(body["owner_person"], MEERA)
        self.assertEqual(body["actor_person"], FARAH)

    def test_a_preparer_may_not_sign(self):
        status, body = self.sign(token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")

    def test_a_records_officer_may_sign_their_own_row(self):
        payload = {"area": "RECORDS_COUNSEL",
                   "decision": "No required filing in this window.",
                   "owner_person": KABIR, "owner_role": "records_officer",
                   "evidence": ["FILING-ROUTE-2027"],
                   "effective_from": "2026-12-01T00:00:00+00:00",
                   "requirement_ids": ["PR-24"],
                   "changes_when": "A09"}
        status, body = self.call("POST", "/v1/pilot/decisions", payload,
                                 token=self.records_tok)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["owner_person"], KABIR)
        self.assertEqual(body["recorded_by"], KABIR)

    def test_a_signature_without_mfa_is_refused(self):
        token = self.dev_token(FARAH, EPC_ORG, mfa=False)
        status, body = self.sign(token=token)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "MFA_REQUIRED")

    def test_each_of_the_six_fields_is_required_over_the_wire(self):
        for field in ("decision", "evidence", "effective_from",
                      "requirement_ids", "changes_when"):
            with self.subTest(field=field):
                payload = dict(DECISION)
                payload[field] = [] if field in ("evidence",
                                                 "requirement_ids") else ""
                status, body = self.call("POST", "/v1/pilot/decisions",
                                         payload, token=self.officer_tok)
                self.assertEqual(status, 422, body)
                self.assertEqual(body["code"], "MISSING_BASIS")

    def test_a_requirement_outside_the_matrix_is_refused(self):
        status, body = self.sign(requirement_ids=["PR-99"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "REQUIREMENT_UNKNOWN")
        self.assertEqual(body["unknown"], ["PR-99"])

    def test_the_history_can_be_filtered_and_a_bad_filter_is_refused(self):
        self.sign_operations()
        status, body = self.call("GET", "/v1/pilot/decisions?state=ACCEPTED",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["decisions"][0]["area"], "OPERATIONS")
        self.assertIn("EHS", body["defaults"])
        status, body = self.call("GET", "/v1/pilot/decisions?state=LOST",
                                 token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DECISION_STATE_UNKNOWN")
        status, body = self.call("GET", "/v1/pilot/decisions?limit=lots",
                                 token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "LIMIT_NOT_A_NUMBER")

    def test_a_withdrawal_returns_the_area_to_its_default(self):
        row = self.sign_operations()
        status, body = self.call(
            "POST", f"/v1/pilot/decisions/{row['decision_id']}/withdrawal",
            {"reason": "The roster was withdrawn."}, token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "WITHDRAWN")
        status, capability = self.call(
            "GET", f"{self.pilot_url}/capabilities/live_dependence",
            token=self.admin_tok)
        self.assertEqual(status, 200, capability)
        self.assertFalse(capability["authorised"])

    def test_a_withdrawal_without_a_reason_is_refused(self):
        row = self.sign_operations()
        status, body = self.call(
            "POST", f"/v1/pilot/decisions/{row['decision_id']}/withdrawal",
            {}, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")


class TestBaselinesOverHttp(Pr53HttpFixture):
    def test_an_update_names_its_triggers_areas_and_tests(self):
        status, body = self.call(
            "POST", "/v1/pilot/baselines",
            {"reason": "The utility's duty roster changes in March.",
             "triggers": ["role"], "affected_requirements": ["PR-17"]},
            token=self.admin_tok)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["version_no"], 1)
        self.assertEqual(body["triggers"], ["ROLE"])
        self.assertEqual(body["affected_areas"], ["EHS", "OPERATIONS"])
        self.assertIn("A06", [row["test"] for row in body["tests_to_rerun"]])
        status, listing = self.call("GET", "/v1/pilot/baselines",
                                    token=self.admin_tok)
        self.assertEqual(status, 200, listing)
        self.assertEqual(listing["current"]["version_no"], 1)
        self.assertEqual(len(listing["history"]), 1)
        self.assertIn("EXTERNAL_DEPENDENCY", listing["triggers"])

    def test_an_update_puts_the_signed_area_back_to_sign_off(self):
        self.sign_operations()
        self.call("POST", "/v1/pilot/baselines",
                  {"reason": "Roster change.", "triggers": ["ROLE"],
                   "affected_requirements": ["PR-17"]},
                  token=self.admin_tok)
        status, body = self.call("GET", f"{self.pilot_url}/areas/OPERATIONS",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "RE_SIGNATURE_REQUIRED")
        self.assertTrue(body["default_in_force"])
        self.assertEqual(body["next_action"]["action"], "SIGN_AGAIN")

    def test_an_unknown_trigger_is_refused_with_the_permitted_set(self):
        status, body = self.call(
            "POST", "/v1/pilot/baselines",
            {"reason": "A pricing change.", "triggers": ["marketing"],
             "affected_requirements": ["PR-17"]},
            token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "TRIGGER_UNKNOWN")
        self.assertEqual(body["allowed"], list(pilot_signoff.TRIGGERS))


class TestApprovalsOverHttp(Pr53HttpFixture):
    def test_an_approval_is_refused_while_an_area_is_open(self):
        status, body = self.approve()
        self.assertEqual(status, 409, body)
        self.assertEqual(body["code"], "PILOT_NOT_APPROVED")
        self.assertIn("EHS", body["blocked_areas"])
        self.assertIn("Historical replay only", body["defaults"]["EHS"])
        self.assertIn("Do not mark the pilot approved", body["rule"])

    def test_an_approval_names_only_capabilities_a_owner_has_signed(self):
        self.sign_operations()
        status, body = self.approve(capabilities=["live_dependence"])
        self.assertEqual(status, 201, body)
        self.assertEqual(body["capabilities"], ["live_dependence"])
        self.assertIn("current_decision_display", body["withheld"])
        self.assertEqual(body["participation_mode"], "TWO_PARTY")
        self.assertTrue(body["independent_adoption"])
        status, listing = self.call("GET", f"{self.pilot_url}/approvals",
                                    token=self.admin_tok)
        self.assertEqual(status, 200, listing)
        self.assertFalse(listing["approved"])
        self.assertEqual(listing["current"]["recorded"]["capabilities"],
                         ["live_dependence"])
        self.assertEqual(len(listing["approvals"]), 1)

    def test_a_capability_under_its_default_cannot_be_approved(self):
        self.sign_operations()
        status, body = self.approve(capabilities=["current_decision_display"])
        self.assertEqual(status, 409, body)
        self.assertEqual(body["blocked_areas"], ["EHS"])

    def test_a_one_sided_two_party_approval_is_refused(self):
        self.sign_operations()
        status, body = self.approve(capabilities=["live_dependence"],
                                    approvers=[FARAH])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "APPROVAL_ONE_SIDED")
        self.assertIn("ORG-UTIL-DEMO", body["required"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
