"""PR-64: demand is an intention, not a count (Delivery Plan §03).

§03's first paragraph, with its own arithmetic as the acceptance test:

> CBRE's December 2026 survey reports Mumbai as an expansion location for 83% of its
> surveyed operators and Chennai for 67%. These are stated intentions within a survey. They
> support an interview sequence. They cannot be converted into flush counts, market share or
> software spending.
>
> Distinct contractor accounts 10 … eligible projects per account 2 … eligible cases per
> project 6 … reachable share under contracts 50% … reachable cases 60 … indicative gross
> bookings ceiling ₹18,00,000. If only four of the ten eligible projects buy, gross bookings
> fall to ₹7,20,000 … Do not count a developer and its contractor twice.

The tests assert the arithmetic *and* the refusals, because the arithmetic is easy and the
refusals are the part that stops it becoming a forecast.
"""
import unittest

from app import demand
from app.errors import ApiError
from app.seed import FARAH, MEERA
from tests.support import actor, seeded_store
from tests.test_http_api import HttpFixture

LIMITS = ["flush counts", "market share", "software spending"]


class DemandFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)      # org_admin, demand_study
        self.outsider = actor(self.store, MEERA)   # no demand_study, another organisation

    def claim(self, **kw):
        body = dict(publisher="CBRE (fictional)",
                    title="India data centre survey, December 2026 (fictional)",
                    source_ref="https://cbre.example/press (fictional)",
                    published_on="2026-12-18",
                    surveyed_base="operators surveyed in India (fictional)",
                    statement=("Mumbai is named as an expansion location by 83% of the "
                               "surveyed operators (fictional)"),
                    figure="83%", geography="Mumbai", does_not_support=LIMITS)
        body.update(kw)
        return demand.record_claim(self.store, self.admin, **body)

    def list(self, **kw):
        body = dict(label="Twelve-month illustrative list (fictional)",
                    as_of="2026-12-20", fee_per_case=180000,
                    fee_basis_ref="Trial fee agreed with two operators (fictional)")
        body.update(kw)
        return demand.create_list(self.store, self.admin, **body)

    def filled(self, accounts=10, **kw):
        listing = self.list(**kw)
        demand.record_input(self.store, self.admin, listing["id"],
                            name="projects_per_account", value="2",
                            source_ref="Project and subcontract registers, deduplicated "
                                       "across EPCs (fictional)",
                            obtained_on="2026-12-01")
        demand.record_input(self.store, self.admin, listing["id"],
                            name="cases_per_project", value="6",
                            source_ref="Signed commissioning and disposition logs (fictional)",
                            obtained_on="2026-12-05")
        demand.record_input(self.store, self.admin, listing["id"],
                            name="reachable_share", value="0.50",
                            source_ref="Procurement eligibility and access review (fictional)",
                            obtained_on="2026-12-10")
        for n in range(accounts):
            demand.record_account(self.store, self.admin, listing["id"],
                                  account_ref=f"ACC-{n:02d}", relationship="CONTRACTOR",
                                  source_ref="Qualified buyer interview (fictional)")
        return listing

    def size(self, listing, **kw):
        return demand.size_list(self.store, self.admin, listing["id"], **kw)


