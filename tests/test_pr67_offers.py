"""PR-67: the offer cannot outrun the record it stands on (Delivery Plan §03).

PR-65 wrote two boundaries into the interview register — the four named exclusions, and a
closed-arrangement fallback that is never two-party clearance. This module carries both into the
offer, which is where they usually dissolve: the proposal was already written, the prospect is
now excluded, the arrangement turns out to be closed on one side, and the offer goes out anyway.

The tests therefore concentrate on the **late** change: an exclusion or a closed arrangement
recorded *after* the offer was written must block it on the next read, not grandfather it. And on
the one amendment that is allowed — narrowing to a single-party position — and the one that is
not, restoring two-party clearance by editing the offer's own header.
"""
import unittest

from app import interviews, offers
from app.errors import ApiError
from app.seed import FARAH, KABIR, MEERA
from tests.support import actor, seeded_store
from tests.test_http_api import HttpFixture


class OfferFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.outsider = actor(self.store, MEERA)
        self.register = interviews.open_register(
            self.store, self.admin, label="Cohort (fictional)",
            purpose="Decide who gets the first call", as_of="2026-12-27")

    def person(self, ref, role="BUDGET_HOLDER", motive=True):
        interviews.record_interviewee(
            self.store, self.admin, self.register["id"], interviewee_ref=ref,
            display_name=f"{ref} (fictional)", organisation_label="Site (fictional)",
            role_in_decision=role, source_ref="Interview (fictional)",
            interview_date="2026-12-20", interview_method="CALL",
            asked="Who pays for disposal today?", answer="We do (fictional).")
        if motive:
            interviews.record_motive(
                self.store, self.admin, self.register["id"], ref,
                motive_kind="EXISTING_SPEND", evidence_ref="Tanker invoices (fictional)",
                evidence_on="2026-12-22")
        return self.store.q1("SELECT * FROM interviewees WHERE register_id=? AND "
                             "interviewee_ref=?", (self.register["id"], ref))

    def offer(self, **kw):
        body = dict(register_id=self.register["id"], offer_ref="OFR-2027-01",
                    label="Smallest sale (fictional)", scope="Six cases (fictional)",
                    basis="TWO_PARTY_RECORD", basis_ref="Proposal sent (fictional)")
        body.update(kw)
        return offers.open_offer(self.store, self.admin, **body)

    def party(self, offer, ref, role="BUYER"):
        return offers.add_party(self.store, self.admin, offer["id"], interviewee_ref=ref,
                                role_in_offer=role,
                                evidence_ref="Interview 2026-12-20 (fictional)")

    def exclude(self, ref, reason="DIRECT_DISCHARGE"):
        self.person(ref) if self.store.q1(
            "SELECT id FROM interviewees WHERE register_id=? AND interviewee_ref=?",
            (self.register["id"], ref)) is None else None
        return interviews.exclude(self.store, self.admin, self.register["id"], ref,
                                  reason=reason, note="Site record (fictional)",
                                  basis_ref="Site visit (fictional)")

    def closed(self, ref, unknown="CETP operator (fictional)"):
        self.person(ref) if self.store.q1(
            "SELECT id FROM interviewees WHERE register_id=? AND interviewee_ref=?",
            (self.register["id"], ref)) is None else None
        return interviews.record_closed_arrangement(
            self.store, self.admin, self.register["id"], ref,
            arrangement_ref="CETP membership (fictional)",
            known_party="Owner (fictional)", unknown_party=unknown,
            basis_ref="Membership invoice (fictional)")

    def report(self, offer):
        return offers.offer_report(self.store, self.admin, offer["id"])


