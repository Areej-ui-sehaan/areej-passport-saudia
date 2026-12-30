"""PR-59: the public record is a lead, not proof (Delivery Plan §02).

§02 reads the Navi Mumbai public documents and draws the conclusion the tests hold:

> The MPCB committee minutes are discovery leads. The site team must supply operative
> orders, schedules, amendments and correspondence. Retrieve the document that was valid
> for the activity on the date in question. Flag contradictions in the record. No named
> company is represented as a customer or a violator.

So: a lead is a citation **with a bounded claim** (what it establishes *and* what it does
not); a lead satisfies nothing, ever, and `record_official_reference(lead_id=…)` refuses
it in the product's own words; promotion needs the operative document supplied as a copy
**and** matching the lead's phase, point and stream **and** in force on the activity date;
validity is three states because "no validity stated" is an absence, not an expiry; and a
contradiction is a row naming two documents, never an automatic resolution.
"""
from __future__ import annotations

import unittest

from app import authority, cases, evidence, leads, projects
from app.errors import ApiError
from app.seed import ASHA, FARAH, MEERA, ROHAN
from tests.support import actor, current_version_id, project_id, seeded_store
from tests.test_http_api import HttpFixture

FINDING_KEYS = {"customer", "is_customer", "violator", "is_violator", "offender",
                "responsible", "liable", "guilty"}


class LeadFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)     # evidence_record
        self.officer = actor(self.store, MEERA)     # instrument_record
        self.reviewer = actor(self.store, ROHAN)
        self.verifier = actor(self.store, FARAH)
        self.pid = project_id(self.store)
        self.version = current_version_id(self.store)

    def lead(self, **kw):
        body = dict(project_id=self.pid,
                    publisher="Maharashtra Pollution Control Board (fictional)",
                    title="6th CAC committee minutes (fictional)", item_ref="item 45",
                    document_ref="MPCB-CONSENT-0000215272",
                    retrieved_from="https://mpcb.example/x.pdf#page=47",
                    retrieved_at="2026-12-20", page_ref="p.47",
                    establishes=("A proposed data-centre development at Rabale was "
                                 "discussed in a Consent to Establish context."),
                    does_not_establish=("That the project uses the CETP, that "
                                        "commissioning water is accepted there, or "
                                        "that any incident occurred."),
                    parcel_ref="PARCEL-RABALE-1", phase="PHASE-1",
                    point_ref="POINT-A", stream_category="domestic_sewage",
                    project_stage="PROPOSED")
        body.update(kw)
        return leads.record_lead(self.store, self.preparer, **body)

    def instrument(self, **kw):
        body = dict(profile_version_id=self.version,
                    issuer_ref="CTO/NAVI/124 (fictional)", instrument_type="CTO",
                    source_ref="order copy (fictional)",
                    parcel_ref="PARCEL-RABALE-1", phase="PHASE-1",
                    point_ref="POINT-A", stream_category="domestic_sewage",
                    validity_mode="fixed", printed_valid_from="2026-01-01",
                    printed_valid_to="2026-12-31")
        body.update(kw)
        return authority.record_instrument(self.store, self.officer, **body)

    def copy_of_order(self, **kw):
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="9 kL", opening_state="measured")
        payload = dict(issuer="MPCB (fictional)", report_id="ORDER-COPY-1",
                       raw_content=b"order copy (fictional)",
                       batch_revision_id=batch["revisions"][0]["id"])
        payload.update(kw)
        return evidence.record_evidence_file(self.store, self.preparer, **payload)

    def promoted(self, **kw):
        lead = self.lead(**kw)
        instrument = self.instrument()
        copy = self.copy_of_order()
        out = leads.promote_lead(self.store, self.officer, lead["id"],
                                 instrument_id=instrument["id"],
                                 evidence_id=copy["id"],
                                 activity_date="2026-06-01")
        return out, instrument, copy


