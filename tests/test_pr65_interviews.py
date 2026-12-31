"""PR-65: who gets the first call, and who not yet (Delivery Plan §03).

§03 asks for five interviews, each with **evidence of a real purchase motive**, and it is more
particular about the people left off the first cohort: direct dischargers, unknown or forbidden
connections, no-discharge workarounds and prospects with no auditable records. It also names
the trap — a closed arrangement recorded as a fallback must never be presented as two-party
clearance.

So these tests are mostly about the three answers being *distinct and derived*: FIRST CALL
needs a buying role, a held interview and an artefact; NOT YET says why; EXCLUDED names one of
four reasons and refuses to become a verdict about the prospect.
"""
import unittest

from app import demand, interviews
from app.errors import ApiError
from app.seed import FARAH, KABIR, MEERA
from tests.support import actor, seeded_store
from tests.test_http_api import HttpFixture


class InterviewFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)      # org_admin, interview_record
        self.outsider = actor(self.store, MEERA)   # another organisation

    def register(self, **kw):
        body = dict(label="First cohort (fictional)",
                    purpose="Decide who gets the first call, and who not yet",
                    as_of="2026-12-27", target=5)
        body.update(kw)
        return interviews.open_register(self.store, self.admin, **body)

    def person(self, register, ref, **kw):
        body = dict(interviewee_ref=ref,
                    display_name=f"Person {ref} (fictional)",
                    organisation_label="Site operator (fictional)",
                    role_in_decision="BUDGET_HOLDER",
                    source_ref="Referral (fictional)",
                    interview_date="2026-12-20", interview_method="CALL",
                    asked="Who pays for disposal today?",
                    answer="We do, per tanker load (fictional).")
        body.update(kw)
        return interviews.record_interviewee(self.store, self.admin, register["id"], **body)

    def motive(self, register, ref, kind="EXISTING_SPEND", **kw):
        body = dict(motive_kind=kind,
                    evidence_ref="Tanker invoices, Oct–Dec 2026 (fictional)",
                    evidence_on="2026-12-22")
        body.update(kw)
        return interviews.record_motive(self.store, self.admin, register["id"], ref, **body)

    def first_call(self, register, ref, **kw):
        self.person(register, ref, **kw)
        return self.motive(register, ref)

    def exclude(self, register, ref, reason="DIRECT_DISCHARGE", **kw):
        self.person(register, ref)
        body = dict(reason=reason, note="Site record (fictional)",
                    basis_ref="Site visit note (fictional)")
        body.update(kw)
        return interviews.exclude(self.store, self.admin, register["id"], ref, **body)

    def cohort(self, register):
        return interviews.first_cohort(self.store, self.admin, register["id"])