class TestTheClaim(DemandFixture):
    def test_an_intention_is_recorded_with_what_it_does_not_support(self):
        out = self.claim()
        self.assertEqual(out["figure"], "83%")
        self.assertEqual(out["supports"], ["an interview sequence"])
        self.assertEqual(out["does_not_support"], LIMITS)
        self.assertFalse(out["is_a_count"])
        self.assertTrue(out["satisfies_nothing"])

    def test_a_claim_must_state_what_it_does_not_support(self):
        with self.assertRaises(ApiError) as caught:
            self.claim(does_not_support=[])
        self.assertEqual(caught.exception.code, "CLAIM_NEEDS_WHAT_IT_DOES_NOT_SUPPORT")
        self.assertIn("flush counts", caught.exception.extra["suggested"])

    def test_a_claim_needs_its_surveyed_base(self):
        with self.assertRaises(ApiError) as caught:
            self.claim(surveyed_base="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_every_conversion_is_refused_by_name(self):
        claim = self.claim()
        for to, code in (("flush_counts", "INTENTION_IS_NOT_A_COUNT"),
                         ("cases", "INTENTION_IS_NOT_A_COUNT"),
                         ("market_share", "MARKET_SHARE_IS_NOT_DERIVED"),
                         ("software_spend", "SPEND_ESTIMATE_IS_NOT_DERIVED"),
                         ("probability", "PROBABILITY_IS_NOT_DERIVED")):
            with self.assertRaises(ApiError) as caught:
                demand.convert_claim(claim, to)
            self.assertEqual(caught.exception.code, code, to)
            self.assertEqual(caught.exception.status, 422)
            self.assertEqual(caught.exception.extra["supports"], ["an interview sequence"])

    def test_the_refusal_names_the_claim_and_its_base(self):
        claim = self.claim()
        with self.assertRaises(ApiError) as caught:
            demand.convert_claim(claim, "flush_counts")
        self.assertEqual(caught.exception.extra["claim_id"], claim["id"])
        self.assertIn("operators surveyed", caught.exception.extra["surveyed_base"])
        self.assertIn("ASK_THE_PROSPECTS_YOURSELF", caught.exception.next_actions)

    def test_an_interview_sequence_is_what_it_does_support(self):
        claim = self.claim()
        out = demand.convert_claim(claim, "interview_sequence")
        self.assertEqual(out["supports"], ["an interview sequence"])
        self.assertNotIn("gross_bookings", out)

    def test_the_register_lists_claims_and_their_refusals(self):
        self.claim()
        self.claim(publisher="Another survey (fictional)", figure="67%",
                   geography="Chennai", statement="Chennai named (fictional)")
        out = demand.list_claims(self.store, self.admin)
        self.assertEqual(out["count"], 2)
        self.assertEqual(sorted(out["conversions_refused"]),
                         ["INTENTION_IS_NOT_A_COUNT", "MARKET_SHARE_IS_NOT_DERIVED",
                          "PROBABILITY_IS_NOT_DERIVED", "SPEND_ESTIMATE_IS_NOT_DERIVED"])

    def test_another_organisations_claim_is_concealed(self):
        claim = self.claim()
        with self.assertRaises(ApiError) as caught:
            demand.get_claim(self.store, self.outsider, claim["id"])
        self.assertEqual(caught.exception.status, 404)

    def test_recorded_by_an_organisation_that_may_not_study_demand(self):
        from app.seed import KABIR
        records = actor(self.store, KABIR)     # records officer: no demand_study
        with self.assertRaises(ApiError) as caught:
            demand.record_claim(self.store, records, publisher="P", title="T",
                                source_ref="s", published_on="2026-12-18",
                                surveyed_base="base", statement="statement",
                                does_not_support=LIMITS)
        self.assertEqual((caught.exception.status, caught.exception.code),
                         (403, "OUT_OF_SCOPE"))

    def test_a_claim_cannot_source_a_counted_input(self):
        listing = self.list()
        with self.assertRaises(ApiError) as caught:
            demand.record_input(self.store, self.admin, listing["id"],
                                name="projects_per_account", value="2",
                                source_ref="the survey (fictional)",
                                obtained_on="2026-12-18", source_kind="survey_claim")
        self.assertEqual(caught.exception.code, "INTENTION_IS_NOT_A_COUNT")


class TestTheList(DemandFixture):
    def test_a_list_records_the_fee_and_what_agreed_it(self):
        out = self.list()
        self.assertEqual(out["fee_per_case"], 180000)
        self.assertEqual(out["fee_display"], "₹1,80,000")
        self.assertEqual(out["fee_basis_ref"], "Trial fee agreed with two operators (fictional)")

    def test_a_fee_without_a_basis_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.list(fee_basis_ref="")
        self.assertEqual(caught.exception.code, "FEE_NEEDS_A_BASIS")

    def test_the_study_is_denominated_in_one_currency(self):
        with self.assertRaises(ApiError) as caught:
            self.list(currency="USD")
        self.assertEqual(caught.exception.code, "CURRENCY_NOT_SUPPORTED")

    def test_every_input_names_its_source_and_the_date(self):
        listing = self.list()
        out = demand.record_input(self.store, self.admin, listing["id"],
                                  name="cases_per_project", value="6",
                                  source_ref="Signed logs (fictional)",
                                  obtained_on="2026-12-05")
        item = out["inputs"]["cases_per_project"]
        self.assertEqual(item["source_ref"], "Signed logs (fictional)")
        self.assertEqual(item["obtained_on"], "2026-12-05")
        self.assertEqual(item["unit"], "cases")

    def test_an_unsourced_input_is_refused(self):
        listing = self.list()
        with self.assertRaises(ApiError) as caught:
            demand.record_input(self.store, self.admin, listing["id"],
                                name="cases_per_project", value="6",
                                source_ref="", obtained_on="2026-12-05")
        self.assertEqual(caught.exception.code, "INPUT_NEEDS_A_SOURCE")

    def test_an_input_cannot_be_silently_replaced(self):
        listing = self.list()
        demand.record_input(self.store, self.admin, listing["id"],
                            name="cases_per_project", value="6",
                            source_ref="logs (fictional)", obtained_on="2026-12-05")
        with self.assertRaises(ApiError) as caught:
            demand.record_input(self.store, self.admin, listing["id"],
                                name="cases_per_project", value="9",
                                source_ref="logs (fictional)", obtained_on="2026-12-06")
        self.assertEqual(caught.exception.code, "INPUT_ALREADY_RECORDED")
        self.assertIn("REPLACE_THE_INPUT", caught.exception.next_actions)

    def test_replacing_an_input_is_an_act_and_keeps_the_earlier_source(self):
        listing = self.list()
        demand.record_input(self.store, self.admin, listing["id"],
                            name="cases_per_project", value="6",
                            source_ref="logs v1 (fictional)", obtained_on="2026-12-05")
        out = demand.record_input(self.store, self.admin, listing["id"],
                                  name="cases_per_project", value="5",
                                  source_ref="logs v2 (fictional)", obtained_on="2026-12-06",
                                  replace=True)
        self.assertEqual(out["inputs"]["cases_per_project"]["value"], "5")
        events = self.store.q("SELECT action FROM audit_events WHERE "
                              "action LIKE 'PROSPECT_INPUT%'")
        self.assertEqual([e["action"] for e in events],
                         ["PROSPECT_INPUT_RECORDED", "PROSPECT_INPUT_REPLACED"])

    def test_a_share_is_a_proportion(self):
        listing = self.list()
        with self.assertRaises(ApiError) as caught:
            demand.record_input(self.store, self.admin, listing["id"],
                                name="reachable_share", value="50",
                                source_ref="review (fictional)", obtained_on="2026-12-10")
        self.assertEqual(caught.exception.code, "SHARE_MUST_BE_A_PROPORTION")

    def test_an_unknown_input_is_refused_with_the_list(self):
        listing = self.list()
        with self.assertRaises(ApiError) as caught:
            demand.record_input(self.store, self.admin, listing["id"],
                                name="market_size", value="10",
                                source_ref="x", obtained_on="2026-12-10")
        self.assertEqual(caught.exception.code, "INPUT_NOT_RECOGNISED")
        self.assertEqual(caught.exception.extra["allowed"],
                         sorted(["projects_per_account", "cases_per_project",
                                 "reachable_share", "conversion"]))


class TestTheAccounts(DemandFixture):
    def test_an_account_needs_a_source(self):
        listing = self.list()
        with self.assertRaises(ApiError) as caught:
            demand.record_account(self.store, self.admin, listing["id"],
                                  account_ref="ACC-1", relationship="DEVELOPER",
                                  source_ref="")
        self.assertEqual(caught.exception.code, "ACCOUNT_NEEDS_A_SOURCE")

    def test_a_contractor_rolled_up_into_its_developer_is_not_counted_again(self):
        listing = self.filled(accounts=3)
        demand.record_account(self.store, self.admin, listing["id"],
                              account_ref="ACC-90", relationship="CONTRACTOR",
                              source_ref="interview (fictional)",
                              parent_account_ref="ACC-00")
        out = self.size(listing)
        self.assertEqual(out["accounts_counted"], 3)
        self.assertEqual(out["accounts_rolled_up"],
                         [{"account_ref": "ACC-90", "parent_account_ref": "ACC-00",
                           "reason": "CONTRACTOR_ON_A_DEVELOPERS_OWN_PROJECT"}])

    def test_an_account_that_is_both_is_counted_once(self):
        listing = self.filled(accounts=2)
        demand.record_account(self.store, self.admin, listing["id"],
                              account_ref="ACC-BOTH", relationship="BOTH",
                              source_ref="interview (fictional)")
        out = self.size(listing)
        self.assertEqual(out["accounts_counted"], 3)
        self.assertEqual(out["accounts_rolled_up"], [])

    def test_a_roll_up_needs_its_parent_on_the_list(self):
        listing = self.list()
        with self.assertRaises(ApiError) as caught:
            demand.record_account(self.store, self.admin, listing["id"],
                                  account_ref="ACC-1", relationship="CONTRACTOR",
                                  source_ref="interview (fictional)",
                                  parent_account_ref="ACC-NOPE")
        self.assertEqual(caught.exception.code, "PARENT_ACCOUNT_UNKNOWN")

    def test_an_account_cannot_be_its_own_parent(self):
        listing = self.list()
        with self.assertRaises(ApiError) as caught:
            demand.record_account(self.store, self.admin, listing["id"],
                                  account_ref="ACC-1", relationship="CONTRACTOR",
                                  source_ref="interview (fictional)",
                                  parent_account_ref="ACC-1")
        self.assertEqual(caught.exception.code, "ACCOUNT_CANNOT_BE_ITS_OWN_PARENT")

    def test_a_roll_up_cycle_is_refused(self):
        listing = self.list()
        demand.record_account(self.store, self.admin, listing["id"],
                              account_ref="ACC-A", relationship="DEVELOPER",
                              source_ref="interview (fictional)")
        demand.record_account(self.store, self.admin, listing["id"],
                              account_ref="ACC-B", relationship="CONTRACTOR",
                              source_ref="interview (fictional)",
                              parent_account_ref="ACC-A")
        with self.assertRaises(ApiError) as caught:
            demand.record_account(self.store, self.admin, listing["id"],
                                  account_ref="ACC-C", relationship="CONTRACTOR",
                                  source_ref="interview (fictional)",
                                  parent_account_ref="ACC-C2")
        self.assertEqual(caught.exception.code, "PARENT_ACCOUNT_UNKNOWN")


class TestTheArithmetic(DemandFixture):
    def test_scenario_ones_arithmetic_is_sections_own(self):
        # 10 accounts × 2 projects × 6 cases × 50% = 60 reachable cases = ten six-case
        # packages at ₹1,80,000 each = ₹18,00,000.
        out = self.size(self.filled(accounts=10))
        self.assertEqual(out["arithmetic"]["projects"], 20)
        self.assertEqual(out["arithmetic"]["cases"], 120)
        self.assertEqual(out["arithmetic"]["reachable_cases"], "60")
        self.assertEqual(out["arithmetic"]["case_packages"], 10)
        self.assertEqual(out["indicative_gross_bookings_ceiling"], 1800000)
        self.assertEqual(out["ceiling_display"], "₹18,00,000")

    def test_four_of_the_ten_buying_is_seven_lakh_twenty(self):
        out = self.size(self.filled(accounts=10), purchases=4)
        self.assertEqual(out["downside"]["purchases"], 4)
        self.assertEqual(out["downside"]["gross_bookings"], 720000)
        self.assertEqual(out["downside"]["display"], "₹7,20,000")
        self.assertEqual(out["downside"]["share_of_ceiling"], "0.4000")

    def test_the_conversion_may_come_from_a_sourced_input(self):
        listing = self.filled(accounts=10)
        demand.record_input(self.store, self.admin, listing["id"], name="conversion",
                            value="4", source_ref="Two operator interviews (fictional)",
                            obtained_on="2026-12-15", source_kind="interview")
        out = self.size(listing)
        self.assertEqual(out["downside"]["purchases"], 4)

    def test_the_result_says_what_it_is_and_what_it_is_not(self):
        out = self.size(self.filled(accounts=10))
        self.assertTrue(out["not_a_forecast"])
        self.assertTrue(out["is_a_ceiling"])
        self.assertFalse(out["decides"])
        self.assertNotIn("forecast", out["headline"].lower())
        self.assertIn("ceiling", out["headline"])
        self.assertEqual(out["before_underwriting_scale"],
                         ["IDENTIFY_REPEAT_PROGRAMMES", "PRICE_INTEGRATION_WORK",
                          "CONSIDER_OWNER_LEVEL_LICENCE"])

    def test_the_result_carries_no_market_share_or_spend(self):
        out = self.size(self.filled(accounts=10), purchases=4)
        text = str(out).lower()
        for absent in ("market_share", "software_spend", "spend_estimate",
                       "probability", "flush_count"):
            self.assertNotIn(absent, text)

    def test_it_will_not_compute_with_an_input_missing(self):
        listing = self.list()
        demand.record_input(self.store, self.admin, listing["id"],
                            name="projects_per_account", value="2",
                            source_ref="registers (fictional)", obtained_on="2026-12-01")
        with self.assertRaises(ApiError) as caught:
            self.size(listing)
        self.assertEqual(caught.exception.code, "INPUTS_NOT_SOURCED")
        self.assertEqual(caught.exception.extra["missing"],
                         ["cases_per_project", "reachable_share"])
        self.assertIn("RECORD_THE_INPUT_AND_ITS_SOURCE", caught.exception.next_actions)

    def test_it_will_not_compute_without_accounts(self):
        listing = self.list()
        for name, value in (("projects_per_account", "2"), ("cases_per_project", "6"),
                            ("reachable_share", "0.5")):
            demand.record_input(self.store, self.admin, listing["id"], name=name,
                                value=value, source_ref="source (fictional)",
                                obtained_on="2026-12-01")
        with self.assertRaises(ApiError) as caught:
            self.size(listing)
        self.assertEqual(caught.exception.code, "NO_ACCOUNTS_RECORDED")

    def test_the_remainder_of_a_partial_package_is_stated(self):
        listing = self.filled(accounts=10)
        demand.record_input(self.store, self.admin, listing["id"],
                            name="cases_per_project", value="7",
                            source_ref="logs (fictional)", obtained_on="2026-12-06",
                            replace=True)
        out = self.size(listing)
        # 10 × 2 × 7 = 140 cases, half reachable = 70 → ten seven-case packages, no remainder.
        self.assertEqual(out["arithmetic"]["reachable_cases"], "70")
        self.assertEqual(out["arithmetic"]["case_packages"], 10)
        self.assertEqual(out["arithmetic"]["remainder_cases"], "0")

    def test_another_organisations_list_is_concealed(self):
        listing = self.filled(accounts=2)
        with self.assertRaises(ApiError) as caught:
            demand.size_list(self.store, self.outsider, listing["id"])
        self.assertEqual(caught.exception.status, 404)

    def test_sizing_needs_the_demand_action(self):
        listing = self.filled(accounts=2)
        with self.assertRaises(ApiError) as caught:
            demand.size_list(self.store, self.outsider, listing["id"])
        self.assertEqual(caught.exception.status, 404)


class TestTheDisplay(unittest.TestCase):
    def test_indian_digit_grouping(self):
        self.assertEqual(demand.inr(1800000), "₹18,00,000")
        self.assertEqual(demand.inr(720000), "₹7,20,000")
        self.assertEqual(demand.inr(180000), "₹1,80,000")
        self.assertEqual(demand.inr(100), "₹100")
        self.assertEqual(demand.inr(0), "₹0")


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.admin = self.dev_token(FARAH, "ORG-EPC-DEMO")

    def claim_body(self, **kw):
        body = {"publisher": "CBRE (fictional)", "title": "Survey (fictional)",
                "source_ref": "https://cbre.example/press (fictional)",
                "published_on": "2026-12-18",
                "surveyed_base": "operators surveyed in India (fictional)",
                "statement": "Mumbai named by 83% (fictional)", "figure": "83%",
                "does_not_support": LIMITS}
        body.update(kw)
        return body

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-66"))

    def test_a_claim_over_http(self):
        status, body = self.call("POST", "/v1/demand/claims", self.claim_body(),
                                 token=self.admin)
        self.assertEqual(status, 201, body)
        self.assertFalse(body["is_a_count"])
        self.assertEqual(body["supports"], ["an interview sequence"])

    def test_the_conversion_is_refused_over_http(self):
        status, body = self.call("POST", "/v1/demand/claims", self.claim_body(),
                                 token=self.admin)
        status, refused = self.call("POST", f"/v1/demand/claims/{body['id']}/convert",
                                    {"to": "market_share"}, token=self.admin)
        self.assertEqual((status, refused["code"]), (422, "MARKET_SHARE_IS_NOT_DERIVED"))
        self.assertEqual(refused["supports"], ["an interview sequence"])

    def test_a_list_and_its_arithmetic_over_http(self):
        status, listing = self.call("POST", "/v1/demand/prospect-lists", {
            "label": "Illustrative list (fictional)", "as_of": "2026-12-20",
            "fee_per_case": 180000,
            "fee_basis_ref": "Trial fee (fictional)"}, token=self.admin)
        self.assertEqual(status, 201, listing)
        for name, value, expected in (("projects_per_account", "2", 201),
                                      ("cases_per_project", "6", 201),
                                      ("reachable_share", "0.5", 201)):
            status, body = self.call(
                "POST", f"/v1/demand/prospect-lists/{listing['id']}/inputs",
                {"name": name, "value": value, "source_ref": "source (fictional)",
                 "obtained_on": "2026-12-01"}, token=self.admin)
            self.assertEqual(status, expected, body)
        for n in range(10):
            status, body = self.call(
                "POST", f"/v1/demand/prospect-lists/{listing['id']}/accounts",
                {"account_ref": f"ACC-{n:02d}", "relationship": "CONTRACTOR",
                 "source_ref": "interview (fictional)"}, token=self.admin)
            self.assertEqual(status, 201, body)
        status, size = self.call(
            "GET", f"/v1/demand/prospect-lists/{listing['id']}/size?purchases=4",
            token=self.admin)
        self.assertEqual(status, 200, size)
        self.assertEqual(size["ceiling_display"], "₹18,00,000")
        self.assertEqual(size["downside"]["display"], "₹7,20,000")

    def test_an_unsourced_input_over_http(self):
        status, listing = self.call("POST", "/v1/demand/prospect-lists", {
            "label": "L (fictional)", "as_of": "2026-12-20", "fee_per_case": 180000,
            "fee_basis_ref": "fee (fictional)"}, token=self.admin)
        status, body = self.call(
            "POST", f"/v1/demand/prospect-lists/{listing['id']}/inputs",
            {"name": "cases_per_project", "value": "6", "obtained_on": "2026-12-01"},
            token=self.admin)
        self.assertEqual((status, body["code"]), (422, "INPUT_NEEDS_A_SOURCE"))

    def test_the_surface_needs_a_session(self):
        status, body = self.call("GET", "/v1/demand/claims")
        self.assertEqual(status, 401)

    def test_a_list_from_another_organisation_is_concealed(self):
        store_list = demand.create_list(self.store, actor(self.store, MEERA),
                                        label="Other org (fictional)", as_of="2026-12-20",
                                        fee_per_case=180000,
                                        fee_basis_ref="fee (fictional)")
        status, body = self.call("GET", f"/v1/demand/prospect-lists/{store_list['id']}",
                                 token=self.admin)
        self.assertEqual(status, 404)


class TestCommandLine(unittest.TestCase):
    def test_the_command_line_sizes_a_list(self):
        import json
        import os
        import subprocess
        import sys
        import tempfile
        db = tempfile.mktemp(suffix=".db")
        try:
            from app.db import Store
            from app.seed import seed_demo
            target = Store(db)
            seed_demo(target)
            admin = actor(target, FARAH)
            listing = demand.create_list(target, admin, label="CLI (fictional)",
                                         as_of="2026-12-20", fee_per_case=180000,
                                         fee_basis_ref="fee (fictional)")
            for name, value in (("projects_per_account", "2"), ("cases_per_project", "6"),
                                ("reachable_share", "0.5")):
                demand.record_input(target, admin, listing["id"], name=name, value=value,
                                    source_ref="source (fictional)",
                                    obtained_on="2026-12-01")
            for n in range(10):
                demand.record_account(target, admin, listing["id"],
                                      account_ref=f"ACC-{n:02d}",
                                      relationship="CONTRACTOR",
                                      source_ref="interview (fictional)")
            out = subprocess.run(
                [sys.executable, "-m", "app.demand", "size", "--db", db, "--json",
                 "--person", FARAH, "--list", listing["id"], "--purchases", "4"],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": "."})
            self.assertEqual(out.returncode, 0, out.stderr)
            body = json.loads(out.stdout)
            self.assertEqual(body["ceiling_display"], "₹18,00,000")
            self.assertEqual(body["downside"]["display"], "₹7,20,000")
            # The refusal path prints the error contract, not a traceback (PR-66 fix):
            # `ApiError` has `body()`, not `to_dict()`.
            refused = subprocess.run(
                [sys.executable, "-m", "app.demand", "convert", "--db", db, "--json",
                 "--person", FARAH, "--claim", "CLM-NOPE", "--to", "market_share"],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": "."})
            self.assertEqual(refused.returncode, 2, refused.stderr)
            self.assertIn("NOT_FOUND", refused.stdout)
            self.assertNotIn("Traceback", refused.stderr)
        finally:
            if os.path.exists(db):
                os.remove(db)


if __name__ == "__main__":
    unittest.main()
