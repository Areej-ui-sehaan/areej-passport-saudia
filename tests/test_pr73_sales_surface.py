"""PR-73: the briefing a buyer is shown (Delivery Plan §04).

Everything before this module exists so that the document put in front of a buyer has nothing in it
a record does not support, so the tests here are about the surface's own discipline: it needs a
supported claim, it always presents eight sections, it refuses a price and a verdict by name, and
what it hands over is a snapshot with a digest — a later withdrawal of the claim does not change
what the buyer was shown, and an edit to the stored content is visible as a digest that no longer
matches.

Fictional data only: the alternatives, vendors, buyers and cases named here do not exist.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest

from app import RELEASE, alternatives, gap_claims, replays, sales_surface
from app.errors import ApiError
from app.seed import FARAH, MEERA, NIKHIL
from tests.support import actor, seeded_store
from tests.test_http_api import HttpFixture

CASE = dict(case_ref="RB-CASE-1 (fictional)",
            case_basis="Site names, quantities and contract terms redacted (fictional)",
            replayed_on="2026-12-20")
TASKS = ("INDEPENDENT_EXPORT", "SIGNATORY_HISTORY")
ACK = ["category_uniqueness", "exclusive_dataset", "willingness_to_pay"]
BUYER = "Navi Mumbai buyer (fictional)"


class SurfaceFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)      # register, replay, claim, surface
        self.outsider = actor(self.store, MEERA)   # another organisation
        self.signatory = actor(self.store, NIKHIL)  # same org, none of the four actions
        self.refs = 0

    def alternative(self, ref=None, tasks=TASKS):
        self.refs += 1
        ref = ref or f"ALT-{self.refs}"
        out = alternatives.record_alternative(
            self.store, self.admin, alternative_ref=ref, label=f"{ref} (fictional)",
            kind="STATUTORY_PORTAL", publisher="Board (fictional)",
            title="Workflow page (fictional)", retrieved_at="2026-12-20",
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

    def replay(self, alternative):
        out = replays.open_replay(self.store, self.admin, alternative["id"], **CASE)
        plan = {"INDEPENDENT_EXPORT": ("NOT_REPRODUCED", "OBSERVED"),
                "SIGNATORY_HISTORY": ("REPRODUCED", "OBSERVED")}
        for task, (result, observed) in plan.items():
            out = replays.record_task_result(
                self.store, self.admin, out["id"], task=task, result=result,
                observed=observed, basis_ref=f"{task} shown on the call (fictional)")
        replays.record_effort(self.store, self.admin, out["id"], incumbent_minutes=95,
                              our_minutes=40, incumbent_setup_minutes=600,
                              incumbent_source="OBSERVED")
        return replays.close_replay(self.store, self.admin, out["id"])

    def claim(self, alternative, replay):
        return gap_claims.record_claim(
            self.store, self.admin, alternative["id"],
            claim_ref=f"GAP-REF-{self.refs}", replay=replay["id"], acknowledges=list(ACK),
            asserted_on="2026-12-21")

    def prepared(self):
        """An alternative, a replayed failure and the supported claim a briefing needs."""
        alternative = self.alternative()
        replay = self.replay(alternative)
        return alternative, replay, self.claim(alternative, replay)

    def issue(self, alternative=None, claim=None, **kw):
        if alternative is None:
            alternative, _, claim = self.prepared()
        elif claim is None:
            replay = self.replay(alternative)
            claim = self.claim(alternative, replay)
        body = dict(briefing_ref=f"BRF-{self.refs}", claim=claim["id"], issued_to=BUYER,
                    issued_on="2026-12-22")
        body.update(kw)
        return sales_surface.issue_briefing(self.store, self.admin, alternative["id"], **body)


class TestABriefingNeedsAClaim(SurfaceFixture):
    def test_nothing_claimed_means_nothing_to_present(self):
        alternative = self.alternative()
        with self.assertRaises(ApiError) as caught:
            sales_surface.issue_briefing(self.store, self.admin, alternative["id"],
                                         briefing_ref="BRF-1", claim=None, issued_to=BUYER)
        self.assertEqual(caught.exception.code, "BRIEFING_NEEDS_A_CLAIM")

    def test_a_blank_claim_reference_is_a_missing_basis(self):
        alternative = self.alternative()
        replay = self.replay(alternative)
        self.claim(alternative, replay)
        with self.assertRaises(ApiError) as caught:
            sales_surface.issue_briefing(self.store, self.admin, alternative["id"],
                                         briefing_ref="BRF-1", claim="", issued_to=BUYER)
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("claim", caught.exception.extra["missing_field"])

    def test_a_withdrawn_claim_cannot_be_presented(self):
        alternative, _, claim = self.prepared()
        gap_claims.withdraw_claim(self.store, self.admin, claim["id"],
                                  reason="Second call showed it (fictional)")
        with self.assertRaises(ApiError) as caught:
            self.issue(alternative=alternative, claim=claim)
        self.assertEqual(caught.exception.code, "CLAIM_WAS_WITHDRAWN")
        self.assertIn("Second call", caught.exception.extra["withdrawal_reason"])

    def test_a_claim_against_another_alternative_cannot_be_presented(self):
        one = self.alternative()
        replay = self.replay(one)
        claim = self.claim(one, replay)
        other = self.alternative()
        with self.assertRaises(ApiError) as caught:
            self.issue(alternative=other, claim=claim)
        self.assertEqual(caught.exception.code, "BRIEFING_IS_ABOUT_ANOTHER_ALTERNATIVES_CLAIM")

    def test_a_briefing_needs_a_recipient(self):
        alternative, _, claim = self.prepared()
        with self.assertRaises(ApiError) as caught:
            self.issue(alternative=alternative, claim=claim, issued_to="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("issued_to", caught.exception.extra["missing_field"])

    def test_a_briefing_reference_is_used_once(self):
        alternative, _, claim = self.prepared()
        self.issue(alternative=alternative, claim=claim, briefing_ref="BRF-1")
        with self.assertRaises(ApiError) as caught:
            self.issue(alternative=alternative, claim=claim, briefing_ref="BRF-1")
        self.assertEqual(caught.exception.code, "BRIEFING_REFERENCE_ALREADY_USED")

    def test_a_briefing_cannot_predate_its_claim(self):
        alternative, _, claim = self.prepared()
        with self.assertRaises(ApiError) as caught:
            self.issue(alternative=alternative, claim=claim, issued_on="2026-12-01")
        self.assertEqual(caught.exception.code, "BRIEFING_PREDATES_THE_CLAIM")

    def test_another_organisations_alternative_is_concealed(self):
        alternative, _, claim = self.prepared()
        with self.assertRaises(ApiError) as caught:
            sales_surface.issue_briefing(self.store, self.outsider, alternative["id"],
                                         briefing_ref="BRF-1", claim=claim["id"],
                                         issued_to=BUYER)
        self.assertEqual(caught.exception.code, "NOT_FOUND")

    def test_a_role_without_the_action_is_refused(self):
        alternative, _, claim = self.prepared()
        with self.assertRaises(ApiError) as caught:
            sales_surface.issue_briefing(self.store, self.signatory, alternative["id"],
                                         briefing_ref="BRF-1", claim=claim["id"],
                                         issued_to=BUYER)
        self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")

    def test_issuing_is_audited(self):
        briefing = self.issue()
        row = self.store.q1("SELECT * FROM audit_events WHERE action='BRIEFING_ISSUED' AND "
                            "entity_id=?", (briefing["id"],))
        self.assertIsNotNone(row)
        payload = json.loads(row["payload_json"])
        self.assertEqual(payload["issued_to"], BUYER)
        self.assertEqual(payload["digest"], briefing["digest"])


class TestTheEightSections(SurfaceFixture):
    def test_all_eight_sections_are_always_present_in_order(self):
        briefing = self.issue()
        self.assertEqual(tuple(briefing["sections"]), sales_surface.SECTIONS)
        self.assertEqual(briefing["section_names"], list(sales_surface.SECTIONS))

    def test_the_case_section_is_one_redacted_case(self):
        briefing = self.issue()
        case = briefing["sections"]["the_case"]
        self.assertEqual(case["case_ref"], CASE["case_ref"])
        self.assertEqual(case["what_was_redacted"], CASE["case_basis"])
        self.assertTrue(case["one_case_only"])
        self.assertEqual(case["replayed_on"], CASE["replayed_on"])

    def test_what_was_observed_lists_every_demonstration_with_its_evidence(self):
        briefing = self.issue()
        observed = briefing["sections"]["what_was_observed"]
        self.assertEqual([item["demonstration"] for item in observed["demonstrations"]], list(TASKS))
        self.assertEqual([item["result"] for item in observed["demonstrations"]],
                         ["NOT_REPRODUCED", "REPRODUCED"])
        self.assertTrue(all(item["is_evidence"] for item in observed["demonstrations"]))
        self.assertIn("SELF_REPORTED", observed["sentence"])

    def test_the_one_assertion_is_one_item_on_one_case(self):
        briefing = self.issue()
        assertion = briefing["sections"]["the_one_assertion"]
        self.assertEqual(assertion["asserts"], "feature_absence")
        self.assertEqual(assertion["scope"], "ONE_CASE")
        self.assertEqual(assertion["failed_demonstrations"], ["INDEPENDENT_EXPORT"])

    def test_what_is_not_established_carries_the_three_items_and_no_fourth(self):
        briefing = self.issue()
        items = briefing["sections"]["what_is_not_established"]["items"]
        self.assertEqual(sorted(items), sorted(ACK))
        for name in ACK:
            self.assertEqual(items[name]["state"], "UNRESOLVED", name)
            self.assertTrue(items[name]["what_would_settle"], name)
        self.assertTrue(briefing["sections"]["what_is_not_established"]["beyond_one_case"])

    def test_the_alternatives_are_listed_in_recorded_order_and_not_ranked(self):
        first, _, claim = self.prepared()
        second = self.alternative()
        self.replay(second)
        briefing = self.issue(alternative=first, claim=claim)
        considered = briefing["sections"]["alternatives_considered"]
        self.assertEqual(considered["count"], 2)
        self.assertEqual([item["listed"] for item in considered["alternatives"]], [1, 2])
        self.assertIn("not a ranking", considered["order"])
        presented = [item for item in considered["alternatives"] if item["is_the_one_presented"]]
        self.assertEqual(len(presented), 1)
        self.assertEqual(presented[0]["alternative_ref"], first["alternative_ref"])

    def test_the_alternatives_section_counts_asked_offered_and_refused(self):
        alternative, _, claim = self.prepared()
        briefing = self.issue(alternative=alternative, claim=claim)
        item = briefing["sections"]["alternatives_considered"]["alternatives"][0]
        self.assertEqual((item["demonstrations_asked"], item["offered"], item["refused"]),
                         (2, 2, 0))

    def test_effort_carries_measured_minutes_and_the_one_day_test(self):
        briefing = self.issue()
        effort = briefing["sections"]["effort"]
        self.assertEqual((effort["our_minutes"], effort["incumbent_minutes"],
                          effort["incumbent_setup_minutes"]), (40, 95, 600))
        self.assertEqual(effort["one_day_minutes"], 480)
        self.assertFalse(effort["within_one_day"])
        self.assertEqual(effort["measured_by"], "OBSERVED")

    def test_what_a_reader_can_do_next_is_not_a_purchase(self):
        briefing = self.issue()
        steps = " ".join(briefing["sections"]["what_you_can_do_next"]["steps"])
        self.assertNotIn("buy", steps.lower())
        self.assertNotIn("purchase", steps.lower())
        self.assertIn("check", briefing["sections"]["what_you_can_do_next"]["note"])

    def test_the_limits_section_is_on_the_surface(self):
        briefing = self.issue()
        limits = briefing["sections"]["limits"]
        self.assertFalse(limits["decides"])
        self.assertTrue(limits["not_a_purchase_recommendation"])
        self.assertTrue(limits["no_price_on_this_surface"])
        self.assertTrue(limits["no_score_or_ranking"])
        self.assertEqual(limits["sections_are_fixed"], list(sales_surface.SECTIONS))
        self.assertFalse(briefing["decides"])
        self.assertTrue(briefing["not_a_purchase_recommendation"])

    def test_the_text_a_buyer_reads_says_the_same(self):
        briefing = self.issue()
        text = briefing["text"]
        self.assertIn(CASE["case_ref"], text)
        self.assertIn("INDEPENDENT_EXPORT", text)
        self.assertIn("category_uniqueness: UNRESOLVED", text)
        self.assertIn("decides False", text)
        self.assertNotIn("₹", text)


class TestTheSurfaceRefusesAPriceAndAVerdict(SurfaceFixture):
    def assert_refused(self, body, code):
        alternative, _, claim = self.prepared()
        with self.assertRaises(ApiError) as caught:
            sales_surface.issue_briefing(self.store, self.admin, alternative["id"],
                                         briefing_ref="BRF-1", claim=claim["id"],
                                         issued_to=BUYER, extra=body)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_a_price_has_no_place_on_the_surface(self):
        error = self.assert_refused({"price": "₹4,50,000"}, "SURFACE_CANNOT_CARRY_A_PRICE")
        self.assertEqual(error.extra["fields"], ["price"])

    def test_a_discount_or_a_quote_is_a_price(self):
        error = self.assert_refused({"discount": "10%", "quote": "per site"},
                                    "SURFACE_CANNOT_CARRY_A_PRICE")
        self.assertEqual(error.extra["fields"], ["discount", "quote"])

    def test_a_recommendation_is_the_reader_s(self):
        error = self.assert_refused({"recommendation": "replace"},
                                    "SURFACE_CANNOT_CARRY_A_VERDICT")
        self.assertEqual(error.extra["fields"], ["recommendation"])

    def test_a_ranking_or_a_forecast_is_refused(self):
        error = self.assert_refused({"ranking": ["a", "b"], "forecast": "60 cases"},
                                    "SURFACE_CANNOT_CARRY_A_VERDICT")
        self.assertEqual(error.extra["fields"], ["forecast", "ranking"])

    def test_the_sections_cannot_be_chosen(self):
        error = self.assert_refused({"omit": ["limits"]}, "SURFACE_SECTIONS_ARE_FIXED")
        self.assertEqual(error.extra["sections"], list(sales_surface.SECTIONS))

    def test_a_price_outranks_a_verdict_in_the_refusal(self):
        self.assert_refused({"price": "1", "score": 9}, "SURFACE_CANNOT_CARRY_A_PRICE")


class TestTheBriefingIsASnapshot(SurfaceFixture):
    def test_a_fresh_briefing_matches_its_own_digest(self):
        briefing = self.issue()
        self.assertTrue(briefing["digest_matches"])
        self.assertEqual(len(briefing["digest"]), 64)

    def test_the_stored_content_is_what_the_buyer_was_shown(self):
        briefing = self.issue()
        row = self.store.q1("SELECT * FROM briefings WHERE id=?", (briefing["id"],))
        self.assertEqual(json.loads(row["content_json"]), briefing["sections"])
        self.assertEqual(row["digest"], briefing["digest"])

    def test_a_withdrawal_afterwards_does_not_rewrite_the_surface(self):
        alternative, _, claim = self.prepared()
        briefing = self.issue(alternative=alternative, claim=claim)
        gap_claims.withdraw_claim(self.store, self.admin, claim["id"],
                                  reason="Second call showed it (fictional)")
        again = sales_surface.get_briefing(self.store, self.admin, briefing["id"])
        self.assertEqual(again["sections"], briefing["sections"])
        self.assertTrue(again["digest_matches"])
        self.assertEqual(again["state"], "ISSUED")

    def test_an_edited_surface_is_visible_as_a_digest_that_does_not_match(self):
        briefing = self.issue()
        row = self.store.q1("SELECT content_json FROM briefings WHERE id=?", (briefing["id"],))
        content = json.loads(row["content_json"])
        content["the_one_assertion"]["sentence"] = "The incumbent cannot do this at all."
        with self.store.tx() as conn:
            conn.execute("UPDATE briefings SET content_json=? WHERE id=?",
                         (json.dumps(content), briefing["id"]))
        again = sales_surface.get_briefing(self.store, self.admin, briefing["id"])
        self.assertFalse(again["digest_matches"])

    def test_the_list_reports_whether_each_digest_still_matches(self):
        briefing = self.issue()
        listed = sales_surface.list_briefings(self.store, self.admin)
        self.assertEqual(listed["count"], 1)
        self.assertTrue(listed["briefings"][0]["digest_matches"])
        self.assertEqual(listed["briefings"][0]["digest"], briefing["digest"])

    def test_a_report_is_the_briefing(self):
        briefing = self.issue()
        out = sales_surface.report(self.store, self.admin, briefing["id"])
        self.assertEqual(out["sections"], briefing["sections"])
        self.assertEqual(out["text"], briefing["text"])


class TestSupersedingABriefing(SurfaceFixture):
    def test_a_supersede_says_why_and_changes_no_content(self):
        briefing = self.issue()
        out = sales_surface.supersede_briefing(
            self.store, self.admin, briefing["id"],
            reason="The setup minutes were measured again (fictional)")
        self.assertEqual(out["state"], "SUPERSEDED")
        self.assertEqual(out["sections"], briefing["sections"])
        self.assertEqual(out["digest"], briefing["digest"])
        self.assertIn("measured again", out["supersede_reason"])

    def test_a_supersede_needs_a_reason(self):
        briefing = self.issue()
        with self.assertRaises(ApiError) as caught:
            sales_surface.supersede_briefing(self.store, self.admin, briefing["id"], reason="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("reason", caught.exception.extra["missing_field"])

    def test_a_briefing_is_superseded_once(self):
        briefing = self.issue()
        sales_surface.supersede_briefing(self.store, self.admin, briefing["id"],
                                         reason="Corrected (fictional)")
        with self.assertRaises(ApiError) as caught:
            sales_surface.supersede_briefing(self.store, self.admin, briefing["id"],
                                             reason="Again (fictional)")
        self.assertEqual(caught.exception.code, "BRIEFING_ALREADY_SUPERSEDED")

    def test_a_supersede_is_audited(self):
        briefing = self.issue()
        out = sales_surface.supersede_briefing(self.store, self.admin, briefing["id"],
                                               reason="Corrected (fictional)")
        row = self.store.q1("SELECT * FROM audit_events WHERE action='BRIEFING_SUPERSEDED' "
                            "AND entity_id=?", (out["id"],))
        self.assertIsNotNone(row)
        payload = json.loads(row["payload_json"])
        self.assertEqual(payload["digest"], briefing["digest"])
        self.assertEqual(payload["reason"], "Corrected (fictional)")

    def test_a_supersede_cannot_smuggle_a_price_onto_the_surface(self):
        briefing = self.issue()
        with self.assertRaises(ApiError) as caught:
            sales_surface.supersede_briefing(self.store, self.admin, briefing["id"],
                                             reason="Repriced", extra={"price": "₹1"})
        self.assertEqual(caught.exception.code, "SURFACE_CANNOT_CARRY_A_PRICE")

    def test_a_superseded_briefing_is_what_the_buyer_was_shown(self):
        briefing = self.issue()
        out = sales_surface.supersede_briefing(self.store, self.admin, briefing["id"],
                                               reason="Corrected (fictional)")
        self.assertIn("INDEPENDENT_EXPORT", out["text"])
        self.assertIn("SUPERSEDED", sales_surface.list_briefings(self.store, self.admin)
                      ["by_state"])


class TestTheRegisterAndTheSummary(SurfaceFixture):
    def test_the_register_points_at_the_briefing_once_one_exists(self):
        alternative, _, claim = self.prepared()
        before = alternatives.get_alternative(self.store, self.admin, alternative["id"])
        self.assertEqual(before["next_action"], "READ_THE_GAP_CLAIM")
        briefing = self.issue(alternative=alternative, claim=claim)
        after = alternatives.get_alternative(self.store, self.admin, alternative["id"])
        self.assertEqual(after["next_action"], "READ_THE_BRIEFING")
        self.assertEqual(after["briefing"]["id"], briefing["id"])
        self.assertEqual(len(after["briefings"]), 1)

    def test_the_summary_counts_briefings_and_keeps_the_register_at_zero(self):
        self.issue()
        briefing = self.issue()
        sales_surface.supersede_briefing(self.store, self.admin, briefing["id"],
                                         reason="Corrected (fictional)")
        out = alternatives.summary(self.store, self.admin)
        self.assertEqual(out["briefings_issued"], 2)
        self.assertEqual(out["briefings_superseded"], 1)
        self.assertEqual(out["gap_established"], 0)
        self.assertEqual(out["unresolved"]["exclusive_dataset"], "UNRESOLVED")

    def test_a_briefing_does_not_appear_on_another_alternative(self):
        first, _, claim = self.prepared()
        self.issue(alternative=first, claim=claim)
        second = self.alternative()
        row = alternatives.get_alternative(self.store, self.admin, second["id"])
        self.assertEqual(row["briefings"], [])
        self.assertIsNone(row["briefing"])

    def test_another_organisations_briefing_is_concealed(self):
        briefing = self.issue()
        with self.assertRaises(ApiError) as caught:
            sales_surface.get_briefing(self.store, self.outsider, briefing["id"])
        self.assertEqual(caught.exception.code, "NOT_FOUND")


class TestTheSurfaceOverHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.token = self.dev_token(FARAH, "ORG-EPC-DEMO")

    def prepared(self):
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
        self.call("POST", f"/v1/alternatives/{alt['id']}/demonstrations/"
                          f"{asked['demonstrations'][-1]['id']}/response",
                  {"response": "OFFERED"}, token=self.token)
        _, replay = self.call("POST", f"/v1/alternatives/{alt['id']}/replays", CASE,
                              token=self.token)
        self.call("POST", f"/v1/replays/{replay['id']}/tasks", {
            "task": "INDEPENDENT_EXPORT", "result": "NOT_REPRODUCED", "observed": "OBSERVED",
            "basis_ref": "No export (fictional)"}, token=self.token)
        self.call("POST", f"/v1/replays/{replay['id']}/effort", {
            "incumbent_minutes": 95, "our_minutes": 40, "incumbent_setup_minutes": 600,
            "incumbent_source": "OBSERVED"}, token=self.token)
        _, closed = self.call("POST", f"/v1/replays/{replay['id']}/close", {}, token=self.token)
        _, claim = self.call("POST", f"/v1/alternatives/{alt['id']}/gap-claims", {
            "claim_ref": "GAP-REF-1", "replay": closed["id"], "acknowledges": ACK,
            "asserted_on": "2026-12-21"}, token=self.token)
        return alt, closed, claim

    def test_the_briefing_round_trips_with_its_digest_and_its_limits(self):
        alt, _, claim = self.prepared()
        status, briefing = self.call("POST", f"/v1/alternatives/{alt['id']}/briefings", {
            "briefing_ref": "BRF-1", "claim": claim["id"], "issued_to": BUYER,
            "issued_on": "2026-12-22"}, token=self.token)
        self.assertEqual(status, 201, briefing)
        self.assertTrue(briefing["digest_matches"])
        self.assertEqual(sorted(briefing["sections"]), sorted(sales_surface.SECTIONS))
        self.assertFalse(briefing["decides"])
        status, reported = self.call("GET", f"/v1/briefings/{briefing['id']}/report",
                                     token=self.token)
        self.assertEqual((status, reported["digest"]), (200, briefing["digest"]))

    def test_a_price_is_refused_over_http(self):
        alt, _, claim = self.prepared()
        status, body = self.call("POST", f"/v1/alternatives/{alt['id']}/briefings", {
            "briefing_ref": "BRF-1", "claim": claim["id"], "issued_to": BUYER,
            "price": "₹4,50,000"}, token=self.token)
        self.assertEqual((status, body["code"]), (422, "SURFACE_CANNOT_CARRY_A_PRICE"))

    def test_the_register_lists_the_briefings(self):
        alt, _, claim = self.prepared()
        self.call("POST", f"/v1/alternatives/{alt['id']}/briefings", {
            "briefing_ref": "BRF-1", "claim": claim["id"], "issued_to": BUYER}, token=self.token)
        status, listed = self.call("GET", f"/v1/alternatives/{alt['id']}/briefings",
                                   token=self.token)
        self.assertEqual((status, listed["count"]), (200, 1))
        status, row = self.call("GET", f"/v1/alternatives/{alt['id']}", token=self.token)
        self.assertEqual((status, row["next_action"]), (200, "READ_THE_BRIEFING"))

    def test_a_briefing_needs_a_session_and_is_concealed_between_organisations(self):
        status, body = self.call("GET", "/v1/briefings/BRF-NOPE")
        self.assertEqual((status, body["code"]), (401, "SESSION_EXPIRED"))
        alt, _, claim = self.prepared()
        _, briefing = self.call("POST", f"/v1/alternatives/{alt['id']}/briefings", {
            "briefing_ref": "BRF-1", "claim": claim["id"], "issued_to": BUYER}, token=self.token)
        outsider = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        status, body = self.call("GET", f"/v1/briefings/{briefing['id']}", token=outsider)
        self.assertEqual((status, body["code"]), (404, "NOT_FOUND"))

    def test_health_reports_this_release(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, RELEASE))


class TestTheCommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "briefings.db")

    def run_cli(self, *argv):
        args = [argv[0], "--db", self.db, *argv[1:]]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = sales_surface._cli(args)
        return code, out.getvalue()

    def prepared(self):
        """A store on disk with a supported claim, ready for a briefing."""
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
            store, admin, alt["id"], task="INDEPENDENT_EXPORT", asked_of="Vendor (fictional)")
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
        claim = gap_claims.record_claim(store, admin, alt["id"], claim_ref="GAP-REF-1",
                                        replay=closed["id"], acknowledges=list(ACK),
                                        asserted_on="2026-12-21")
        return alt, claim

    def test_the_cli_issues_a_briefing_and_prints_its_limits(self):
        alt, claim = self.prepared()
        code, text = self.run_cli("issue", "--alternative", alt["id"],
                                  "--claim", claim["id"], "--briefing-ref", "BRF-1",
                                  "--issued-to", BUYER, "--issued-on", "2026-12-22")
        self.assertEqual(code, 0, text)
        self.assertIn("BRIEFING — RB-CASE-1", text)
        self.assertIn("category_uniqueness: UNRESOLVED", text)
        self.assertIn("decides False", text)
        self.assertIn("matches: True", text)

    def test_the_cli_refuses_a_briefing_with_no_claim(self):
        alt, _ = self.prepared()
        code, text = self.run_cli("issue", "--alternative", alt["id"], "--claim", "",
                                  "--briefing-ref", "BRF-2", "--issued-to", BUYER)
        self.assertEqual(code, 2)
        self.assertIn("REFUSED", text)

    def test_the_cli_lists_the_briefings(self):
        alt, claim = self.prepared()
        self.run_cli("issue", "--alternative", alt["id"], "--claim", claim["id"],
                     "--briefing-ref", "BRF-1", "--issued-to", BUYER)
        code, text = self.run_cli("list")
        self.assertEqual(code, 0, text)
        self.assertIn("BRF-1", text)
        self.assertIn(BUYER, text)


if __name__ == "__main__":
    unittest.main()
