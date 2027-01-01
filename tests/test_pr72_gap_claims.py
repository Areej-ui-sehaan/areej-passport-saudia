"""PR-72: the gap claim, as a record that points at a replay (Delivery Plan §04).

§04 asks for the replay *before* the claim, so the tests here are mostly about what a claim is not
allowed to say. It cannot be recorded with nothing replayed, or against a replay that found nothing;
it cannot supply the finding itself; it cannot assert category uniqueness, exclusive datasets or
willingness to pay, and it must acknowledge all three as unresolved before it can be written. What
is left is one honest sentence — *on this case, these demonstrations did not reproduce* — and even
that is taken back by a withdrawal rather than edited.

Fictional data only: the alternatives, vendors and cases named here do not exist.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest

from app import RELEASE, alternatives, gap_claims, replays
from app.errors import ApiError
from app.seed import FARAH, MEERA, NIKHIL
from tests.support import actor, seeded_store
from tests.test_http_api import HttpFixture

CASE = dict(case_ref="RB-CASE-1 (fictional)",
            case_basis="Site names, quantities and contract terms redacted (fictional)",
            replayed_on="2026-12-20")
TASKS = ("INDEPENDENT_EXPORT", "SIGNATORY_HISTORY")
ACK = ["category_uniqueness", "exclusive_dataset", "willingness_to_pay"]


class ClaimFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)      # alternative_register, gap_replay, gap_claim
        self.outsider = actor(self.store, MEERA)   # another organisation
        self.signatory = actor(self.store, NIKHIL)  # same org, none of the three actions
        self.refs = 0

    # ---------------------------------------------------------------- the study --
    def alternative(self, tasks=TASKS, ref=None):
        self.refs += 1
        ref = ref or f"ALT-{self.refs}"
        out = alternatives.record_alternative(
            self.store, self.admin, alternative_ref=ref,
            label=f"{ref} (fictional)", kind="STATUTORY_PORTAL",
            publisher="Board (fictional)", title="Workflow page (fictional)",
            retrieved_at="2026-12-20",
            establishes="An application can be filed and returned.",
            does_not_establish="That the returned copy is the operative revision.",
            demonstration="Play the same redacted case.")
        for task in tasks:
            asked = alternatives.ask_for_demonstration(
                self.store, self.admin, out["id"], task=task,
                asked_of="Portal vendor (fictional)")
            alternatives.record_response(self.store, self.admin, out["id"],
                                         asked["demonstrations"][-1]["id"], response="OFFERED")
        return alternatives.get_alternative(self.store, self.admin, out["id"])

    def replayed(self, alternative=None, results=None, setup=600):
        """A closed replay.  `results` maps task -> (result, observer); default one observed fail."""
        alternative = alternative or self.alternative()
        replay = replays.open_replay(self.store, self.admin, alternative["id"], **CASE)
        plan = results or {"INDEPENDENT_EXPORT": ("NOT_REPRODUCED", "OBSERVED"),
                           "SIGNATORY_HISTORY": ("REPRODUCED", "OBSERVED")}
        for task, (result, observed) in plan.items():
            replay = replays.record_task_result(
                self.store, self.admin, replay["id"], task=task, result=result,
                observed=observed, basis_ref=f"{task} shown on the call (fictional)")
        replays.record_effort(self.store, self.admin, replay["id"],
                              incumbent_minutes=95, our_minutes=40,
                              incumbent_setup_minutes=setup, incumbent_source="OBSERVED")
        return replays.close_replay(self.store, self.admin, replay["id"])

    def safe_replay(self, alternative=None):
        """Reproduced inside one day: §04's connector-or-verification branch, not a gap."""
        return self.replayed(alternative, setup=90,
                             results={task: ("REPRODUCED", "OBSERVED") for task in TASKS})

    # ---------------------------------------------------------------- the claim --
    def claim(self, alternative=None, replay=None, **kw):
        if replay is None:
            alternative = alternative or self.alternative()
            replay = self.replayed(alternative)
        elif alternative is None:
            row = self.store.q1("SELECT alternative_id FROM replays WHERE id=?",
                                (replay["id"],))
            alternative = {"id": row["alternative_id"]}
        body = dict(claim_ref=f"GAP-REF-{self.refs}", replay=replay["id"],
                    acknowledges=list(ACK), asserted_on="2026-12-21")
        body.update(kw)
        return gap_claims.record_claim(self.store, self.admin, alternative["id"], **body)