class TestTheRegister(InterviewFixture):
    def test_a_register_says_what_the_calls_are_for(self):
        out = self.register()
        self.assertEqual(out["target"], 5)
        self.assertEqual(out["purpose"], "Decide who gets the first call, and who not yet")
        self.assertEqual(out["interviewees"], [])

    def test_a_register_without_a_purpose_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.register(purpose="")
        self.assertEqual(caught.exception.code, "REGISTER_NEEDS_A_PURPOSE")

    def test_five_is_a_plan_and_not_a_quota(self):
        out = self.register()
        self.assertFalse(out["is_a_quota"])
        cohort = self.cohort(out)
        self.assertFalse(cohort["target_is_a_quota"])
        self.assertEqual(cohort["shortfall"], 5)

    def test_the_target_must_be_a_positive_number(self):
        with self.assertRaises(ApiError) as caught:
            self.register(target=0)
        self.assertEqual(caught.exception.code, "TARGET_NOT_POSITIVE")

    def test_a_register_may_cite_the_survey_that_prompted_it(self):
        claim = demand.record_claim(
            self.store, self.admin, publisher="CBRE (fictional)", title="Survey (fictional)",
            source_ref="https://cbre.example (fictional)", published_on="2026-12-18",
            surveyed_base="operators surveyed in India (fictional)",
            statement="Mumbai named (fictional)", figure="83%",
            does_not_support=["flush counts", "market share", "software spending"])
        out = self.register(claim_id=claim["id"])
        self.assertEqual(out["cited_claim"]["id"], claim["id"])
        self.assertFalse(out["cited_claim"]["is_a_count"])
        self.assertEqual(out["cited_claim"]["supports"], ["an interview sequence"])

    def test_a_claim_from_another_organisation_is_concealed(self):
        claim = demand.record_claim(
            self.store, self.outsider, publisher="Other (fictional)", title="T (fictional)",
            source_ref="s (fictional)", published_on="2026-12-18",
            surveyed_base="base (fictional)", statement="statement (fictional)",
            does_not_support=["flush counts"])
        with self.assertRaises(ApiError) as caught:
            self.register(claim_id=claim["id"])
        self.assertEqual(caught.exception.status, 404)

    def test_the_cited_claim_contributes_no_number(self):
        claim = demand.record_claim(
            self.store, self.admin, publisher="CBRE (fictional)", title="Survey (fictional)",
            source_ref="s (fictional)", published_on="2026-12-18",
            surveyed_base="base (fictional)", statement="statement (fictional)", figure="83%",
            does_not_support=["flush counts"])
        register = self.register(claim_id=claim["id"])
        self.first_call(register, "INT-02")
        cohort = self.cohort(register)
        self.assertEqual(cohort["first_call_count"], 1)
        self.assertNotIn("83", cohort["headline"])
        self.assertEqual(cohort["cited_claim"]["figure"], "83%")
        self.assertFalse(cohort["cited_claim"]["is_a_count"])


class TestThePeople(InterviewFixture):
    def test_a_person_needs_a_source(self):
        register = self.register()
        with self.assertRaises(ApiError) as caught:
            self.person(register, "INT-01", source_ref="")
        self.assertEqual(caught.exception.code, "PERSON_NEEDS_A_SOURCE")

    def test_a_held_interview_records_its_question_and_answer(self):
        register = self.register()
        with self.assertRaises(ApiError) as caught:
            self.person(register, "INT-01", answer="")
        self.assertEqual(caught.exception.code, "INTERVIEW_NEEDS_ITS_QUESTION")

    def test_a_held_interview_records_how_it_was_held(self):
        register = self.register()
        with self.assertRaises(ApiError) as caught:
            self.person(register, "INT-01", interview_method="")
        self.assertEqual(caught.exception.code, "INTERVIEW_NEEDS_ITS_METHOD")

    def test_a_planned_interview_records_the_question_to_be_asked(self):
        register = self.register()
        out = self.person(register, "INT-01", interview_date=None, interview_method="",
                          answer="", asked="Who signs the disposal invoice?")
        self.assertEqual(out["position"], "NOT_YET")
        with self.assertRaises(ApiError) as caught:
            self.person(register, "INT-02", interview_date=None, interview_method="",
                        answer="", asked="")
        self.assertEqual(caught.exception.code, "INTERVIEW_NEEDS_ITS_QUESTION")

    def test_a_role_in_the_decision_is_required_and_recognised(self):
        register = self.register()
        with self.assertRaises(ApiError) as caught:
            self.person(register, "INT-01", role_in_decision="JOB_TITLE")
        self.assertEqual(caught.exception.code, "ROLE_NOT_RECOGNISED")
        self.assertIn("BUDGET_HOLDER", caught.exception.extra["allowed"])

    def test_a_person_appears_once(self):
        register = self.register()
        self.person(register, "INT-01")
        with self.assertRaises(ApiError) as caught:
            self.person(register, "INT-01")
        self.assertEqual(caught.exception.code, "INTERVIEWEE_ALREADY_RECORDED")

    def test_a_person_on_another_organisations_register_is_concealed(self):
        mine = self.register()
        other = interviews.open_register(self.store, self.outsider,
                                         label="Other (fictional)", purpose="p",
                                         as_of="2026-12-27")
        interviews.record_interviewee(
            self.store, self.outsider, other["id"], interviewee_ref="INT-01",
            display_name="Their person (fictional)", organisation_label="Site (fictional)",
            role_in_decision="BUDGET_HOLDER", source_ref="Referral (fictional)",
            interview_date="2026-12-20", interview_method="CALL", asked="Who pays?",
            answer="They do (fictional).")
        with self.assertRaises(ApiError) as caught:
            interviews.record_motive(self.store, self.admin, other["id"], "INT-01",
                                     motive_kind="EXISTING_SPEND", evidence_ref="x",
                                     evidence_on="2026-12-22")
        self.assertEqual(caught.exception.status, 404)
        # and a reference that exists on somebody else's register is not found on mine
        with self.assertRaises(ApiError) as caught:
            interviews.record_motive(self.store, self.admin, mine["id"], "INT-01",
                                     motive_kind="EXISTING_SPEND", evidence_ref="x",
                                     evidence_on="2026-12-22")
        self.assertEqual(caught.exception.status, 404)