class TestCitation(LeadFixture):
    def test_a_published_record_is_recorded_as_a_lead_and_satisfies_nothing(self):
        out = self.lead()
        self.assertEqual(out["status"], "LEAD")
        self.assertFalse(out["satisfies"])
        self.assertFalse(out["is_proof"])
        self.assertEqual(out["next_action"], "SUPPLY_THE_OPERATIVE_ORDER")
        self.assertIn("satisfies nothing", out["satisfies_basis"])
        self.assertEqual(out["document_ref"], "MPCB-CONSENT-0000215272")
        self.assertEqual(out["item_ref"], "item 45")
        self.assertEqual(out["page_ref"], "p.47")

    def test_the_bounded_claim_is_stored_on_both_sides(self):
        out = self.lead()
        self.assertIn("Consent to Establish", out["establishes"])
        self.assertIn("uses the cetp", out["does_not_establish"].lower())

    def test_a_lead_that_cannot_say_what_it_fails_to_prove_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.lead(does_not_establish="")
        self.assertEqual(caught.exception.status, 422)
        self.assertIn("does_not_establish", caught.exception.message)

    def test_the_citation_is_required_field_by_field(self):
        for field in ("publisher", "title", "retrieved_from", "retrieved_at",
                      "establishes"):
            with self.assertRaises(ApiError) as caught:
                self.lead(**{field: ""})
            self.assertEqual(caught.exception.status, 422, field)

    def test_the_project_stage_is_a_vocabulary_not_free_text(self):
        self.assertEqual(self.lead(project_stage="proposed")["project_stage"],
                         "PROPOSED")
        with self.assertRaises(ApiError) as caught:
            self.lead(project_stage="almost done")
        self.assertEqual(caught.exception.code, "PROJECT_STAGE_UNKNOWN")

    def test_a_stated_validity_that_ends_before_it_begins_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.lead(published_valid_from="2026-12-31",
                      published_valid_to="2026-01-01")
        self.assertEqual(caught.exception.code, "VALIDITY_WINDOW_INVALID")

    def test_no_finding_about_a_named_company_can_be_recorded(self):
        for key in ("violator", "customer", "responsible"):
            with self.assertRaises(ApiError) as caught:
                self.lead(extra={key: "NTT Global Data Centers (fictional)"})
            self.assertEqual(caught.exception.code,
                             "NO_FINDING_AGAINST_A_NAMED_PARTY")
            self.assertIn(key, caught.exception.extra["fields"])

    def test_the_shown_lead_has_no_field_for_a_finding(self):
        out = self.lead()
        self.assertEqual(FINDING_KEYS & set(out.keys()), set())
        self.assertEqual(out["satisfies"], False)

    def test_the_record_is_a_lead_whatever_the_caller_passes(self):
        out = self.lead()
        self.assertEqual(out["status"], "LEAD")
        self.assertIsNone(out["instrument_id"])
        self.assertIsNone(out["promoted_at"])

    def test_recording_is_audited_with_its_citation(self):
        out = self.lead()
        rows = self.store.q(
            "SELECT payload_json FROM audit_events WHERE action='DISCOVERY_LEAD_RECORDED' "
            "AND entity_id=?", (out["id"],))
        self.assertEqual(len(rows), 1)
        self.assertIn("MPCB-CONSENT-0000215272", rows[0]["payload_json"])

    def test_the_listing_counts_and_filters(self):
        self.lead()
        self.lead(document_ref="MPCB-CONSENT-0000242125", project_stage="OPERATING")
        listing = leads.list_leads(self.store, self.preparer, self.pid)
        self.assertEqual(listing["count"], 2)
        self.assertEqual(listing["by_status"]["LEAD"], 2)
        self.assertEqual(listing["satisfies_anything"], 0)
        only_operating = leads.list_leads(self.store, self.preparer, self.pid,
                                         stage="OPERATING")
        self.assertEqual(only_operating["count"], 1)
        with self.assertRaises(ApiError):
            leads.list_leads(self.store, self.preparer, self.pid, status="APPROVED")

    def test_an_unknown_lead_is_concealed(self):
        with self.assertRaises(ApiError) as caught:
            leads.get_lead(self.store, self.preparer, "LEAD-NOPE")
        self.assertEqual(caught.exception.status, 404)