class TestTheOffer(OfferFixture):
    def test_an_offer_names_the_register_it_is_built_from(self):
        out = self.offer()
        self.assertEqual(out["register_id"], self.register["id"])
        self.assertEqual(out["register_label"], "Cohort (fictional)")
        self.assertEqual(out["basis_declared"], "TWO_PARTY_RECORD")
        self.assertEqual(out["state"], "NO_PARTIES_YET")

    def test_an_offer_needs_its_scope_and_a_basis_reference(self):
        with self.assertRaises(ApiError) as caught:
            self.offer(scope="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as caught:
            self.offer(basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_the_basis_is_one_of_two(self):
        with self.assertRaises(ApiError) as caught:
            self.offer(basis="TWO_PARTY_CLEARANCE")
        self.assertEqual(caught.exception.code, "OFFER_BASIS_NOT_RECOGNISED")
        self.assertEqual(caught.exception.extra["allowed"],
                         ["TWO_PARTY_RECORD", "CLOSED_ARRANGEMENT_SINGLE_PARTY"])

    def test_an_offer_reference_is_recorded_once(self):
        self.offer()
        with self.assertRaises(ApiError) as caught:
            self.offer()
        self.assertEqual(caught.exception.code, "OFFER_ALREADY_RECORDED")

    def test_another_organisations_register_is_concealed(self):
        theirs = interviews.open_register(self.store, self.outsider, label="Theirs (fictional)",
                                          purpose="p", as_of="2026-12-27")
        with self.assertRaises(ApiError) as caught:
            self.offer(register_id=theirs["id"])
        self.assertEqual(caught.exception.status, 404)

    def test_another_organisations_offer_is_concealed(self):
        offer = self.offer()
        with self.assertRaises(ApiError) as caught:
            offers.offer_report(self.store, self.outsider, offer["id"])
        self.assertEqual(caught.exception.status, 404)

    def test_records_officers_do_not_write_offers(self):
        records = actor(self.store, KABIR)
        with self.assertRaises(ApiError) as caught:
            offers.open_offer(self.store, records, register_id=self.register["id"],
                              offer_ref="X", label="l", scope="s",
                              basis="TWO_PARTY_RECORD", basis_ref="b")
        self.assertEqual((caught.exception.status, caught.exception.code),
                         (403, "OUT_OF_SCOPE"))


class TestTheParties(OfferFixture):
    def test_a_buyer_with_a_motive_stands_on_two_party_records(self):
        offer = self.offer()
        self.person("INT-01")
        out = self.party(offer, "INT-01")
        self.assertEqual(out["state"], "STANDS_ON_TWO_PARTY_RECORDS")
        self.assertEqual(out["buyers"], ["INT-01"])
        self.assertTrue(out["is_two_party_clearance"])
        self.assertFalse(out["no_buyer_on_the_offer"])

    def test_a_party_needs_the_record_behind_it(self):
        offer = self.offer()
        self.person("INT-01")
        with self.assertRaises(ApiError) as caught:
            offers.add_party(self.store, self.admin, offer["id"], interviewee_ref="INT-01",
                             role_in_offer="BUYER", evidence_ref="")
        self.assertEqual(caught.exception.code, "PARTY_NEEDS_THE_RECORD_BEHIND_IT")

    def test_a_buyer_without_a_motive_cannot_carry_an_offer(self):
        offer = self.offer()
        self.person("INT-04", motive=False)
        with self.assertRaises(ApiError) as caught:
            self.party(offer, "INT-04")
        self.assertEqual(caught.exception.code, "OFFER_NEEDS_A_PURCHASE_MOTIVE")
        self.assertEqual(caught.exception.next_actions,
                         ["RECORD_THE_PURCHASE_MOTIVE",
                          "PUT_THEM_ON_THE_OFFER_AS_AN_ADVISOR"])

    def test_an_advisor_may_support_an_offer_without_a_motive(self):
        offer = self.offer()
        self.person("INT-06", role="ADVISOR", motive=False)
        out = self.party(offer, "INT-06", role="ADVISOR")
        self.assertEqual(out["party_count"], 1)
        self.assertTrue(out["no_buyer_on_the_offer"])
        self.assertEqual(out["buyers"], [])

    def test_a_role_in_the_offer_is_recognised(self):
        offer = self.offer()
        self.person("INT-01")
        with self.assertRaises(ApiError) as caught:
            offers.add_party(self.store, self.admin, offer["id"], interviewee_ref="INT-01",
                             role_in_offer="CHAMPION", evidence_ref="x")
        self.assertEqual(caught.exception.code, "PARTY_ROLE_NOT_RECOGNISED")
        self.assertEqual(caught.exception.extra["allowed"], ["BUYER", "RECEIVER", "ADVISOR"])

    def test_a_person_is_on_the_offer_once(self):
        offer = self.offer()
        self.person("INT-01")
        self.party(offer, "INT-01")
        with self.assertRaises(ApiError) as caught:
            self.party(offer, "INT-01")
        self.assertEqual(caught.exception.code, "PARTY_ALREADY_ON_THE_OFFER")

    def test_a_person_who_is_not_on_the_register_is_a_concealed_404(self):
        offer = self.offer()
        with self.assertRaises(ApiError) as caught:
            self.party(offer, "INT-99")
        self.assertEqual(caught.exception.status, 404)


class TestTheExclusionGate(OfferFixture):
    def test_an_offer_cannot_be_built_on_an_excluded_record(self):
        offer = self.offer()
        self.exclude("INT-02", reason="DIRECT_DISCHARGE")
        with self.assertRaises(ApiError) as caught:
            self.party(offer, "INT-02")
        self.assertEqual(caught.exception.code, "OFFER_ON_AN_EXCLUDED_RECORD")
        self.assertEqual(caught.exception.extra["exclusion_reason"], "DIRECT_DISCHARGE")
        self.assertIn("no connection", caught.exception.extra["exclusion_means"])
        self.assertEqual(caught.exception.extra["what_would_change_it"],
                         "OBTAIN_A_CONNECTION")
        self.assertIn("FIND_ANOTHER_BUYER", caught.exception.next_actions)
        self.assertIn("WITHDRAW_THE_OFFER", caught.exception.next_actions)

    def test_every_exclusion_travels_with_its_own_meaning(self):
        offer = self.offer()
        for n, reason in enumerate(("DIRECT_DISCHARGE", "UNKNOWN_OR_FORBIDDEN_CONNECTION",
                                    "NO_DISCHARGE_WORKAROUND", "NO_AUDITABLE_RECORDS")):
            ref = f"INT-1{n}"
            self.exclude(ref, reason=reason)
            with self.assertRaises(ApiError) as caught:
                self.party(offer, ref)
            self.assertEqual(caught.exception.extra["exclusion_reason"], reason)
            self.assertEqual(caught.exception.extra["what_would_change_it"],
                             interviews.EXCLUSIONS[reason]["what_would_change_it"])

    def test_an_exclusion_arriving_later_blocks_the_offer_it_did_not_know_about(self):
        offer = self.offer()
        self.person("INT-05")
        self.party(offer, "INT-05", role="RECEIVER")
        self.assertEqual(self.report(offer)["state"], "STANDS_ON_TWO_PARTY_RECORDS")
        self.exclude("INT-05", reason="NO_AUDITABLE_RECORDS")
        out = self.report(offer)
        self.assertEqual(out["state"], "BLOCKED_EXCLUDED_RECORD")
        self.assertEqual(out["on_an_excluded_record"], ["INT-05"])
        self.assertEqual(out["parties"][0]["exclusion_reason"], "NO_AUDITABLE_RECORDS")

    def test_the_blocked_offer_keeps_its_party_and_its_history(self):
        offer = self.offer()
        self.person("INT-05")
        self.party(offer, "INT-05", role="RECEIVER")
        self.exclude("INT-05", reason="NO_DISCHARGE_WORKAROUND")
        out = self.report(offer)
        self.assertEqual(out["party_count"], 1)
        self.assertIn("nothing to measure", out["parties"][0]["exclusion_means"])
        self.assertEqual(out["parties"][0]["what_would_change_it"],
                         "WAIT_FOR_THE_WORKAROUND_TO_CHANGE")

    def test_the_party_can_be_taken_off_the_offer_with_a_reason(self):
        offer = self.offer()
        self.person("INT-05")
        self.party(offer, "INT-05", role="RECEIVER")
        self.exclude("INT-05", reason="NO_AUDITABLE_RECORDS")
        with self.assertRaises(ApiError) as caught:
            offers.withdraw_party(self.store, self.admin, offer["id"], "INT-05",
                                  basis_ref="")
        self.assertEqual(caught.exception.code, "WITHDRAWAL_NEEDS_A_BASIS")
        self.assertIn("WITHDRAWAL_NEEDS_A_BASIS", caught.exception.code)
        out = offers.withdraw_party(self.store, self.admin, offer["id"], "INT-05",
                                    basis_ref="Excluded, so taken off (fictional)")
        self.assertEqual(out["on_an_excluded_record"], [])
        self.assertEqual(out["state"], "NO_PARTIES_YET")

    def test_withdrawing_an_exclusion_does_not_re_offer_anything(self):
        offer = self.offer()
        self.exclude("INT-02", reason="DIRECT_DISCHARGE")
        interviews.withdraw_exclusion(self.store, self.admin, self.register["id"], "INT-02",
                                      basis_ref="Connection consent issued (fictional)")
        out = self.party(offer, "INT-02", role="RECEIVER")
        self.assertEqual(out["state"], "STANDS_ON_TWO_PARTY_RECORDS")
        self.assertEqual(out["on_an_excluded_record"], [])


class TestTheOfferList(OfferFixture):
    def test_the_list_is_organisation_scoped(self):
        self.offer()
        listed = offers.list_offers(self.store, self.admin)
        self.assertEqual(listed["count"], 1)
        theirs = offers.list_offers(self.store, self.outsider)
        self.assertEqual(theirs["count"], 0)

    def test_a_party_taken_off_can_come_back_on_with_a_record(self):
        offer = self.offer()
        self.person("INT-01")
        self.party(offer, "INT-01")
        offers.withdraw_party(self.store, self.admin, offer["id"], "INT-01",
                              basis_ref="Role changed (fictional)")
        out = self.party(offer, "INT-01", role="RECEIVER")
        self.assertEqual(out["party_count"], 1)
        self.assertEqual(out["parties"][0]["role_in_offer"], "RECEIVER")
        self.assertTrue(out["no_buyer_on_the_offer"])


class TestTheSinglePartyPosition(OfferFixture):
    def test_a_two_party_offer_cannot_name_a_closed_arrangement(self):
        offer = self.offer()
        self.closed("INT-03", unknown="CETP operator (fictional)")
        with self.assertRaises(ApiError) as caught:
            self.party(offer, "INT-03", role="RECEIVER")
        self.assertEqual(caught.exception.code,
                         "CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE")
        self.assertEqual(caught.exception.extra["unknown_party"],
                         "CETP operator (fictional)")
        self.assertFalse(caught.exception.extra["is_two_party_clearance"])
        self.assertIn("RECORD_THE_OFFER_AS_A_SINGLE_PARTY_POSITION",
                      caught.exception.next_actions)

    def test_a_single_party_offer_says_so_on_every_read(self):
        offer = self.offer(basis="CLOSED_ARRANGEMENT_SINGLE_PARTY")
        self.closed("INT-03", unknown="CETP operator (fictional)")
        self.person("INT-01")
        self.party(offer, "INT-01")
        out = self.party(offer, "INT-03", role="RECEIVER")
        self.assertEqual(out["state"], "STANDS_ON_A_SINGLE_PARTY_POSITION")
        self.assertTrue(out["on_a_single_party_position"])
        self.assertFalse(out["is_two_party_clearance"])
        self.assertEqual(out["supports"], ["an offer on a single-party position"])
        self.assertEqual(out["does_not_support"],
                         [{"what": "two-party clearance",
                           "because": "CETP operator (fictional) has not been reached"}])
        self.assertEqual(out["single_party_positions"][0]["known_party"],
                         "Owner (fictional)")

    def test_a_single_party_party_says_it_is_not_clearance(self):
        offer = self.offer(basis="CLOSED_ARRANGEMENT_SINGLE_PARTY")
        self.closed("INT-03")
        out = self.party(offer, "INT-03", role="RECEIVER")
        self.assertFalse(out["parties"][0]["is_two_party_clearance"])
        self.assertEqual(out["parties"][0]["unknown_party"], "CETP operator (fictional)")

    def test_a_closed_arrangement_arriving_later_blocks_a_two_party_offer(self):
        offer = self.offer()
        self.person("INT-03")
        self.party(offer, "INT-03", role="RECEIVER")
        self.assertEqual(self.report(offer)["state"], "STANDS_ON_TWO_PARTY_RECORDS")
        self.closed("INT-03")
        out = self.report(offer)
        self.assertEqual(out["state"], "BLOCKED_SINGLE_PARTY_POSITION")
        self.assertEqual(out["basis_declared"], "TWO_PARTY_RECORD")
        self.assertEqual(out["basis_supported_by_the_record"],
                         "CLOSED_ARRANGEMENT_SINGLE_PARTY")

    def test_narrowing_the_basis_is_the_one_amendment_allowed(self):
        offer = self.offer()
        self.person("INT-03")
        self.party(offer, "INT-03", role="RECEIVER")
        self.closed("INT-03")
        out = offers.amend_basis(self.store, self.admin, offer["id"],
                                 basis="CLOSED_ARRANGEMENT_SINGLE_PARTY",
                                 basis_ref="Only the owner has been reached (fictional)")
        self.assertEqual(out["state"], "STANDS_ON_A_SINGLE_PARTY_POSITION")
        self.assertEqual(out["basis_declared"], "CLOSED_ARRANGEMENT_SINGLE_PARTY")
        self.assertEqual(len(out["basis_changes"]), 1)
        self.assertEqual(out["basis_changes"][0]["from_basis"], "TWO_PARTY_RECORD")
        self.assertEqual(out["basis_changes"][0]["to_basis"],
                         "CLOSED_ARRANGEMENT_SINGLE_PARTY")

    def test_the_basis_cannot_be_widened_back_by_editing_the_header(self):
        offer = self.offer(basis="CLOSED_ARRANGEMENT_SINGLE_PARTY")
        with self.assertRaises(ApiError) as caught:
            offers.amend_basis(self.store, self.admin, offer["id"], basis="TWO_PARTY_RECORD",
                               basis_ref="We feel better about it (fictional)")
        self.assertEqual(caught.exception.code, "BASIS_AMENDMENT_CANNOT_RESTORE_TWO_PARTY")
        self.assertIn("OBTAIN_THE_OTHER_PARTYS_RECORD", caught.exception.next_actions)

    def test_a_basis_amendment_needs_a_reason_and_a_change(self):
        offer = self.offer()
        with self.assertRaises(ApiError) as caught:
            offers.amend_basis(self.store, self.admin, offer["id"],
                               basis="CLOSED_ARRANGEMENT_SINGLE_PARTY", basis_ref="")
        self.assertEqual(caught.exception.code, "BASIS_AMENDMENT_NEEDS_A_BASIS")
        with self.assertRaises(ApiError) as caught:
            offers.amend_basis(self.store, self.admin, offer["id"],
                               basis="TWO_PARTY_RECORD", basis_ref="no change")
        self.assertEqual(caught.exception.code, "BASIS_UNCHANGED")


class TestWithdrawal(OfferFixture):
    def test_withdrawing_an_offer_names_what_changed(self):
        offer = self.offer()
        with self.assertRaises(ApiError) as caught:
            offers.withdraw_offer(self.store, self.admin, offer["id"], basis_ref="")
        self.assertEqual(caught.exception.code, "WITHDRAWAL_NEEDS_A_BASIS")
        out = offers.withdraw_offer(self.store, self.admin, offer["id"],
                                    basis_ref="Buyer withdrew (fictional)")
        self.assertEqual(out["state"], "WITHDRAWN")
        self.assertEqual(out["withdrawal_basis_ref"], "Buyer withdrew (fictional)")
        self.assertEqual(out["party_count"], 0)

    def test_a_withdrawn_offer_is_not_a_draft(self):
        offer = self.offer()
        self.person("INT-01")
        offers.withdraw_offer(self.store, self.admin, offer["id"],
                              basis_ref="Buyer withdrew (fictional)")
        with self.assertRaises(ApiError) as caught:
            self.party(offer, "INT-01")
        self.assertEqual(caught.exception.code, "OFFER_ALREADY_WITHDRAWN")
        with self.assertRaises(ApiError) as caught:
            offers.withdraw_offer(self.store, self.admin, offer["id"], basis_ref="again")
        self.assertEqual(caught.exception.code, "OFFER_ALREADY_WITHDRAWN")

    def test_a_withdrawn_offer_keeps_its_record(self):
        offer = self.offer()
        offers.withdraw_offer(self.store, self.admin, offer["id"],
                              basis_ref="Buyer withdrew (fictional)")
        listed = offers.list_offers(self.store, self.admin)
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["offers"][0]["state"], "WITHDRAWN")


class TestTheReport(OfferFixture):
    def test_the_report_decides_nothing(self):
        offer = self.offer()
        self.person("INT-01")
        out = self.party(offer, "INT-01")
        self.assertFalse(out["decides"])
        self.assertTrue(out["not_a_purchase_recommendation"])
        self.assertTrue(out["no_one_has_agreed_to_buy"])
        text = str(out).lower()
        for absent in ("market_share", "forecast", "recommended", "should_buy", "pipeline"):
            self.assertNotIn(absent, text)

    def test_an_offer_with_no_parties_supports_nothing(self):
        out = self.offer()
        self.assertEqual(out["supports"], [])
        self.assertFalse(out["is_two_party_clearance"])
        self.assertTrue(out["no_buyer_on_the_offer"])

    def test_the_report_says_it_is_re_evaluated(self):
        offer = self.offer()
        self.person("INT-05")
        self.party(offer, "INT-05", role="RECEIVER")
        self.exclude("INT-05", reason="DIRECT_DISCHARGE")
        out = self.report(offer)
        self.assertIn("re-checked", out["rule"])
        self.assertEqual(out["on_an_excluded_record"], ["INT-05"])

    def test_the_audit_trail_records_every_gate(self):
        offer = self.offer()
        self.person("INT-01")
        self.person("INT-05")
        self.party(offer, "INT-01")
        self.party(offer, "INT-05", role="RECEIVER")
        self.exclude("INT-05", reason="NO_AUDITABLE_RECORDS")
        offers.withdraw_party(self.store, self.admin, offer["id"], "INT-05",
                              basis_ref="Excluded (fictional)")
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE action LIKE 'OFFER%' ORDER BY seq")]
        self.assertEqual(actions, ["OFFER_OPENED", "OFFER_PARTY_ADDED", "OFFER_PARTY_ADDED",
                                   "OFFER_PARTY_WITHDRAWN"])


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.admin = self.dev_token(FARAH, "ORG-EPC-DEMO")
        status, register = self.call("POST", "/v1/demand/interview-registers", {
            "label": "Cohort (fictional)", "purpose": "First calls", "as_of": "2026-12-27"},
            token=self.admin)
        self.assertEqual(status, 201, register)
        self.register = register
        for ref, role, motive in (("INT-01", "BUDGET_HOLDER", True),
                                  ("INT-02", "BUDGET_HOLDER", True),
                                  ("INT-03", "OPERATIONS_OWNER", True)):
            status, _ = self.call(
                "POST", f"/v1/demand/interview-registers/{register['id']}/interviewees", {
                    "interviewee_ref": ref, "display_name": f"{ref} (fictional)",
                    "role_in_decision": role, "source_ref": "Interview (fictional)",
                    "interview_date": "2026-12-20", "interview_method": "CALL",
                    "asked": "Who pays?", "answer": "We do (fictional)."}, token=self.admin)
            self.assertEqual(status, 201)
            if motive:
                status, _ = self.call(
                    "POST", f"/v1/demand/interview-registers/{register['id']}/interviewees/"
                            f"{ref}/motive", {
                        "motive_kind": "EXISTING_SPEND",
                        "evidence_ref": "Invoices (fictional)",
                        "evidence_on": "2026-12-22"}, token=self.admin)
                self.assertEqual(status, 200)
        status, offer = self.call("POST", "/v1/demand/offers", {
            "register_id": register["id"], "offer_ref": "OFR-2027-01",
            "label": "Smallest sale (fictional)", "scope": "Six cases (fictional)",
            "basis": "TWO_PARTY_RECORD", "basis_ref": "Proposal (fictional)"},
            token=self.admin)
        self.assertEqual(status, 201, offer)
        self.offer = offer

    def add(self, ref, role="BUYER"):
        return self.call("POST", f"/v1/demand/offers/{self.offer['id']}/parties", {
            "interviewee_ref": ref, "role_in_offer": role,
            "evidence_ref": "Interview (fictional)"}, token=self.admin)

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-72"))

    def test_an_offer_and_its_block_over_http(self):
        status, body = self.add("INT-01")
        self.assertEqual((status, body["state"]), (201, "STANDS_ON_TWO_PARTY_RECORDS"), body)
        status, _ = self.call(
            "POST", f"/v1/demand/interview-registers/{self.register['id']}/interviewees/"
                    f"INT-03/exclude", {
                "reason": "NO_AUDITABLE_RECORDS", "note": "No logs (fictional)",
                "basis_ref": "Records review (fictional)"}, token=self.admin)
        self.assertEqual(status, 200)
        status, body = self.add("INT-03", role="RECEIVER")
        self.assertEqual((status, body["code"]), (422, "OFFER_ON_AN_EXCLUDED_RECORD"))
        status, report = self.call("GET", f"/v1/demand/offers/{self.offer['id']}",
                                   token=self.admin)
        self.assertEqual((status, report["state"]), (200, "STANDS_ON_TWO_PARTY_RECORDS"))

    def test_a_closed_arrangement_blocks_a_two_party_offer_over_http(self):
        status, _ = self.call(
            "POST", f"/v1/demand/interview-registers/{self.register['id']}/interviewees/"
                    f"INT-03/closed-arrangement", {
                "arrangement_ref": "CETP membership (fictional)",
                "known_party": "Owner (fictional)",
                "unknown_party": "CETP operator (fictional)",
                "basis_ref": "Invoice (fictional)"}, token=self.admin)
        self.assertEqual(status, 201)
        status, body = self.add("INT-03", role="RECEIVER")
        self.assertEqual((status, body["code"]),
                         (422, "CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE"))
        status, body = self.call(
            "POST", f"/v1/demand/offers/{self.offer['id']}/basis", {
                "basis": "CLOSED_ARRANGEMENT_SINGLE_PARTY",
                "basis_ref": "Only one side reached (fictional)"}, token=self.admin)
        self.assertEqual((status, body["basis_declared"]),
                         (200, "CLOSED_ARRANGEMENT_SINGLE_PARTY"), body)
        status, body = self.add("INT-03", role="RECEIVER")
        self.assertEqual((status, body["is_two_party_clearance"]), (201, False), body)

    def test_the_surface_needs_a_session(self):
        status, body = self.call("GET", "/v1/demand/offers")
        self.assertEqual(status, 401)


class TestCommandLine(unittest.TestCase):
    def test_the_command_line_reports_the_offer(self):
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
            register = interviews.open_register(target, admin, label="CLI (fictional)",
                                                purpose="p", as_of="2026-12-27")
            interviews.record_interviewee(
                target, admin, register["id"], interviewee_ref="INT-01",
                display_name="Devi (fictional)",
                organisation_label="Developer A (fictional)",
                role_in_decision="BUDGET_HOLDER",
                source_ref="interview (fictional)", interview_date="2026-12-20",
                interview_method="CALL", asked="Who pays?", answer="We do (fictional).")
            interviews.record_motive(
                target, admin, register["id"], "INT-01", motive_kind="EXISTING_SPEND",
                evidence_ref="invoices (fictional)", evidence_on="2026-12-22")
            offer = offers.open_offer(target, admin, register_id=register["id"],
                                      offer_ref="CLI-1", label="l", scope="s",
                                      basis="TWO_PARTY_RECORD", basis_ref="b")
            offers.add_party(target, admin, offer["id"], interviewee_ref="INT-01",
                             role_in_offer="BUYER", evidence_ref="interview (fictional)")
            out = subprocess.run(
                [sys.executable, "-m", "app.offers", "offer", "--db", db, "--json",
                 "--person", FARAH, "--offer", offer["id"]],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": "."})
            self.assertEqual(out.returncode, 0, out.stderr)
            body = json.loads(out.stdout)
            self.assertEqual(body["state"], "STANDS_ON_TWO_PARTY_RECORDS")
            self.assertEqual(body["buyers"], ["INT-01"])
            self.assertTrue(body["no_one_has_agreed_to_buy"])
        finally:
            if os.path.exists(db):
                os.remove(db)


if __name__ == "__main__":
    unittest.main()