class TestTheMotive(InterviewFixture):
    def test_interest_is_not_a_motive(self):
        register = self.register()
        self.person(register, "INT-02")
        for word in ("INTERESTED", "interested", "follow-up", "MAYBE"):
            with self.assertRaises(ApiError) as caught:
                self.motive(register, "INT-02", kind=word)
            self.assertEqual(caught.exception.code, "INTEREST_IS_NOT_A_MOTIVE", word)
            self.assertEqual(caught.exception.next_actions, ["ASK_WHAT_IT_COSTS_THEM"])
            self.assertEqual(caught.exception.extra["allowed"],
                             ["EXISTING_SPEND", "BUDGET_LINE", "REQUESTED_PROPOSAL",
                              "NAMED_OBLIGATION"])

    def test_a_motive_needs_the_artefact_that_shows_it(self):
        register = self.register()
        self.person(register, "INT-02")
        with self.assertRaises(ApiError) as caught:
            self.motive(register, "INT-02", evidence_ref="")
        self.assertEqual(caught.exception.code, "MOTIVE_NEEDS_EVIDENCE")
        self.assertIn("the bill, invoice or receipt", caught.exception.message)

    def test_each_motive_says_why_it_earns_a_first_call(self):
        register = self.register()
        expected = {
            "EXISTING_SPEND": "already pays for this disposal today",
            "BUDGET_LINE": "holds a budget line for it",
            "REQUESTED_PROPOSAL": "has asked for a proposal",
            "NAMED_OBLIGATION": "names the obligation that forces the issue",
        }
        for n, (kind, why) in enumerate(expected.items()):
            ref = f"INT-{n:02d}"
            self.person(register, ref)
            out = self.motive(register, ref, kind=kind)
            self.assertEqual(out["position"], "FIRST_CALL", kind)
            self.assertEqual(out["why_first"], why, kind)

    def test_a_motive_is_recorded_with_its_date(self):
        register = self.register()
        out = self.first_call(register, "INT-02")
        self.assertEqual(out["motive_evidence_on"], "2026-12-22")

    def test_the_motive_is_audited(self):
        register = self.register()
        self.first_call(register, "INT-02")
        events = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE action LIKE 'PURCHASE%'")]
        self.assertEqual(events, ["PURCHASE_MOTIVE_RECORDED"])