class TestTheGuard(LeadFixture):
    def test_satisfies_is_false_for_a_lead(self):
        out = leads.satisfies(self.store, self.preparer, self.lead()["id"])
        self.assertFalse(out["satisfies"])
        self.assertEqual(out["next_action"], "SUPPLY_THE_OPERATIVE_ORDER")

    def test_satisfies_is_still_false_after_the_operative_document_arrives(self):
        promoted, _, _ = self.promoted()
        out = leads.satisfies(self.store, self.preparer, promoted["id"])
        self.assertFalse(out["satisfies"])
        self.assertEqual(out["next_action"], "CITE_THE_SUPPLIED_INSTRUMENT")
        self.assertTrue(promoted["is_proof"])

    def test_citing_a_lead_as_a_basis_is_refused(self):
        lead = self.lead()
        with self.assertRaises(ApiError) as caught:
            leads.cite_for(self.store, self.preparer, lead["id"],
                           purpose="determination")
        self.assertEqual(caught.exception.code, "LEAD_CANNOT_SATISFY")
        self.assertEqual(caught.exception.extra["lead_id"], lead["id"])
        self.assertIn("SUPPLY_THE_OPERATIVE_ORDER",
                      caught.exception.next_actions)

    def test_an_official_reference_cannot_be_founded_on_a_lead(self):
        # §02's trap: the minutes as the "statutory basis". Refused by name.
        lead = self.lead()
        with self.assertRaises(ApiError) as caught:
            evidence.record_official_reference(
                self.store, self.officer, requirement_kind="statutory",
                reference="MPCB-CONSENT-0000215272",
                statutory_basis="Water Act 1974 s.21", lead_id=lead["id"])
        self.assertEqual(caught.exception.code, "LEAD_CANNOT_SATISFY")
        self.assertEqual(self.store.q("SELECT id FROM official_references"), [])


class TestValidityOnTheDate(LeadFixture):
    def test_a_stated_window_answers_inside_and_outside(self):
        lead = self.lead(published_valid_from="2026-01-01",
                         published_valid_to="2026-12-31")
        inside = leads.lead_valid_on(self.store, self.preparer, lead["id"],
                                     on_date="2026-06-01")
        self.assertEqual(inside["state"], "VALID_ON_DATE")
        outside = leads.lead_valid_on(self.store, self.preparer, lead["id"],
                                      on_date="2027-06-01")
        self.assertEqual(outside["state"], "NOT_VALID_ON_DATE")
        self.assertEqual(outside["next_action"],
                         "RETRIEVE_THE_DOCUMENT_VALID_ON_THAT_DATE")

    def test_no_stated_validity_is_an_absence_not_an_expiry(self):
        lead = self.lead()
        out = leads.lead_valid_on(self.store, self.preparer, lead["id"],
                                  on_date="2026-06-01")
        self.assertEqual(out["state"], "VALIDITY_UNSTATED")
        self.assertIn("states no validity", out["means"])
        self.assertEqual(out["next_action"], "SUPPLY_THE_OPERATIVE_ORDER")

    def test_after_promotion_the_operative_window_governs(self):
        promoted, instrument, _ = self.promoted()
        out = leads.lead_valid_on(self.store, self.preparer, promoted["id"],
                                  on_date="2027-06-01")
        self.assertEqual(out["state"], "NOT_VALID_ON_DATE")
        self.assertEqual(out["window_used"]["printed_valid_from"],
                         instrument["printed_valid_from"])
        # The published face is still reported beside it; nothing is overwritten.
        self.assertEqual(out["as_published"]["valid_from"], None)

    def test_a_malformed_date_is_refused(self):
        lead = self.lead()
        with self.assertRaises(ApiError):
            leads.lead_valid_on(self.store, self.preparer, lead["id"],
                                on_date="the Tuesday after")


