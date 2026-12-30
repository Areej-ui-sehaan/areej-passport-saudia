"""PR-61: the four parties a notice needs, never collapsed (Delivery Plan §02).

§02, carried over from the Cheyenne case:

> The Cheyenne utility's public notice and the company's appeal illustrate why an
> **account holder**, **contractor**, **site operator** and **notice recipient** should be
> stored as different parties.

The tests hold the four consequences:

* the four are **separate records** in the party map, and ``notice_recipient`` is a role of
  its own rather than a field somebody fills on the way past;
* the addressee is **never inferred** — ``same_as="account_holder"`` is refused, and the
  generic party-write path cannot bypass the rule;
* a designation carries **the basis on which notices may be served**, so a reader can see
  why this organisation is the one notices go to;
* a **formal notice** is served on the designated party, or on another party only with a
  basis that the notice keeps — and the refusal names the designated party. Overlaps are
  reported, not forbidden; inference is what is forbidden.
"""
from __future__ import annotations

import unittest

from app import cases, escalation, holds, parties, projects
from app.errors import ApiError
from app.seed import ASHA, FARAH, KABIR, MEERA, ROHAN
from tests.support import actor, project_id, seeded_store
from tests.test_http_api import HttpFixture

BASIS = "Contract clause 12.4 (fictional)"


class PartyFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)       # party_update
        self.preparer = actor(self.store, ASHA)
        self.officer = actor(self.store, MEERA)     # escalation_record
        self.reviewer = actor(self.store, ROHAN)
        self.officer_readonly = actor(self.store, KABIR)   # no party_update
        self.pid = project_id(self.store)

    def designate(self, **kw):
        body = dict(organisation_id="ORG-UTIL-DEMO",
                    legal_name_snapshot="Utility (fictional)",
                    service_basis_ref=BASIS)
        body.update(kw)
        return parties.designate(self.store, self.admin, self.pid, **body)

    def separation(self):
        return parties.separation(self.store, self.admin, self.pid)

    def hold(self):
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="12 kL", opening_state="measured")
        return holds.record_hold(self.store, self.officer, batch_id=batch["id"],
                                 concern_text="concern (fictional)",
                                 contact_ref="CONTACT-1 (redacted)")

    def notice(self, hold_id, **kw):
        body = dict(recipient_ref="R-1 (redacted)", channel="formal_notice")
        body.update(kw)
        return escalation.create_escalation_notice(self.store, self.officer, hold_id,
                                                   **body)