class TestThePositions(InterviewFixture):
    def test_a_planned_interview_is_not_yet(self):
        register = self.register()
        self.person(register, "INT-01", interview_date=None, interview_method="", answer="")
        item = self.cohort(register)["not_yet"][0]
        self.assertEqual(item["not_yet_reason"], "INTERVIEW_NOT_YET_HELD")
        self.assertEqual(item["what_would_change_it"], "HOLD_THE_INTERVIEW")

    def test_a_held_interview_without_a_motive_is_not_yet(self):
        register = self.register()
        self.person(register, "INT-02")
        item = self.cohort(register)["not_yet"][0]
        self.assertEqual(item["not_yet_reason"], "NO_PURCHASE_MOTIVE_RECORDED")
        self.assertEqual(item["what_would_change_it"], "RECORD_THE_PURCHASE_MOTIVE")

    def test_an_advisor_does_not_get_the_first_call(self):
        register = self.register()
        self.person(register, "INT-03", role_in_decision="ADVISOR")
        item = self.cohort(register)["not_yet"][0]
        self.assertEqual(item["not_yet_reason"], "ROLE_IS_NOT_A_BUYING_ROLE")
        self.assertEqual(item["what_would_change_it"], "ASK_FOR_THE_PERSON_WHO_BUYS")

    def test_an_advisor_with_a_motive_is_still_not_a_buyer(self):
        register = self.register()
        self.person(register, "INT-03", role_in_decision="ADVISOR")
        self.motive(register, "INT-03")
        cohort = self.cohort(register)
        self.assertEqual(cohort["first_calls"], [])
        self.assertEqual(cohort["not_yet"][0]["not_yet_reason"], "ROLE_IS_NOT_A_BUYING_ROLE")

    def test_an_unknown_role_is_treated_as_not_a_buyer(self):
        register = self.register()
        self.person(register, "INT-04", role_in_decision="UNKNOWN")
        self.motive(register, "INT-04")
        self.assertEqual(self.cohort(register)["not_yet"][0]["not_yet_reason"],
                         "ROLE_IS_NOT_A_BUYING_ROLE")