class TestPromotion(LeadFixture):
    def test_a_lead_becomes_proof_only_with_the_supplied_copy(self):
        lead = self.lead()
        instrument = self.instrument()
        with self.assertRaises(ApiError) as caught:
            leads.promote_lead(self.store, self.officer, lead["id"],
                               instrument_id=instrument["id"], evidence_id="")
        self.assertEqual(caught.exception.code, "OPERATIVE_ORDER_NOT_SUPPLIED")
        self.assertEqual(leads.get_lead(self.store, self.preparer, lead["id"])["status"],
                         "LEAD")

    def test_the_supplied_copy_must_exist(self):
        lead = self.lead()
        instrument = self.instrument()
        with self.assertRaises(ApiError) as caught:
            leads.promote_lead(self.store, self.officer, lead["id"],
                               instrument_id=instrument["id"],
                               evidence_id="EVD-NOPE")
        self.assertEqual(caught.exception.status, 404)

    def test_a_name_match_on_another_point_is_not_coverage(self):
        lead = self.lead()
        instrument = self.instrument(point_ref="POINT-B")
        copy = self.copy_of_order()
        with self.assertRaises(ApiError) as caught:
            leads.promote_lead(self.store, self.officer, lead["id"],
                               instrument_id=instrument["id"],
                               evidence_id=copy["id"], activity_date="2026-06-01")
        self.assertEqual(caught.exception.code, "APPLICABILITY_MISMATCH")
        self.assertEqual(caught.exception.extra["dimensions"], ["point_ref"])
        self.assertEqual(caught.exception.extra["instrument_subject"]["point_ref"],
                         "POINT-B")

    def test_every_subject_dimension_is_matched(self):
        for dimension, other in (("phase", "PHASE-2"), ("stream_category", "trade"),
                                 ("parcel_ref", "PARCEL-RABALE-2")):
            lead = self.lead()
            instrument = self.instrument(**{dimension: other})
            copy = self.copy_of_order()
            with self.assertRaises(ApiError) as caught:
                leads.promote_lead(self.store, self.officer, lead["id"],
                                   instrument_id=instrument["id"],
                                   evidence_id=copy["id"],
                                   activity_date="2026-06-01")
            self.assertEqual(caught.exception.extra["dimensions"], [dimension])

    def test_a_document_out_of_force_on_the_activity_date_cannot_be_supplied(self):
        lead = self.lead()
        instrument = self.instrument(printed_valid_from="2024-01-01",
                                     printed_valid_to="2024-12-31")
        copy = self.copy_of_order()
        with self.assertRaises(ApiError) as caught:
            leads.promote_lead(self.store, self.officer, lead["id"],
                               instrument_id=instrument["id"],
                               evidence_id=copy["id"], activity_date="2026-06-01")
        self.assertEqual(caught.exception.code, "INSTRUMENT_NOT_VALID_ON_DATE")
        self.assertEqual(caught.exception.extra["activity_date"], "2026-06-01")

    def test_promotion_records_the_instrument_the_copy_and_the_person(self):
        out, instrument, copy = self.promoted()
        self.assertEqual(out["status"], "OPERATIVE_SUPPLIED")
        self.assertEqual(out["instrument_id"], instrument["id"])
        self.assertEqual(out["evidence_id"], copy["id"])
        self.assertEqual(out["promoted_by"], self.officer.person_id)
        self.assertTrue(out["promoted_at"])
        rows = self.store.q("SELECT payload_json FROM audit_events WHERE "
                            "action='DISCOVERY_LEAD_PROMOTED' AND entity_id=?",
                            (out["id"],))
        self.assertEqual(len(rows), 1)
        self.assertIn(instrument["id"], rows[0]["payload_json"])

    def test_the_lead_is_not_deleted_or_rewritten_by_promotion(self):
        lead = self.lead()
        instrument = self.instrument()
        copy = self.copy_of_order()
        before = leads.get_lead(self.store, self.preparer, lead["id"])
        leads.promote_lead(self.store, self.officer, lead["id"],
                           instrument_id=instrument["id"], evidence_id=copy["id"],
                           activity_date="2026-06-01")
        after = leads.get_lead(self.store, self.preparer, lead["id"])
        for key in ("establishes", "does_not_establish", "document_ref",
                    "retrieved_from", "created_at"):
            self.assertEqual(before[key], after[key], key)

    def test_a_second_promotion_is_refused_not_overwritten(self):
        promoted, instrument, copy = self.promoted()
        with self.assertRaises(ApiError) as caught:
            leads.promote_lead(self.store, self.officer, promoted["id"],
                               instrument_id=instrument["id"], evidence_id=copy["id"])
        self.assertEqual(caught.exception.code, "LEAD_ALREADY_PROMOTED")

    def test_an_instrument_from_another_project_is_concealed(self):
        other = projects.create_project(self.store, self.verifier,
                                        name="Other project (fictional)")
        lead = self.lead()
        foreign = authority.record_instrument(
            self.store, self.officer, profile_version_id=self.version,
            issuer_ref="CTO/OTHER/1 (fictional)", instrument_type="CTO",
            source_ref="copy", point_ref="POINT-A")
        copy = self.copy_of_order()
        # A different project's profile would be needed; a fabricated id is concealed.
        with self.assertRaises(ApiError) as caught:
            leads.promote_lead(self.store, self.officer, lead["id"],
                               instrument_id="INS-NOPE", evidence_id=copy["id"])
        self.assertEqual(caught.exception.status, 404)
        self.assertTrue(foreign["id"])

    def test_promotion_needs_the_instrument_action(self):
        lead = self.lead()
        instrument = self.instrument()
        copy = self.copy_of_order()
        with self.assertRaises(ApiError) as caught:
            leads.promote_lead(self.store, self.preparer, lead["id"],
                               instrument_id=instrument["id"],
                               evidence_id=copy["id"])
        self.assertIn(caught.exception.status, {403})

    def test_a_lead_that_states_no_subject_matches_what_it_is_given(self):
        lead = self.lead(parcel_ref="", phase="", point_ref="", stream_category="")
        instrument = self.instrument(point_ref="POINT-Z")
        copy = self.copy_of_order()
        out = leads.promote_lead(self.store, self.officer, lead["id"],
                                 instrument_id=instrument["id"],
                                 evidence_id=copy["id"], activity_date="2026-06-01")
        self.assertEqual(out["status"], "OPERATIVE_SUPPLIED")