class TestAClaimPointsAtAReplay(ClaimFixture):
    def test_a_claim_names_the_replay_and_the_demonstrations_that_failed(self):
        replay = self.replayed()
        claim = self.claim(replay=replay)
        self.assertEqual(claim["replay_id"], replay["id"])
        self.assertEqual(claim["replay_disposition"], "GAP_SUPPORTS_THE_PLATFORM")
        self.assertEqual(claim["demonstrations"], ["INDEPENDENT_EXPORT"])
        self.assertEqual(claim["case_ref"], CASE["case_ref"])

    def test_nothing_replayed_means_nothing_to_claim(self):
        alternative = self.alternative()
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=None, acknowledges=ACK)
        self.assertEqual(caught.exception.code, "GAP_CLAIM_NEEDS_A_REPLAY")
        self.assertEqual(caught.exception.next_actions, ["RECORD_THE_REPLAY_AGAINST_THE_CASE"])

    def test_a_blank_replay_reference_is_refused_as_a_missing_basis(self):
        alternative = self.alternative()
        self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay="", acknowledges=ACK)
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("replay", caught.exception.extra["missing_field"])

    def test_a_replay_that_found_nothing_cannot_carry_a_claim(self):
        alternative = self.alternative()
        replay = self.safe_replay(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK)
        self.assertEqual(caught.exception.code, "REPLAY_DOES_NOT_SUPPORT_A_GAP")
        self.assertEqual(caught.exception.extra["disposition"], "CONNECTOR_OR_VERIFIER_FIRST")

    def test_an_open_replay_cannot_carry_a_claim(self):
        alternative = self.alternative()
        replay = replays.open_replay(self.store, self.admin, alternative["id"], **CASE)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK)
        self.assertEqual(caught.exception.code, "REPLAY_DOES_NOT_SUPPORT_A_GAP")
        self.assertEqual(caught.exception.extra["disposition"], "NOT_RUN")

    def test_a_claim_cannot_point_at_another_alternatives_replay(self):
        one = self.alternative()
        replay = self.replayed(one)
        other = self.alternative()
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, other["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK)
        self.assertEqual(caught.exception.code, "CLAIM_IS_ABOUT_ANOTHER_ALTERNATIVES_REPLAY")

    def test_the_finding_cannot_be_supplied_by_the_claimant(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK,
                                    extra={"feature_absence": "No export at all"})
        self.assertEqual(caught.exception.code, "FEATURE_ABSENCE_IS_READ_FROM_THE_REPLAY")

    def test_a_claim_cannot_name_its_own_demonstrations(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        claim = self.claim(alternative=alternative, replay=replay,
                           extra={"demonstrations": ["SIGNATORY_HISTORY"]})
        self.assertEqual(claim["demonstrations"], ["INDEPENDENT_EXPORT"])

    def test_a_claim_cannot_carry_a_verdict(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK,
                                    extra={"gap_established": True, "market_share": "40%"})
        self.assertEqual(caught.exception.code, "GAP_CLAIM_CANNOT_CARRY_A_VERDICT")
        self.assertEqual(caught.exception.extra["fields"], ["gap_established", "market_share"])

    def test_a_claim_reference_is_recorded_once(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        self.claim(alternative=alternative, replay=replay, claim_ref="GAP-1")
        with self.assertRaises(ApiError) as caught:
            self.claim(alternative=alternative, replay=replay, claim_ref="GAP-1")
        self.assertEqual(caught.exception.code, "CLAIM_REF_ALREADY_RECORDED")

    def test_a_claim_cannot_predate_its_replay(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            self.claim(alternative=alternative, replay=replay, asserted_on="2026-12-01")
        self.assertEqual(caught.exception.code, "CLAIM_PREDATES_THE_REPLAY")

    def test_another_organisations_alternative_is_concealed(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.outsider, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK)
        self.assertEqual(caught.exception.code, "NOT_FOUND")

    def test_a_role_without_the_action_is_refused(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.signatory, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK)
        self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")

    def test_recording_is_audited(self):
        claim = self.claim()
        row = self.store.q1("SELECT * FROM audit_events WHERE action='GAP_CLAIM_RECORDED' "
                            "AND entity_id=?", (claim["id"],))
        self.assertIsNotNone(row)
        payload = json.loads(row["payload_json"])
        self.assertEqual(payload["replay_id"], claim["replay_id"])
        self.assertEqual(payload["asserts"], "feature_absence")


class TestTheThreeItemsCannotBeClaimed(ClaimFixture):
    def assert_refused(self, key, code):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref=f"GAP-{key}", replay=replay["id"],
                                    acknowledges=ACK, extra={key: "CLAIMED"})
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(caught.exception.extra["field"], key)

    def test_category_uniqueness_is_a_market_claim(self):
        self.assert_refused("category_uniqueness", "CATEGORY_UNIQUENESS_IS_A_MARKET_CLAIM")

    def test_an_exclusive_dataset_is_not_observed_here(self):
        self.assert_refused("exclusive_dataset", "EXCLUSIVE_DATASET_IS_NOT_OBSERVED_HERE")

    def test_willingness_to_pay_needs_a_price_paid(self):
        self.assert_refused("willingness_to_pay", "WILLINGNESS_TO_PAY_NEEDS_A_PRICE_PAID")

    def test_the_assertion_list_cannot_smuggle_one_in(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK,
                                    extra={"asserts": ["feature_absence", "category_uniqueness"]})
        self.assertEqual(caught.exception.code,
                         "CATEGORY_UNIQUENESS_IS_A_MARKET_CLAIM")

    def test_an_item_that_does_not_exist_is_refused_with_the_list(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"], acknowledges=ACK,
                                    extra={"asserts": ["market_dominance"]})
        self.assertEqual(caught.exception.code, "VALIDATION_FAILED")
        self.assertEqual(set(caught.exception.extra["allowed"]), set(gap_claims.ITEMS))

    def test_the_stored_assertion_is_feature_absence_and_one_case(self):
        claim = self.claim()
        self.assertEqual(claim["asserts"], "feature_absence")
        self.assertEqual(claim["scope"], "ONE_CASE")
        row = self.store.q1("SELECT * FROM gap_claims WHERE id=?", (claim["id"],))
        self.assertEqual(row["asserts"], "feature_absence")
        self.assertEqual(row["scope"], "ONE_CASE")


class TestAClaimStatesItsOwnLimits(ClaimFixture):
    def test_the_three_open_items_must_be_acknowledged(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"],
                                    acknowledges=["category_uniqueness"])
        self.assertEqual(caught.exception.code, "CLAIM_MUST_STATE_WHAT_IT_DOES_NOT_ESTABLISH")
        self.assertEqual(caught.exception.extra["missing"],
                         ["exclusive_dataset", "willingness_to_pay"])

    def test_no_acknowledgement_at_all_is_refused(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"])
        self.assertEqual(caught.exception.code, "CLAIM_MUST_STATE_WHAT_IT_DOES_NOT_ESTABLISH")

    def test_the_acknowledgement_is_stored_on_the_claim(self):
        claim = self.claim()
        self.assertEqual(sorted(claim["acknowledges"]), sorted(ACK))
        row = self.store.q1("SELECT acknowledges FROM gap_claims WHERE id=?", (claim["id"],))
        self.assertEqual(sorted(row["acknowledges"].split(",")), sorted(ACK))

    def test_the_claim_states_what_it_does_not_establish(self):
        claim = self.claim()
        stated = " ".join(claim["does_not_establish"])
        for fragment in ("feature absence beyond", "no other tool or team",
                         "market", "datasets", "willingness to pay"):
            self.assertIn(fragment, stated)
        self.assertFalse(claim["decides"])
        self.assertTrue(claim["not_a_purchase_recommendation"])

    def test_an_unknown_acknowledgement_is_refused_with_the_list(self):
        alternative = self.alternative()
        replay = self.replayed(alternative)
        with self.assertRaises(ApiError) as caught:
            gap_claims.record_claim(self.store, self.admin, alternative["id"],
                                    claim_ref="GAP-1", replay=replay["id"],
                                    acknowledges=ACK + ["market_share"])
        self.assertEqual(caught.exception.code, "VALIDATION_FAILED")
        self.assertEqual(caught.exception.extra["field"], "market_share")


class TestWhatTheClaimSupports(ClaimFixture):
    def test_a_claim_against_an_observed_failure_is_supported(self):
        claim = self.claim()
        self.assertEqual(claim["state"], "SUPPORTED_BY_THIS_REPLAY")
        self.assertTrue(claim["gap_established"])
        self.assertEqual(claim["workflow_gap"], "SUPPORTED_BY_THIS_REPLAY")
        self.assertEqual(claim["replay_reasons"], ["NOT_REPRODUCED"])

    def test_the_item_supported_is_feature_absence_on_one_case(self):
        claim = self.claim()
        feature = claim["items"]["feature_absence"]
        self.assertEqual(feature["state"], "CLAIMED")
        self.assertEqual(feature["scope"], "ONE_CASE")
        self.assertEqual(feature["case_ref"], CASE["case_ref"])
        self.assertEqual(feature["demonstrations"], ["INDEPENDENT_EXPORT"])

    def test_the_other_three_items_stay_unresolved(self):
        claim = self.claim()
        for item in ACK:
            self.assertEqual(claim["items"][item]["state"], "UNRESOLVED", item)
            self.assertEqual(claim["items"][item]["scope"], "NOT_IN_THIS_RECORD", item)
            self.assertTrue(claim["items"][item]["what_would_settle"], item)
            self.assertEqual(claim["unresolved"][item], "UNRESOLVED", item)

    def test_the_claim_shows_one_sentence_and_no_finding_of_its_own(self):
        claim = self.claim()
        self.assertIn("did not reproduce", claim["shows"])
        self.assertNotIn("lacks", claim["shows"].lower())
        self.assertNotIn("cannot", claim["shows"].lower())

    def test_a_reproduced_demonstration_is_not_part_of_the_claim(self):
        claim = self.claim()
        self.assertNotIn("SIGNATORY_HISTORY", claim["demonstrations"])

    def test_a_second_failure_is_read_from_the_replay_too(self):
        alternative = self.alternative()
        replay = self.replayed(alternative, results={
            "INDEPENDENT_EXPORT": ("NOT_REPRODUCED", "OBSERVED"),
            "SIGNATORY_HISTORY": ("NOT_REPRODUCED", "OBSERVED")})
        claim = self.claim(alternative=alternative, replay=replay)
        self.assertEqual(sorted(claim["demonstrations"]),
                         ["INDEPENDENT_EXPORT", "SIGNATORY_HISTORY"])

    def test_the_claim_does_not_make_the_register_assert_a_gap(self):
        claim = self.claim()
        row = alternatives.get_alternative(self.store, self.admin, claim["alternative_id"])
        self.assertFalse(row["gap_established"])
        self.assertEqual(row["gap_established_by"]["claim_ref"], claim["claim_ref"])
        self.assertEqual(row["feature_absence"], "CLAIMED_IN_ONE_CASE")


class TestTakingAClaimBack(ClaimFixture):
    def test_a_withdrawal_says_why_and_takes_the_support_back(self):
        claim = self.claim()
        out = gap_claims.withdraw_claim(
            self.store, self.admin, claim["id"],
            reason="The incumbent showed the export on a second call (fictional)")
        self.assertEqual(out["state"], "WITHDRAWN")
        self.assertFalse(out["gap_established"])
        self.assertEqual(out["workflow_gap"], "UNPROVEN")
        self.assertIn("second call", out["withdrawal_reason"])
        self.assertEqual(out["demonstrations"], ["INDEPENDENT_EXPORT"])

    def test_the_assertion_stays_legible_after_withdrawal(self):
        claim = self.claim()
        gap_claims.withdraw_claim(self.store, self.admin, claim["id"], reason="Corrected (fictional)")
        row = self.store.q1("SELECT * FROM gap_claims WHERE id=?", (claim["id"],))
        self.assertEqual(row["asserts"], "feature_absence")
        self.assertEqual(row["asserted_on"], "2026-12-21")
        self.assertIsNotNone(row["withdrawn_at"])

    def test_a_withdrawal_needs_a_reason(self):
        claim = self.claim()
        with self.assertRaises(ApiError) as caught:
            gap_claims.withdraw_claim(self.store, self.admin, claim["id"], reason="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("reason", caught.exception.extra["missing_field"])

    def test_a_claim_is_withdrawn_once(self):
        claim = self.claim()
        gap_claims.withdraw_claim(self.store, self.admin, claim["id"], reason="Corrected (fictional)")
        with self.assertRaises(ApiError) as caught:
            gap_claims.withdraw_claim(self.store, self.admin, claim["id"],
                                      reason="Again (fictional)")
        self.assertEqual(caught.exception.code, "GAP_CLAIM_ALREADY_WITHDRAWN")

    def test_a_withdrawal_is_audited(self):
        claim = self.claim()
        out = gap_claims.withdraw_claim(self.store, self.admin, claim["id"],
                                        reason="Corrected (fictional)")
        row = self.store.q1("SELECT * FROM audit_events WHERE action='GAP_CLAIM_WITHDRAWN' "
                            "AND entity_id=?", (out["id"],))
        self.assertIsNotNone(row)
        self.assertEqual(json.loads(row["payload_json"])["reason"], "Corrected (fictional)")

    def test_a_withdrawn_claim_is_still_on_the_register(self):
        claim = self.claim()
        gap_claims.withdraw_claim(self.store, self.admin, claim["id"], reason="Corrected (fictional)")
        row = alternatives.get_alternative(self.store, self.admin, claim["alternative_id"])
        self.assertEqual(row["next_action"], "READ_THE_GAP_CLAIM")
        self.assertIsNone(row["gap_established_by"])
        self.assertEqual(row["feature_absence"], "UNRESOLVED")


class TestTheRegisterAndTheSummary(ClaimFixture):
    def test_the_register_points_at_the_claim(self):
        alternative = self.alternative()
        self.assertEqual(alternatives.get_alternative(self.store, self.admin, alternative["id"])
                         ["next_action"], "RECORD_THE_REPLAY_AGAINST_THE_CASE")
        claim = self.claim(alternative=alternative)
        row = alternatives.get_alternative(self.store, self.admin, alternative["id"])
        self.assertEqual(row["next_action"], "READ_THE_GAP_CLAIM")
        self.assertEqual(row["claim"]["id"], claim["id"])

    def test_a_replayed_alternative_without_a_claim_still_reads_the_replay(self):
        alternative = self.alternative()
        self.replayed(alternative)
        row = alternatives.get_alternative(self.store, self.admin, alternative["id"])
        self.assertEqual(row["next_action"], "READ_THE_REPLAY")
        self.assertIsNone(row["gap_established_by"])

    def test_the_summary_counts_claims_and_keeps_the_register_at_zero(self):
        supported = self.claim()
        withdrawn = self.claim()
        gap_claims.withdraw_claim(self.store, self.admin, withdrawn["id"],
                                  reason="Corrected (fictional)")
        out = alternatives.summary(self.store, self.admin)
        self.assertEqual(out["gap_claims_recorded"], 2)
        self.assertEqual(out["gap_claims_supported"], 1)
        self.assertEqual(out["gap_claims_withdrawn"], 1)
        self.assertEqual(out["gap_established"], 0)
        self.assertEqual(out["unresolved"]["feature_absence"], "CLAIMED_IN_ONE_CASE")
        for item in ACK:
            self.assertEqual(out["unresolved"][item], "UNRESOLVED", item)
        self.assertEqual(out["gap_claims_by_item"],
                         {"feature_absence": 1, "category_uniqueness": 0,
                          "exclusive_dataset": 0, "willingness_to_pay": 0})

    def test_two_alternatives_each_hold_their_own_claims(self):
        one = self.claim()
        two = self.claim()
        listed_one = gap_claims.list_claims(self.store, self.admin, one["alternative_id"])
        self.assertEqual([item["id"] for item in listed_one["gap_claims"]], [one["id"]])
        row = alternatives.get_alternative(self.store, self.admin, two["alternative_id"])
        self.assertEqual([item["id"] for item in row["claims"]], [two["id"]])

    def test_the_list_counts_by_state(self):
        claim = self.claim()
        self.claim()
        gap_claims.withdraw_claim(self.store, self.admin, claim["id"], reason="Corrected (fictional)")
        out = gap_claims.list_claims(self.store, self.admin)
        self.assertEqual(out["count"], 2)
        self.assertEqual(out["by_state"]["WITHDRAWN"], 1)
        self.assertEqual(out["by_state"]["SUPPORTED_BY_THIS_REPLAY"], 1)
        self.assertFalse(out["decides"])

    def test_a_report_is_the_claim(self):
        claim = self.claim()
        out = gap_claims.report(self.store, self.admin, claim["id"])
        self.assertEqual(out["id"], claim["id"])
        self.assertEqual(out["items"], claim["items"])

    def test_another_organisations_claim_is_concealed(self):
        claim = self.claim()
        with self.assertRaises(ApiError) as caught:
            gap_claims.get_claim(self.store, self.outsider, claim["id"])
        self.assertEqual(caught.exception.code, "NOT_FOUND")


class TestTheClaimOverHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.token = self.dev_token(FARAH, "ORG-EPC-DEMO")

    def failed_replay(self):
        status, alt = self.call("POST", "/v1/alternatives", {
            "alternative_ref": "PORTAL-1", "label": "State portal (fictional)",
            "kind": "STATUTORY_PORTAL", "publisher": "Board (fictional)",
            "title": "Workflow page (fictional)", "retrieved_at": "2026-12-20",
            "establishes": "An application can be filed.",
            "does_not_establish": "That the copy is operative.",
            "demonstration": "Play the same redacted case."}, token=self.token)
        self.assertEqual(status, 201, alt)
        status, asked = self.call(
            "POST", f"/v1/alternatives/{alt['id']}/demonstrations",
            {"task": "INDEPENDENT_EXPORT", "asked_of": "Vendor (fictional)"}, token=self.token)
        self.assertEqual(status, 201, asked)
        self.call("POST",
                  f"/v1/alternatives/{alt['id']}/demonstrations/"
                  f"{asked['demonstrations'][-1]['id']}/response",
                  {"response": "OFFERED"}, token=self.token)
        _, replay = self.call("POST", f"/v1/alternatives/{alt['id']}/replays", CASE,
                              token=self.token)
        self.call("POST", f"/v1/replays/{replay['id']}/tasks", {
            "task": "INDEPENDENT_EXPORT", "result": "NOT_REPRODUCED", "observed": "OBSERVED",
            "basis_ref": "No export without the contractor (fictional)"}, token=self.token)
        self.call("POST", f"/v1/replays/{replay['id']}/effort", {
            "incumbent_minutes": 95, "our_minutes": 40, "incumbent_setup_minutes": 600,
            "incumbent_source": "OBSERVED"}, token=self.token)
        _, closed = self.call("POST", f"/v1/replays/{replay['id']}/close", {}, token=self.token)
        self.assertEqual(closed["disposition"], "GAP_SUPPORTS_THE_PLATFORM")
        return alt, closed

    def test_the_claim_round_trips_and_reports_what_it_supports(self):
        alt, replay = self.failed_replay()
        status, claim = self.call("POST", f"/v1/alternatives/{alt['id']}/gap-claims", {
            "claim_ref": "GAP-REF-1", "replay": replay["id"], "acknowledges": ACK,
            "asserted_on": "2026-12-21"}, token=self.token)
        self.assertEqual(status, 201, claim)
        self.assertEqual(claim["state"], "SUPPORTED_BY_THIS_REPLAY")
        self.assertTrue(claim["gap_established"])
        self.assertEqual(claim["items"]["exclusive_dataset"]["state"], "UNRESOLVED")
        status, reported = self.call("GET", f"/v1/gap-claims/{claim['id']}/report",
                                     token=self.token)
        self.assertEqual(status, 200)
        self.assertFalse(reported["decides"])
        self.assertTrue(reported["not_a_purchase_recommendation"])

    def test_a_claim_without_its_limits_is_refused_over_http(self):
        alt, replay = self.failed_replay()
        status, body = self.call("POST", f"/v1/alternatives/{alt['id']}/gap-claims", {
            "claim_ref": "GAP-REF-1", "replay": replay["id"]}, token=self.token)
        self.assertEqual(status, 422)
        self.assertEqual(body["code"], "CLAIM_MUST_STATE_WHAT_IT_DOES_NOT_ESTABLISH")

    def test_the_register_lists_the_claims(self):
        alt, replay = self.failed_replay()
        self.call("POST", f"/v1/alternatives/{alt['id']}/gap-claims", {
            "claim_ref": "GAP-REF-1", "replay": replay["id"], "acknowledges": ACK},
            token=self.token)
        status, listed = self.call("GET", f"/v1/alternatives/{alt['id']}/gap-claims",
                                   token=self.token)
        self.assertEqual((status, listed["count"]), (200, 1))
        status, row = self.call("GET", f"/v1/alternatives/{alt['id']}", token=self.token)
        self.assertEqual((status, row["next_action"]), (200, "READ_THE_GAP_CLAIM"))

    def test_a_claim_needs_a_session_and_is_concealed_between_organisations(self):
        status, body = self.call("GET", "/v1/gap-claims/GAP-NOPE")
        self.assertEqual((status, body["code"]), (401, "SESSION_EXPIRED"))
        alt, replay = self.failed_replay()
        _, claim = self.call("POST", f"/v1/alternatives/{alt['id']}/gap-claims", {
            "claim_ref": "GAP-REF-1", "replay": replay["id"], "acknowledges": ACK},
            token=self.token)
        outsider = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        status, body = self.call("GET", f"/v1/gap-claims/{claim['id']}", token=outsider)
        self.assertEqual((status, body["code"]), (404, "NOT_FOUND"))

    def test_health_reports_this_release(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, RELEASE))


class TestTheCommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "claims.db")

    def run_cli(self, *argv):
        args = [argv[0], "--db", self.db, *argv[1:]]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = gap_claims._cli(args)
        return code, out.getvalue()

    def prepared(self):
        """A store on disk with a failed replay, ready for a claim."""
        from app.db import Store
        from app.seed import seed_demo
        store = Store(self.db)
        seed_demo(store)
        admin = actor(store, FARAH)
        alt = alternatives.record_alternative(
            store, admin, alternative_ref="PORTAL-9", label="Portal (fictional)",
            kind="STATUTORY_PORTAL", publisher="Board (fictional)",
            title="Page (fictional)", retrieved_at="2026-12-20",
            establishes="Filed.", does_not_establish="Not operative.",
            demonstration="Retrieve the instrument.")
        asked = alternatives.ask_for_demonstration(
            store, admin, alt["id"], task="INDEPENDENT_EXPORT",
            asked_of="Vendor (fictional)")
        alternatives.record_response(store, admin, alt["id"],
                                     asked["demonstrations"][-1]["id"], response="OFFERED")
        replay = replays.open_replay(store, admin, alt["id"], **CASE)
        replays.record_task_result(store, admin, replay["id"], task="INDEPENDENT_EXPORT",
                                   result="NOT_REPRODUCED", observed="OBSERVED",
                                   basis_ref="No export (fictional)")
        replays.record_effort(store, admin, replay["id"], incumbent_minutes=95,
                              our_minutes=40, incumbent_setup_minutes=600,
                              incumbent_source="OBSERVED")
        closed = replays.close_replay(store, admin, replay["id"])
        return alt, closed

    def test_the_cli_records_a_claim_and_names_the_four_items(self):
        alt, replay = self.prepared()
        code, text = self.run_cli("record", "--alternative", alt["id"],
                                  "--replay", replay["id"], "--claim-ref", "GAP-REF-1",
                                  "--acknowledge",
                                  "category_uniqueness,exclusive_dataset,willingness_to_pay",
                                  "--asserted-on", "2026-12-21")
        self.assertEqual(code, 0, text)
        self.assertIn("SUPPORTED_BY_THIS_REPLAY", text)
        self.assertIn("feature_absence", text)
        self.assertIn("gap established: True", text)
        self.assertIn("category_uniqueness", text)

    def test_the_cli_refuses_a_claim_that_does_not_state_its_limits(self):
        alt, replay = self.prepared()
        code, text = self.run_cli("record", "--alternative", alt["id"],
                                  "--replay", replay["id"], "--claim-ref", "GAP-REF-2",
                                  "--acknowledge", "category_uniqueness")
        self.assertEqual(code, 2)
        self.assertIn("REFUSED CLAIM_MUST_STATE_WHAT_IT_DOES_NOT_ESTABLISH", text)


if __name__ == "__main__":
    unittest.main()