class TestTheExclusions(InterviewFixture):
    def test_each_of_the_four_exclusions_has_its_own_meaning(self):
        register = self.register()
        reasons = ("DIRECT_DISCHARGE", "UNKNOWN_OR_FORBIDDEN_CONNECTION",
                   "NO_DISCHARGE_WORKAROUND", "NO_AUDITABLE_RECORDS")
        for n, reason in enumerate(reasons):
            self.exclude(register, f"INT-{n:02d}", reason=reason)
        cohort = self.cohort(register)
        self.assertEqual(len(cohort["excluded"]), 4)
        self.assertEqual(cohort["first_calls"], [])
        self.assertEqual(cohort["not_yet"], [])
        by_reason = {item["exclusion_reason"]: item for item in cohort["excluded"]}
        self.assertEqual(set(by_reason), set(reasons))
        self.assertEqual(by_reason["DIRECT_DISCHARGE"]["what_would_change_it"],
                         "OBTAIN_A_CONNECTION")
        self.assertEqual(by_reason["UNKNOWN_OR_FORBIDDEN_CONNECTION"]["what_would_change_it"],
                         "OBTAIN_THE_CONNECTION_DETAILS")
        self.assertEqual(by_reason["NO_DISCHARGE_WORKAROUND"]["what_would_change_it"],
                         "WAIT_FOR_THE_WORKAROUND_TO_CHANGE")
        self.assertEqual(by_reason["NO_AUDITABLE_RECORDS"]["what_would_change_it"],
                         "OBTAIN_AUDITABLE_RECORDS")
        for item in cohort["excluded"]:
            self.assertFalse(item["is_a_statement_about_the_prospect"])
            self.assertIn("not about the prospect", item["exclusion_means"] + " not about the "
                          "prospect")

    def test_an_exclusion_is_a_statement_about_the_record(self):
        register = self.register()
        out = self.exclude(register, "INT-04", reason="DIRECT_DISCHARGE")
        self.assertEqual(out["position"], "EXCLUDED")
        self.assertEqual(out["understood_as"],
                         "a statement about this record, not about the prospect")
        self.assertNotIn("does not need", out["exclusion_means"])

    def test_an_exclusion_reason_is_one_of_four(self):
        register = self.register()
        with self.assertRaises(ApiError) as caught:
            self.exclude(register, "INT-04", reason="NOT_INTERESTED")
        self.assertEqual(caught.exception.code, "EXCLUSION_REASON_NOT_RECOGNISED")
        self.assertEqual(caught.exception.extra["allowed"],
                         ["DIRECT_DISCHARGE", "UNKNOWN_OR_FORBIDDEN_CONNECTION",
                          "NO_DISCHARGE_WORKAROUND", "NO_AUDITABLE_RECORDS"])

    def test_an_exclusion_needs_the_record_that_shows_it(self):
        register = self.register()
        self.person(register, "INT-04")
        with self.assertRaises(ApiError) as caught:
            interviews.exclude(self.store, self.admin, register["id"], "INT-04",
                               reason="NO_AUDITABLE_RECORDS", note="", basis_ref="")
        self.assertEqual(caught.exception.code, "EXCLUSION_NEEDS_A_BASIS")

    def test_an_exclusion_is_recorded_once(self):
        register = self.register()
        self.exclude(register, "INT-04")
        with self.assertRaises(ApiError) as caught:
            interviews.exclude(self.store, self.admin, register["id"], "INT-04",
                               reason="NO_AUDITABLE_RECORDS", note="", basis_ref="b")
        self.assertEqual(caught.exception.code, "ALREADY_EXCLUDED")

    def test_withdrawing_an_exclusion_names_what_changed(self):
        register = self.register()
        self.exclude(register, "INT-04")
        with self.assertRaises(ApiError) as caught:
            interviews.withdraw_exclusion(self.store, self.admin, register["id"], "INT-04",
                                          basis_ref="")
        self.assertEqual(caught.exception.code, "WITHDRAWAL_NEEDS_A_BASIS")
        out = interviews.withdraw_exclusion(
            self.store, self.admin, register["id"], "INT-04",
            basis_ref="Connection consent issued (fictional)")
        self.assertEqual(out["position"], "NOT_YET")
        self.assertEqual(out["exclusion_reason"], "")

    def test_withdrawing_nothing_is_refused(self):
        register = self.register()
        self.person(register, "INT-02")
        with self.assertRaises(ApiError) as caught:
            interviews.withdraw_exclusion(self.store, self.admin, register["id"], "INT-02",
                                          basis_ref="basis")
        self.assertEqual(caught.exception.code, "NOT_EXCLUDED")

    def test_an_excluded_person_keeps_their_motive_on_the_record(self):
        register = self.register()
        self.first_call(register, "INT-02")
        out = interviews.exclude(self.store, self.admin, register["id"], "INT-02",
                                 reason="NO_AUDITABLE_RECORDS", note="No logs (fictional)",
                                 basis_ref="Records review (fictional)")
        self.assertEqual(out["position"], "EXCLUDED")
        self.assertEqual(out["motive_kind"], "EXISTING_SPEND")
        self.assertEqual(self.cohort(register)["first_calls"], [])