class TestTheFourParties(PartyFixture):
    def test_the_four_parties_are_named_separately(self):
        out = self.separation()
        self.assertEqual(tuple(out["parties"]), parties.CHEYENNE_PARTIES)
        self.assertEqual(out["parties"]["account_holder"]["roles"], ["account_holder"])
        self.assertEqual(out["parties"]["contractor"]["roles"],
                         ["epc_contractor", "mep_contractor"])
        self.assertEqual(out["parties"]["site_operator"]["roles"], ["occupier"])
        self.assertEqual(out["parties"]["notice_recipient"]["roles"],
                         ["notice_recipient"])

    def test_the_contractor_party_resolves_from_either_contractor_role(self):
        out = self.separation()
        self.assertTrue(out["parties"]["contractor"]["recorded"])
        self.assertIn(out["parties"]["contractor"]["party_role"],
                      {"epc_contractor", "mep_contractor"})

    def test_notice_recipient_is_a_party_role_but_not_a_required_one(self):
        self.assertIn("notice_recipient", projects.PARTY_ROLES)
        self.assertNotIn("notice_recipient", projects.REQUIRED_PARTY_ROLES)

    def test_an_undesignated_project_says_so_with_the_next_action(self):
        out = self.separation()
        self.assertFalse(out["notice_recipient_designated"])
        self.assertIn("notice_recipient", out["undesignated"])
        self.assertEqual(out["next_action"], "DESIGNATE_THE_NOTICE_RECIPIENT")

    def test_designating_records_the_party_and_its_basis(self):
        out = self.designate()
        self.assertTrue(out["notice_recipient_designated"])
        party = out["parties"]["notice_recipient"]
        self.assertEqual(party["organisation_id"], "ORG-UTIL-DEMO")
        self.assertEqual(party["legal_name"], "Utility (fictional)")
        self.assertEqual(party["service_basis_ref"], BASIS)
        self.assertIsNone(out["next_action"])
        self.assertFalse(out["decides"])

    def test_designation_is_audited_with_its_basis(self):
        self.designate()
        rows = self.store.q("SELECT payload_json FROM audit_events WHERE "
                            "action='NOTICE_RECIPIENT_DESIGNATED'")
        self.assertEqual(len(rows), 1)
        self.assertIn(BASIS, rows[0]["payload_json"])

    def test_designating_needs_the_party_action(self):
        # Reading the party map does not confer the designation: the records officer can
        # see all four parties and cannot name the addressee.
        self.assertEqual(self.separation()["parties"]["account_holder"]["recorded"], False)
        with self.assertRaises(ApiError) as caught:
            parties.designate(self.store, self.officer_readonly, self.pid,
                              organisation_id="ORG-UTIL-DEMO",
                              service_basis_ref=BASIS)
        self.assertEqual((caught.exception.status, caught.exception.code),
                         (403, "OUT_OF_SCOPE"))
        self.assertFalse(self.separation()["notice_recipient_designated"])

    def test_the_four_parties_are_counted_distinctly(self):
        out = self.designate()
        self.assertEqual(out["distinct_parties"],
                         len({p["organisation_id"] or p["person_id"] or p["legal_name"]
                              for p in out["parties"].values() if p["recorded"]}))

    def test_one_identity_holding_two_parties_is_reported_explicitly(self):
        # The contractor may genuinely also be the addressee.  That is allowed — what is
        # not allowed is one role being *inferred* from another, so the overlap is
        # recorded as an explicit fact about this project rather than left implicit.
        holder = self.store.q1(
            "SELECT * FROM project_parties WHERE project_id=? AND party_role='epc_contractor'",
            (self.pid,))
        self.assertEqual(holder["organisation_id"], "ORG-EPC-DEMO")
        out = self.designate(organisation_id=holder["organisation_id"],
                             source_ref="Appointment deed cl. 4 (fictional)")
        self.assertTrue(out["collapsed"])
        entry = out["collapsed"][0]
        self.assertEqual(entry["identity"], "org:ORG-EPC-DEMO")
        self.assertIn("contractor", entry["parties"])
        self.assertIn("notice_recipient", entry["parties"])
        self.assertTrue(entry["explicit"])
        self.assertIn("not allowed is one role being inferred", entry["means"])
        # Two parties, one identity: two roles recorded, one legal person behind them,
        # and the report says both numbers rather than picking one.
        self.assertEqual(out["recorded"], ["contractor", "notice_recipient"])
        self.assertEqual(out["distinct_parties"], 1)

    def test_a_party_outside_the_project_is_concealed(self):
        outsider = type(self.admin)(person_id="PER-NOBODY",
                                    display_name="Nobody (fictional)",
                                    email="nobody@example", acting_org_id="ORG-NOPE",
                                    roles=set(), mfa_verified=True, session_id="test")
        with self.assertRaises(ApiError) as caught:
            parties.separation(self.store, outsider, self.pid)
        self.assertEqual(caught.exception.status, 404)