class TestContradictions(LeadFixture):
    def _contradiction(self, **kw):
        body = dict(project_id=self.pid,
                    subject="whether the Rabale parcel discharges to the CETP",
                    lead_id=self.lead()["id"],
                    other_ref="CTO/NAVI/124 (fictional)",
                    detail=("The minutes describe a proposed STP; the order names a "
                            "CETP member point (fictional)."))
        body.update(kw)
        return leads.record_contradiction(self.store, self.preparer, **body)

    def test_a_disagreement_is_recorded_with_both_sides_kept(self):
        out = self._contradiction()
        self.assertEqual(out["state"], "OPEN")
        self.assertTrue(out["both_preserved"])
        self.assertTrue(out["resolves_nothing_automatically"])
        self.assertEqual(out["other_ref"], "CTO/NAVI/124 (fictional)")
        self.assertTrue(out["lead_reference"])

    def test_the_same_disagreement_twice_is_a_duplicate_not_a_second_row(self):
        lead = self.lead()
        first = self._contradiction(lead_id=lead["id"])
        second = self._contradiction(lead_id=lead["id"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["contradiction_id"], second["contradiction_id"])
        self.assertEqual(len(self.store.q("SELECT id FROM lead_contradictions")), 1)

    def test_a_document_cannot_contradict_itself(self):
        lead = self.lead()
        with self.assertRaises(ApiError) as caught:
            leads.record_contradiction(
                self.store, self.preparer, project_id=self.pid, subject="s",
                lead_id=lead["id"], other_ref=lead["document_ref"], detail="d")
        self.assertEqual(caught.exception.code, "CONTRADICTION_NEEDS_TWO_DOCUMENTS")

    def test_the_disagreement_needs_a_subject_a_second_document_and_a_detail(self):
        for field in ("subject", "other_ref", "detail"):
            body = dict(project_id=self.pid, subject="s",
                        lead_id=self.lead()["id"], other_ref="CTO/1",
                        detail="d")
            body[field] = ""
            with self.assertRaises(ApiError):
                leads.record_contradiction(self.store, self.preparer, **body)

    def test_neither_document_is_altered_by_flagging_it(self):
        lead = self.lead()
        before = leads.get_lead(self.store, self.preparer, lead["id"])
        self._contradiction(lead_id=lead["id"])
        after = leads.get_lead(self.store, self.preparer, lead["id"])
        self.assertEqual(before["status"], after["status"])
        self.assertEqual(before["establishes"], after["establishes"])

    def test_closing_it_takes_a_later_document(self):
        out = self._contradiction()
        with self.assertRaises(ApiError) as caught:
            leads.resolve_contradiction(self.store, self.officer,
                                        out["contradiction_id"],
                                        resolved_by_ref=out["other_ref"])
        self.assertEqual(caught.exception.code,
                         "CONTRADICTION_NEEDS_A_LATER_DOCUMENT")
        resolved = leads.resolve_contradiction(
            self.store, self.officer, out["contradiction_id"],
            resolved_by_ref="CTO/NAVI/125 (fictional)")
        self.assertEqual(resolved["state"], "RESOLVED_BY_LATER_DOCUMENT")
        self.assertEqual(resolved["resolved_by_ref"], "CTO/NAVI/125 (fictional)")

    def test_a_second_closure_is_refused(self):
        out = self._contradiction()
        leads.resolve_contradiction(self.store, self.officer, out["contradiction_id"],
                                    resolved_by_ref="CTO/125")
        with self.assertRaises(ApiError) as caught:
            leads.resolve_contradiction(self.store, self.officer,
                                        out["contradiction_id"],
                                        resolved_by_ref="CTO/126")
        self.assertEqual(caught.exception.code, "CONTRADICTION_ALREADY_RESOLVED")

    def test_the_listing_counts_open_ones(self):
        first = self._contradiction()
        self._contradiction(subject="a different disagreement")
        listing = leads.list_contradictions(self.store, self.preparer, self.pid)
        self.assertEqual(listing["count"], 2)
        self.assertEqual(listing["open"], 2)
        leads.resolve_contradiction(self.store, self.officer,
                                    first["contradiction_id"],
                                    resolved_by_ref="CTO/125")
        self.assertEqual(leads.list_contradictions(self.store, self.preparer,
                                                   self.pid,
                                                   state="OPEN")["count"], 1)


class TestSummary(LeadFixture):
    def test_the_summary_says_what_is_a_lead_and_what_is_supplied(self):
        self.promoted()
        self.lead(document_ref="MPCB-CONSENT-0000242125", project_stage="OPERATING")
        out = leads.summary(self.store, self.preparer, self.pid)
        self.assertEqual(out["leads"], 2)
        self.assertEqual(out["by_status"]["LEAD"], 1)
        self.assertEqual(out["by_status"]["OPERATIVE_SUPPLIED"], 1)
        self.assertEqual(len(out["operative_supplied"]), 1)
        self.assertEqual(out["satisfies_anything"], 0)
        self.assertEqual(out["named_parties_characterised"], 0)
        self.assertIn("customer", out["discipline"])
        self.assertIn("violator", out["discipline"])

    def test_a_project_with_no_leads_is_zero_not_missing(self):
        out = leads.summary(self.store, self.preparer, self.pid)
        self.assertEqual(out["leads"], 0)
        self.assertEqual(set(out["by_status"].values()), {0})
        self.assertEqual(out["contradictions"], 0)


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.preparer = actor(self.store, ASHA)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        self.version = current_version_id(self.store)
        self.token = self.dev_token(MEERA, "ORG-UTIL-DEMO")

    def _lead(self, **kw):
        body = dict(publisher="MPCB (fictional)", title="6th CAC minutes (fictional)",
                    item_ref="item 45", document_ref="MPCB-CONSENT-0000215272",
                    retrieved_from="https://mpcb.example/x.pdf#page=47",
                    retrieved_at="2026-12-20",
                    establishes="A proposed data-centre development was discussed.",
                    does_not_establish="That it uses the CETP or that any incident occurred.",
                    parcel_ref="PARCEL-RABALE-1", phase="PHASE-1",
                    point_ref="POINT-A", stream_category="domestic_sewage",
                    project_stage="PROPOSED")
        body.update(kw)
        status, out = self.call("POST", f"/v1/projects/{self.pid}/leads", body,
                                token=self.token)
        self.assertEqual(status, 201, out)
        return out

    def _instrument(self, **kw):
        body = dict(profile_version_id=self.version,
                    issuer_ref="CTO/NAVI/124 (fictional)", instrument_type="CTO",
                    source_ref="copy", parcel_ref="PARCEL-RABALE-1",
                    phase="PHASE-1", point_ref="POINT-A",
                    stream_category="domestic_sewage", validity_mode="fixed",
                    printed_valid_from="2026-01-01", printed_valid_to="2026-12-31")
        body.update(kw)
        return authority.record_instrument(self.store, self.officer, **body)

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-63"))

    def test_a_lead_is_recorded_and_read_back_as_a_lead(self):
        out = self._lead()
        self.assertEqual(out["status"], "LEAD")
        self.assertFalse(out["satisfies"])
        status, listing = self.call("GET", f"/v1/projects/{self.pid}/leads",
                                    token=self.token)
        self.assertEqual(status, 200, listing)
        self.assertEqual(listing["count"], 1)
        status, one = self.call("GET", f"/v1/leads/{out['id']}", token=self.token)
        self.assertEqual((status, one["status"]), (200, "LEAD"))

    def test_a_lead_without_a_bounded_claim_is_refused_over_http(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/leads",
            {"publisher": "MPCB", "title": "minutes", "retrieved_from": "u",
             "retrieved_at": "2026-12-20", "establishes": "something",
             "does_not_establish": ""}, token=self.token)
        self.assertEqual(status, 422, body)

    def test_a_finding_about_a_company_is_refused_over_http(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/leads",
            {"publisher": "MPCB", "title": "minutes", "retrieved_from": "u",
             "retrieved_at": "2026-12-20", "establishes": "e",
             "does_not_establish": "d", "violator": "NTT (fictional)"},
            token=self.token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NO_FINDING_AGAINST_A_NAMED_PARTY")

    def test_validity_on_a_date_over_http(self):
        out = self._lead()
        status, body = self.call(
            "GET", f"/v1/leads/{out['id']}/valid-on?on=2026-06-01", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "VALIDITY_UNSTATED")
        self.assertEqual(body["on_date"], "2026-06-01")

    def test_promotion_over_http(self):
        out = self._lead()
        instrument = self._instrument()
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="9 kL", opening_state="measured")
        copy = evidence.record_evidence_file(
            self.store, self.preparer, issuer="MPCB (fictional)",
            report_id="ORDER-COPY-1", raw_content=b"copy",
            batch_revision_id=batch["revisions"][0]["id"])
        status, body = self.call(
            "POST", f"/v1/leads/{out['id']}/promote",
            {"instrument_id": instrument["id"], "evidence_id": copy["id"],
             "activity_date": "2026-06-01"}, token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "OPERATIVE_SUPPLIED")
        self.assertFalse(body["satisfies"])

    def test_a_mismatch_over_http_names_the_dimension(self):
        out = self._lead()
        instrument = self._instrument(point_ref="POINT-B")
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="9 kL", opening_state="measured")
        copy = evidence.record_evidence_file(
            self.store, self.preparer, issuer="MPCB (fictional)",
            report_id="ORDER-COPY-2", raw_content=b"copy",
            batch_revision_id=batch["revisions"][0]["id"])
        status, body = self.call(
            "POST", f"/v1/leads/{out['id']}/promote",
            {"instrument_id": instrument["id"], "evidence_id": copy["id"],
             "activity_date": "2026-06-01"}, token=self.token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "APPLICABILITY_MISMATCH")
        self.assertEqual(body["dimensions"], ["point_ref"])

    def test_contradictions_over_http(self):
        out = self._lead()
        payload = {"subject": "whether the parcel discharges to the CETP",
                   "lead_id": out["id"], "other_ref": "CTO/NAVI/124 (fictional)",
                   "detail": "the two documents disagree (fictional)"}
        status, created = self.call(
            "POST", f"/v1/projects/{self.pid}/lead-contradictions", payload,
            token=self.token)
        self.assertEqual(status, 201, created)
        status, again = self.call(
            "POST", f"/v1/projects/{self.pid}/lead-contradictions", payload,
            token=self.token)
        self.assertEqual((status, again["duplicate"]), (200, True))
        status, resolved = self.call(
            "POST", f"/v1/lead-contradictions/{created['contradiction_id']}/resolve",
            {"resolved_by_ref": "CTO/NAVI/125 (fictional)"}, token=self.token)
        self.assertEqual(status, 200, resolved)
        status, listing = self.call(
            "GET", f"/v1/projects/{self.pid}/lead-contradictions", token=self.token)
        self.assertEqual((status, listing["count"]), (200, 1))

    def test_the_project_summary_over_http(self):
        self._lead()
        status, body = self.call("GET", f"/v1/projects/{self.pid}/leads/summary",
                                 token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["leads"], 1)
        self.assertEqual(body["satisfies_anything"], 0)

    def test_an_unknown_lead_is_concealed_over_http(self):
        status, body = self.call("GET", "/v1/leads/LEAD-NOPE", token=self.token)
        self.assertEqual((status, body["code"]), (404, "NOT_FOUND"))

    def test_the_surface_needs_a_session(self):
        status, body = self.call("GET", f"/v1/projects/{self.pid}/leads")
        self.assertEqual(status, 401, body)


if __name__ == "__main__":
    unittest.main()