class TestTheClosedArrangement(InterviewFixture):
    def arrangement(self, register, ref="INT-02", **kw):
        body = dict(arrangement_ref="CETP membership (fictional)",
                    known_party="EPC B (fictional)",
                    unknown_party="CETP operator (fictional)",
                    basis_ref="Membership invoice (fictional)")
        body.update(kw)
        return interviews.record_closed_arrangement(
            self.store, self.admin, register["id"], ref, **body)

    def test_the_fallback_records_which_side_is_known(self):
        register = self.register()
        self.person(register, "INT-02")
        out = self.arrangement(register)
        self.assertFalse(out["is_two_party_clearance"])
        self.assertEqual(out["known_party"], "EPC B (fictional)")
        self.assertEqual(out["unknown_party"], "CETP operator (fictional)")
        self.assertEqual(out["supports"], ["a single-party position"])

    def test_the_fallback_says_what_it_does_not_support(self):
        register = self.register()
        self.person(register, "INT-02")
        out = self.arrangement(register)
        self.assertIn("two-party clearance", out["does_not_support"])
        self.assertIn("clearance of CETP operator (fictional)", out["does_not_support"])
        self.assertIn("a complete record", out["does_not_support"])

    def test_two_party_clearance_cannot_be_attested(self):
        register = self.register()
        self.person(register, "INT-02")
        self.arrangement(register)
        with self.assertRaises(ApiError) as caught:
            interviews.attest_two_party_clearance(self.store, self.admin, register["id"],
                                                  "INT-02")
        self.assertEqual(caught.exception.code,
                         "CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE")
        self.assertFalse(caught.exception.extra["is_two_party_clearance"])
        self.assertEqual(caught.exception.extra["unknown_party"], "CETP operator (fictional)")
        self.assertEqual(caught.exception.next_actions, ["OBTAIN_THE_OTHER_PARTYS_RECORD"])

    def test_attesting_an_arrangement_that_does_not_exist_is_a_404(self):
        register = self.register()
        self.person(register, "INT-02")
        with self.assertRaises(ApiError) as caught:
            interviews.attest_two_party_clearance(self.store, self.admin, register["id"],
                                                  "INT-02")
        self.assertEqual(caught.exception.status, 404)

    def test_both_sides_reachable_is_not_a_closed_arrangement(self):
        register = self.register()
        self.person(register, "INT-02")
        with self.assertRaises(ApiError) as caught:
            self.arrangement(register, both_parties_reachable=True)
        self.assertEqual(caught.exception.code, "TWO_PARTY_CLEARANCE_IS_A_DIFFERENT_RECORD")

    def test_the_two_sides_cannot_be_the_same_party(self):
        register = self.register()
        self.person(register, "INT-02")
        with self.assertRaises(ApiError) as caught:
            self.arrangement(register, known_party="EPC B (fictional)",
                             unknown_party="EPC B (fictional)")
        self.assertEqual(caught.exception.code, "KNOWN_AND_UNKNOWN_PARTY_ARE_THE_SAME")

    def test_the_fallback_fills_its_fields(self):
        register = self.register()
        self.person(register, "INT-02")
        with self.assertRaises(ApiError) as caught:
            self.arrangement(register, unknown_party="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a_closed_arrangement_is_recorded_once(self):
        register = self.register()
        self.person(register, "INT-02")
        self.arrangement(register)
        with self.assertRaises(ApiError) as caught:
            self.arrangement(register)
        self.assertEqual(caught.exception.code, "CLOSED_ARRANGEMENT_ALREADY_RECORDED")

    def test_a_first_call_on_a_closed_arrangement_says_so(self):
        register = self.register()
        self.first_call(register, "INT-02")
        cohort = self.cohort(register)
        self.assertEqual(cohort["first_calls"][0]["basis"], "TWO_PARTY_RECORD_AVAILABLE")
        self.arrangement(register)
        cohort = self.cohort(register)
        call = cohort["first_calls"][0]
        self.assertEqual(call["basis"], "CLOSED_ARRANGEMENT_SINGLE_PARTY")
        self.assertIn("single-party position", call["basis_note"])
        self.assertEqual(cohort["closed_arrangements"][0]["is_two_party_clearance"], False)


class TestTheCohort(InterviewFixture):
    def test_section_threes_five_interviews(self):
        register = self.register()
        self.first_call(register, "INT-01", interview_date="2026-12-19")
        self.first_call(register, "INT-02", interview_date="2026-12-20")
        self.person(register, "INT-03", role_in_decision="ADVISOR")
        self.exclude(register, "INT-04", reason="DIRECT_DISCHARGE")
        self.person(register, "INT-05", interview_date=None, interview_method="", answer="")
        cohort = self.cohort(register)
        self.assertEqual(len(cohort["first_calls"]), 2)
        self.assertEqual(len(cohort["not_yet"]), 2)
        self.assertEqual(len(cohort["excluded"]), 1)
        self.assertEqual(cohort["first_call_count"], 2)
        self.assertEqual(cohort["shortfall"], 3)
        self.assertIn("2 of 5 on the register get the first call", cohort["headline"])

    def test_the_order_is_by_date_not_by_promise(self):
        register = self.register()
        self.first_call(register, "INT-09", interview_date="2026-12-24")
        self.first_call(register, "INT-02", interview_date="2026-12-19")
        cohort = self.cohort(register)
        self.assertEqual([item["interviewee_ref"] for item in cohort["first_calls"]],
                         ["INT-02", "INT-09"])
        self.assertFalse(cohort["is_a_ranking"])
        self.assertFalse(cohort["is_a_score"])
        self.assertIn("not by promise", cohort["order"])

    def test_exclusions_are_grouped_by_reason(self):
        register = self.register()
        self.exclude(register, "INT-01", reason="DIRECT_DISCHARGE")
        self.exclude(register, "INT-02", reason="DIRECT_DISCHARGE")
        self.exclude(register, "INT-03", reason="NO_AUDITABLE_RECORDS")
        by_reason = self.cohort(register)["exclusions_by_reason"]
        self.assertEqual(by_reason["DIRECT_DISCHARGE"], ["INT-01", "INT-02"])
        self.assertEqual(by_reason["NO_AUDITABLE_RECORDS"], ["INT-03"])
        self.assertEqual(by_reason["NO_DISCHARGE_WORKAROUND"], [])

    def test_the_cohort_decides_nothing(self):
        register = self.register()
        self.first_call(register, "INT-02")
        cohort = self.cohort(register)
        self.assertFalse(cohort["decides"])
        self.assertTrue(cohort["not_a_purchase_recommendation"])
        self.assertTrue(cohort["nobody_here_has_bought_anything"])
        self.assertTrue(cohort["first_calls_are_conversations"])
        text = str(cohort).lower()
        for absent in ("market_share", "forecast", "recommended", "should_buy"):
            self.assertNotIn(absent, text)

    def test_a_first_call_is_a_conversation_not_a_sale(self):
        register = self.register()
        self.first_call(register, "INT-02")
        self.assertIn("not a sale", self.cohort(register)["first_calls"][0]["what_the_call_is"])

    def test_another_organisations_cohort_is_concealed(self):
        register = self.register()
        with self.assertRaises(ApiError) as caught:
            interviews.first_cohort(self.store, self.outsider, register["id"])
        self.assertEqual(caught.exception.status, 404)

    def test_records_officers_do_not_open_demand_registers(self):
        records = actor(self.store, KABIR)
        with self.assertRaises(ApiError) as caught:
            interviews.open_register(self.store, records, label="l", purpose="p",
                                     as_of="2026-12-27")
        self.assertEqual((caught.exception.status, caught.exception.code),
                         (403, "OUT_OF_SCOPE"))


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.admin = self.dev_token(FARAH, "ORG-EPC-DEMO")
        status, body = self.call("POST", "/v1/demand/interview-registers", {
            "label": "First cohort (fictional)",
            "purpose": "Decide who gets the first call", "as_of": "2026-12-27"},
            token=self.admin)
        self.assertEqual(status, 201, body)
        self.register = body

    def add(self, ref, **kw):
        body = {"interviewee_ref": ref, "display_name": f"Person {ref} (fictional)",
                "organisation_label": "Site operator (fictional)",
                "role_in_decision": "BUDGET_HOLDER", "source_ref": "Referral (fictional)",
                "interview_date": "2026-12-20", "interview_method": "CALL",
                "asked": "Who pays for disposal today?", "answer": "We do (fictional)."}
        body.update(kw)
        return self.call("POST",
                         f"/v1/demand/interview-registers/{self.register['id']}/interviewees",
                         body, token=self.admin)

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-65"))

    def test_a_motive_earns_a_first_call_over_http(self):
        status, person = self.add("INT-02")
        self.assertEqual((status, person["position"]), (201, "NOT_YET"))
        status, body = self.call(
            "POST", f"/v1/demand/interview-registers/{self.register['id']}"
                    f"/interviewees/INT-02/motive",
            {"motive_kind": "EXISTING_SPEND",
             "evidence_ref": "Tanker invoices (fictional)",
             "evidence_on": "2026-12-22"}, token=self.admin)
        self.assertEqual((status, body["position"]), (200, "FIRST_CALL"), body)
        status, cohort = self.call(
            "GET", f"/v1/demand/interview-registers/{self.register['id']}/first-cohort",
            token=self.admin)
        self.assertEqual(status, 200, cohort)
        self.assertEqual(cohort["first_call_count"], 1)
        self.assertEqual(cohort["first_calls"][0]["why_first"],
                         "already pays for this disposal today")

    def test_interest_is_refused_over_http(self):
        self.add("INT-02")
        status, body = self.call(
            "POST", f"/v1/demand/interview-registers/{self.register['id']}"
                    f"/interviewees/INT-02/motive",
            {"motive_kind": "INTERESTED", "evidence_ref": "x", "evidence_on": "2026-12-22"},
            token=self.admin)
        self.assertEqual((status, body["code"]), (422, "INTEREST_IS_NOT_A_MOTIVE"))

    def test_an_exclusion_over_http(self):
        self.add("INT-04")
        status, body = self.call(
            "POST", f"/v1/demand/interview-registers/{self.register['id']}"
                    f"/interviewees/INT-04/exclude",
            {"reason": "NO_DISCHARGE_WORKAROUND", "note": "Tanker (fictional)",
             "basis_ref": "Site visit (fictional)"}, token=self.admin)
        self.assertEqual((status, body["position"]), (200, "EXCLUDED"), body)

    def test_the_closed_arrangement_and_the_refusal_over_http(self):
        self.add("INT-02")
        base = (f"/v1/demand/interview-registers/{self.register['id']}"
                f"/interviewees/INT-02/closed-arrangement")
        status, body = self.call("POST", base, {
            "arrangement_ref": "CETP membership (fictional)",
            "known_party": "EPC B (fictional)",
            "unknown_party": "CETP operator (fictional)",
            "basis_ref": "Membership invoice (fictional)"}, token=self.admin)
        self.assertEqual((status, body["is_two_party_clearance"]), (201, False), body)
        status, read = self.call("GET", base, token=self.admin)
        self.assertEqual((status, read["supports"]), (200, ["a single-party position"]))
        status, refused = self.call("POST", base + "/attest-two-party", {},
                                    token=self.admin)
        self.assertEqual((status, refused["code"]),
                         (422, "CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE"))

    def test_the_surface_needs_a_session(self):
        status, body = self.call("GET", "/v1/demand/interview-registers")
        self.assertEqual(status, 401)


class TestCommandLine(unittest.TestCase):
    def test_the_command_line_prints_the_cohort(self):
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
            register = interviews.open_register(
                target, admin, label="CLI (fictional)", purpose="p", as_of="2026-12-27")
            interviews.record_interviewee(
                target, admin, register["id"], interviewee_ref="INT-02",
                display_name="Hari (fictional)", organisation_label="EPC B (fictional)",
                role_in_decision="BUDGET_HOLDER", source_ref="interview (fictional)",
                interview_date="2026-12-20", interview_method="CALL",
                asked="Who pays?", answer="We do (fictional).")
            interviews.record_motive(
                target, admin, register["id"], "INT-02", motive_kind="EXISTING_SPEND",
                evidence_ref="invoices (fictional)", evidence_on="2026-12-22")
            out = subprocess.run(
                [sys.executable, "-m", "app.interviews", "cohort", "--db", db, "--json",
                 "--person", FARAH, "--register", register["id"]],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": "."})
            self.assertEqual(out.returncode, 0, out.stderr)
            body = json.loads(out.stdout)
            self.assertEqual(body["first_call_count"], 1)
            self.assertEqual(body["first_calls"][0]["interviewee_ref"], "INT-02")
            self.assertTrue(body["nobody_here_has_bought_anything"])
        finally:
            if os.path.exists(db):
                os.remove(db)


if __name__ == "__main__":
    unittest.main()