class TestNeverInferred(PartyFixture):
    def test_the_addressee_cannot_be_copied_from_the_account_holder(self):
        with self.assertRaises(ApiError) as caught:
            self.designate(same_as="account_holder")
        self.assertEqual(caught.exception.code, "NOTICE_RECIPIENT_INFERRED")
        self.assertEqual(caught.exception.extra["same_as"], "account_holder")
        self.assertIn("RECORD_THE_ADDRESSEE_FROM_THE_DOCUMENT",
                      caught.exception.next_actions)

    def test_a_designation_needs_a_party(self):
        with self.assertRaises(ApiError) as caught:
            self.designate(organisation_id=None, person_id=None,
                           legal_name_snapshot="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("organisation_id", caught.exception.message)

    def test_a_designation_needs_the_basis_on_which_notices_are_served(self):
        with self.assertRaises(ApiError) as caught:
            self.designate(service_basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_SERVICE_BASIS")
        self.assertIn("RECORD_THE_SERVICE_BASIS", caught.exception.next_actions)

    def test_the_generic_party_write_cannot_bypass_the_rules(self):
        with self.assertRaises(ApiError) as caught:
            projects.set_party(self.store, self.admin, self.pid, "notice_recipient",
                               {"organisation_id": "ORG-UTIL-DEMO"})
        self.assertEqual(caught.exception.code, "MISSING_SERVICE_BASIS")
        with self.assertRaises(ApiError) as caught:
            projects.set_party(self.store, self.admin, self.pid, "notice_recipient",
                               {"organisation_id": "ORG-UTIL-DEMO",
                                "same_as": "account_holder"})
        self.assertEqual(caught.exception.code, "NOTICE_RECIPIENT_INFERRED")

    def test_the_generic_party_write_still_works_with_a_basis(self):
        projects.set_party(self.store, self.admin, self.pid, "notice_recipient",
                           {"organisation_id": "ORG-UTIL-DEMO",
                            "source_ref": BASIS})
        out = self.separation()
        self.assertTrue(out["notice_recipient_designated"])
        self.assertEqual(out["parties"]["notice_recipient"]["service_basis_ref"], BASIS)

    def test_a_project_created_before_the_role_existed_gains_its_row(self):
        self.store.tx().__enter__().execute(
            "DELETE FROM project_parties WHERE project_id=? AND "
            "party_role='notice_recipient'", (self.pid,))
        out = self.designate()
        self.assertTrue(out["notice_recipient_designated"])


class TestServiceCheck(PartyFixture):
    def test_an_undesignated_project_cannot_serve_a_notice_at_all(self):
        out = parties.service_check(self.store, self.admin, self.pid,
                                    recipient_org_id="ORG-UTIL-DEMO")
        self.assertEqual(out["state"], "UNDESIGNATED")
        self.assertEqual(out["next_action"], "DESIGNATE_THE_NOTICE_RECIPIENT")
        self.assertIn("no party the record says notices may be served on", out["means"])

    def test_the_designated_party_is_recognised_by_organisation_and_by_person(self):
        self.designate(person_id="PER-MEERA-DEMO")
        by_org = parties.service_check(self.store, self.admin, self.pid,
                                       recipient_org_id="ORG-UTIL-DEMO")
        self.assertEqual(by_org["state"], "DESIGNATED")
        by_person = parties.service_check(self.store, self.admin, self.pid,
                                          recipient_person_id="PER-MEERA-DEMO")
        self.assertEqual(by_person["state"], "DESIGNATED")

    def test_another_party_is_different_and_named(self):
        self.designate()
        out = parties.service_check(self.store, self.admin, self.pid,
                                    recipient_org_id="ORG-EPC-DEMO")
        self.assertEqual(out["state"], "DIFFERENT_PARTY")
        self.assertEqual(out["designated"]["organisation_id"], "ORG-UTIL-DEMO")
        self.assertEqual(out["given"]["organisation_id"], "ORG-EPC-DEMO")

    def test_a_formal_notice_on_an_undesignated_project_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            parties.assert_serviceable(self.store, self.admin, self.pid,
                                       recipient_org_id="ORG-UTIL-DEMO")
        self.assertEqual(caught.exception.code, "NOTICE_RECIPIENT_UNDESIGNATED")

    def test_a_formal_notice_on_another_party_is_refused_with_the_designated_one(self):
        self.designate()
        with self.assertRaises(ApiError) as caught:
            parties.assert_serviceable(self.store, self.admin, self.pid,
                                       recipient_org_id="ORG-EPC-DEMO")
        self.assertEqual(caught.exception.code, "NOTICE_RECIPIENT_DIFFERS")
        self.assertEqual(caught.exception.extra["designated"]["organisation_id"],
                         "ORG-UTIL-DEMO")
        self.assertIn("RECORD_THE_SERVICE_BASIS", caught.exception.next_actions)

    def test_another_party_can_be_served_on_a_stated_basis(self):
        self.designate()
        out = parties.assert_serviceable(self.store, self.admin, self.pid,
                                         recipient_org_id="ORG-EPC-DEMO",
                                         service_basis_ref="s.33 notice (fictional)")
        self.assertEqual(out["state"], "DIFFERENT_PARTY")
        self.assertEqual(out["service_basis_ref"], "s.33 notice (fictional)")

    def test_the_designated_party_carries_its_basis_into_the_check(self):
        self.designate()
        out = parties.assert_serviceable(self.store, self.admin, self.pid,
                                         recipient_org_id="ORG-UTIL-DEMO")
        self.assertEqual(out["state"], "DESIGNATED")
        self.assertEqual(out["service_basis_ref"], BASIS)

    def test_an_informal_contact_is_never_blocked(self):
        out = parties.assert_serviceable(self.store, self.admin, self.pid,
                                         recipient_org_id="ORG-EPC-DEMO",
                                         formal=False)
        self.assertEqual(out["state"], "UNDESIGNATED")


class TestTheNoticePath(PartyFixture):
    def test_a_formal_notice_goes_to_the_designated_party_with_its_basis(self):
        self.designate()
        notice = self.notice(self.hold()["id"], recipient_org_id="ORG-UTIL-DEMO")
        self.assertEqual(notice["channel"], "formal_notice")
        self.assertEqual(notice["service_basis_ref"], BASIS)
        rows = self.store.q("SELECT payload_json FROM audit_events WHERE "
                            "action='ESCALATION_NOTICE_CREATED' AND entity_id=?",
                            (notice["id"],))
        self.assertIn("DESIGNATED", rows[0]["payload_json"])

    def test_a_formal_notice_to_another_party_without_a_basis_is_refused(self):
        self.designate()
        hold = self.hold()
        before = len(self.store.q("SELECT id FROM escalation_notices"))
        with self.assertRaises(ApiError) as caught:
            self.notice(hold["id"], recipient_org_id="ORG-EPC-DEMO")
        self.assertEqual(caught.exception.code, "NOTICE_RECIPIENT_DIFFERS")
        self.assertEqual(len(self.store.q("SELECT id FROM escalation_notices")), before)

    def test_a_formal_notice_to_another_party_with_a_basis_keeps_it(self):
        self.designate()
        notice = self.notice(self.hold()["id"], recipient_org_id="ORG-EPC-DEMO",
                            service_basis_ref="s.33 notice (fictional)")
        self.assertEqual(notice["service_basis_ref"], "s.33 notice (fictional)")
        self.assertEqual(notice["recipient_org_id"], "ORG-EPC-DEMO")

    def test_a_formal_notice_with_no_recipient_designated_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.notice(self.hold()["id"], recipient_org_id="ORG-UTIL-DEMO")
        self.assertEqual(caught.exception.code, "NOTICE_RECIPIENT_UNDESIGNATED")

    def test_an_ordinary_contact_is_not_gated_by_the_designation(self):
        notice = self.notice(self.hold()["id"], channel="phone",
                             recipient_org_id="ORG-EPC-DEMO")
        self.assertEqual(notice["channel"], "phone")
        self.assertEqual(notice["service_basis_ref"], "")


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.pid = project_id(self.store)
        self.admin_token = self.dev_token(FARAH, "ORG-EPC-DEMO")
        self.officer_token = self.dev_token(KABIR, "ORG-UTIL-DEMO")

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-61"))

    def test_the_separation_report_over_http(self):
        status, body = self.call("GET", f"/v1/projects/{self.pid}/party-separation",
                                 token=self.admin_token)
        self.assertEqual(status, 200, body)
        self.assertEqual(tuple(body["parties"]), parties.CHEYENNE_PARTIES)
        self.assertFalse(body["notice_recipient_designated"])

    def test_designation_over_http(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/notice-recipient",
            {"organisation_id": "ORG-UTIL-DEMO",
             "legal_name_snapshot": "Utility (fictional)",
             "service_basis_ref": BASIS}, token=self.admin_token)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["notice_recipient_designated"])

    def test_the_copied_addressee_is_refused_over_http(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/notice-recipient",
            {"same_as": "account_holder", "service_basis_ref": BASIS},
            token=self.admin_token)
        self.assertEqual((status, body["code"]),
                         (422, "NOTICE_RECIPIENT_INFERRED"))

    def test_a_designation_without_a_basis_is_refused_over_http(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/notice-recipient",
            {"organisation_id": "ORG-UTIL-DEMO"}, token=self.admin_token)
        self.assertEqual((status, body["code"]), (422, "MISSING_SERVICE_BASIS"))

    def test_the_service_check_over_http(self):
        self.call("POST", f"/v1/projects/{self.pid}/notice-recipient",
                  {"organisation_id": "ORG-UTIL-DEMO",
                   "service_basis_ref": BASIS}, token=self.admin_token)
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/notice-recipient/service-check"
                   f"?recipient_org_id=ORG-EPC-DEMO", token=self.admin_token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "DIFFERENT_PARTY")
        self.assertEqual(body["designated"]["organisation_id"], "ORG-UTIL-DEMO")

    def test_designating_needs_the_party_action(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/notice-recipient",
            {"organisation_id": "ORG-UTIL-DEMO", "service_basis_ref": BASIS},
            token=self.officer_token)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")

    def test_the_surface_needs_a_session(self):
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/party-separation")
        self.assertEqual(status, 401, body)


if __name__ == "__main__":
    unittest.main()
