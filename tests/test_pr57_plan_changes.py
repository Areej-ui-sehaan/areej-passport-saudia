"""PR-57 — a change of plan as a first-class business outcome (Delivery Plan §01).

§01's last sentence asks for two outcomes to be recorded as valid business ones: a
refusal and a change of plan. The refusal half has been a decision intent since
PR-16/17. This suite is about the second half, and about the line the PRD draws around
it (§25): *"Do not label a mitigated case as evidence for the original proposal."*

So these tests ask four things of every change: is the plan it answers *cited* rather
than pointed at; does the record state only what its kind means; is what the record
cannot prove *named* instead of assumed; and does the case stop being presented as
evidence for the plan it no longer follows — without the change ever becoming a
decision, a status or a rewrite of the sealed packet.
"""
from __future__ import annotations

import unittest
from datetime import timedelta

from app import (actuals, cases, evidence, plan_changes, projects, register, signing,
                 status, submissions)
from app.errors import ApiError
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, ROHAN, UTIL_ORG
from app.util import iso_z, now_dt
from tests.support import actor, project_id, seeded_store
from tests.test_http_pr24 import Pr24HttpFixture

DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"
DESK = "Utility review desk (fictional)"
CORE = ("status", "meaning", "reason_codes", "display_mode", "presented_as")


class PlanFixture(unittest.TestCase):
    """A case sealed and dispatched with one evidence artefact, and a reviewer."""

    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.records = actor(self.store, KABIR)
        self.pid = project_id(self.store)
        self.set_parties()
        self.batch, self.rev, self.evidence_id = self.build_case()
        self.sub = self.dispatch()

    # -- fixture ---------------------------------------------------------
    def set_parties(self):
        for role, org in (("ehs_lead", EPC_ORG),
                          ("consent_holder", "ORG-DEV-DEMO")):
            projects.set_party(self.store, self.admin, self.pid, role, {
                "organisation_id": org,
                "legal_name_snapshot": "Konkan Data Estates LLP (fictional)"
                if role == "consent_holder" else "",
                "delegation_ref": DELEGATION})

    def build_case(self, litres="12 kL"):
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=self.pid,
                                   opening_litres_raw=litres,
                                   opening_state="measured")
        rev = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=rev,
                           raw=litres, state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=rev, assertion="none")
        artefact = evidence.record_evidence_file(
            self.store, self.preparer, issuer="Lab (fictional)",
            report_id=f"RPT-{batch['id']}", raw_content=b"certificate body",
            media_type="text/plain", batch_revision_id=rev,
            scan_status="cleared")
        return batch, rev, artefact["id"]

    def dispatch(self):
        sub = submissions.seal_revision(self.store, self.preparer,
                                        revision_id=self.rev, destination=DESK)
        return submissions.record_dispatch(self.store, self.preparer, sub["id"],
                                           dispatch_ref="DSP-1 (fictional)")

    # -- helpers ---------------------------------------------------------
    def change(self, **kwargs):
        kwargs.setdefault("kind", "DIVERTED")
        kwargs.setdefault("batch_id", self.batch["id"])
        kwargs.setdefault("reason", "The utility asked for a diversion "
                                    "(fictional)")
        kwargs.setdefault("decided_by_org", UTIL_ORG)
        return plan_changes.record_change(self.store, self.preparer, **kwargs)

    def diverted(self, **kwargs):
        kwargs.setdefault("kind", "DIVERTED")
        kwargs.setdefault("new_destination", "Outfall B (fictional)")
        return self.change(**kwargs)

    def refusal(self, **kwargs):
        kwargs.setdefault("kind", "DIVERTED")
        with self.assertRaises(ApiError) as caught:
            self.change(**kwargs)
        return caught.exception

    def activity(self, *, started_at=None, route="INDUSTRIAL_NETWORK",
                 receiving_point="P-2", deviations=""):
        return actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            bucket="network", quantity_raw="12 kL",
            started_at=started_at or iso_z(now_dt() - timedelta(hours=6)),
            route=route, receiving_point=receiving_point,
            source_ref=f"LOG-{route}", deviations_text=deviations)

    def authorisation(self, **kwargs):
        kwargs.setdefault("intent", "EXTERNAL_AUTHORISATION")
        kwargs.setdefault("issuer_org_id", ISSUER_ORG)
        kwargs.setdefault("external_ref", "UTL/AUTH/1 (fictional)")
        return signing.record_decision(self.store, self.reviewer,
                                       revision_id=self.rev, **kwargs)

    def count(self, table) -> int:
        return self.store.q1(f"SELECT COUNT(*) AS c FROM {table}")["c"]

    def core_status(self, batch_id=None):
        out = status.compute_status(self.store, self.preparer,
                                    batch_id or self.batch["id"])
        return {key: out[key] for key in CORE}


class ThePlanIsCited(PlanFixture):
    def test_the_change_cites_the_sealed_plan_it_answers(self):
        out = self.diverted()
        plotted = out["planned"]["citation"]
        self.assertEqual(out["manifest_digest"], self.sub["manifest_digest"])
        self.assertEqual(out["submission_id"], self.sub["id"])
        self.assertEqual(plotted["destination"], DESK)
        self.assertEqual(plotted["route"], "INDUSTRIAL_NETWORK")
        self.assertEqual(plotted["receiving_point"], "P-2")
        self.assertEqual(plotted["quantity"]["raw"], "12 kL")
        self.assertEqual(plotted["quantity"]["litres"], "12000")
        self.assertEqual(plotted["evidence_ids"], [self.evidence_id])
        self.assertEqual(out["planned"]["litres"], "12000")

    def test_the_sealed_packet_is_not_rewritten(self):
        before = dict(self.store.q1("SELECT * FROM submissions WHERE id=?",
                                    (self.sub["id"],)))
        revisions = self.count("batch_revisions")
        self.diverted()
        after = dict(self.store.q1("SELECT * FROM submissions WHERE id=?",
                                   (self.sub["id"],)))
        self.assertEqual(before["manifest_digest"], after["manifest_digest"])
        self.assertEqual(before["manifest_json"], after["manifest_json"])
        self.assertEqual(before["destination"], after["destination"])
        self.assertEqual(self.count("batch_revisions"), revisions)
        self.assertEqual(submissions.get_submission(
            self.store, self.preparer, self.sub["id"])["manifest_digest"],
            self.sub["manifest_digest"])

    def test_a_citation_does_not_drift_when_the_case_gains_a_revision(self):
        out = self.diverted()
        cases.add_revision(self.store, self.preparer, batch_id=self.batch["id"],
                           kind="administrative",
                           change_reason="a later correction (fictional)")
        again = plan_changes.get_change(self.store, self.preparer,
                                        out["change_id"])
        self.assertEqual(again["planned"]["citation"],
                         out["planned"]["citation"])
        self.assertFalse(again["plan_revision_is_current"])
        self.assertIn("PLAN_STATED_ON_AN_EARLIER_REVISION",
                      [flag["code"] for flag in again["flags"]])

    def test_a_case_without_a_sealed_packet_has_no_plan_to_cite(self):
        batch, rev, _ = self.build_case()
        with self.assertRaises(ApiError) as caught:
            plan_changes.record_change(
                self.store, self.preparer, batch_id=batch["id"], kind="DIVERTED",
                new_destination="Outfall B (fictional)", reason="x",
                decided_by_org=UTIL_ORG)
        self.assertEqual(caught.exception.code, "NO_SEALED_PACKET")
        self.assertEqual(caught.exception.next_actions, ["SEAL_THE_PACKET"])


class WhatEachKindMeans(PlanFixture):
    def test_a_diversion_needs_somewhere_to_have_gone(self):
        error = self.refusal(kind="DIVERTED")
        self.assertEqual(error.code, "PLAN_CHANGE_INCOMPLETE")
        self.assertEqual(error.extra["required_fields"],
                         ["new_destination", "new_route", "new_receiving_point"])

    def test_a_reschedule_needs_a_date_and_a_date_is_a_calendar_date(self):
        self.assertEqual(self.refusal(kind="RESCHEDULED", new_destination="").code,
                         "PLAN_CHANGE_INCOMPLETE")
        error = self.refusal(kind="RESCHEDULED", new_destination="",
                             new_on="next Tuesday")
        self.assertEqual(error.code, "PLAN_CHANGE_DATE_NOT_A_DATE")
        out = self.change(kind="RESCHEDULED", new_destination="",
                          new_on="2027-01-09")
        self.assertEqual(out["new"]["on"], "2027-01-09")
        self.assertEqual(out["plan_status"], "CHANGED")

    def test_a_quantity_revision_parses_a_volume_and_refuses_a_rate(self):
        out = self.change(kind="QUANTITY_REVISED", new_quantity_raw="1,20,000 L")
        self.assertEqual(out["new"]["quantity"]["litres"], "120000")
        self.assertEqual(out["new"]["quantity_delta"]["direction"], "increase")
        rate = self.refusal(kind="QUANTITY_REVISED", new_quantity_raw="120 KLD")
        self.assertEqual(rate.code, "PLAN_CHANGE_QUANTITY_IS_A_RATE")
        zero = self.refusal(kind="QUANTITY_REVISED", new_quantity_raw="0 L")
        self.assertEqual(zero.code, "PLAN_CHANGE_QUANTITY_IS_ZERO")

    def test_an_abandonment_refuses_a_new_destination(self):
        error = self.refusal(kind="ABANDONED", new_destination="Outfall B")
        self.assertEqual(error.code, "PLAN_CHANGE_HAS_UNEXPECTED_FIELD")
        self.assertEqual(error.extra["allowed"], [])
        out = self.change(kind="ABANDONED", new_destination="",
                          reason="Commissioning was cancelled (fictional)")
        self.assertEqual(out["plan_status"], "ABANDONED")
        self.assertEqual(out["presentation_basis"], "NO_DISCHARGE")
        self.assertFalse(out["evidence_for_original_plan"])
        plan = plan_changes.effective_plan(self.store, self.preparer,
                                           self.batch["id"])
        self.assertIsNone(plan["effective_plan"]["quantity"])

    def test_a_reversion_restores_the_sealed_plan_without_erasing_the_change(self):
        first = self.diverted()
        out = self.change(kind="REVERTED_TO_PLAN", new_destination="",
                          reason="The diversion was cancelled (fictional)")
        self.assertEqual(out["plan_status"], "AS_SEALED")
        self.assertEqual(out["presentation_basis"], "SEALED_PLAN")
        self.assertTrue(out["evidence_for_original_plan"])
        history = plan_changes.get_change(self.store, self.preparer,
                                          first["change_id"])
        self.assertEqual(history["state"], "SUPERSEDED")
        self.assertEqual(history["superseded_by_change_id"], out["change_id"])
        self.assertIn("CHANGE_SUPERSEDED",
                      [flag["code"] for flag in history["flags"]])

    def test_nothing_is_in_force_to_revert(self):
        error = self.refusal(kind="REVERTED_TO_PLAN", new_destination="")
        self.assertEqual(error.code, "NOTHING_TO_REVERT")

    def test_a_change_that_changes_nothing_is_refused(self):
        error = self.refusal(kind="DIVERTED", new_destination=DESK)
        self.assertEqual(error.code, "PLAN_CHANGE_IS_A_NO_CHANGE")
        reschedule = self.refusal(kind="RESCHEDULED", new_destination="",
                                  planned_on="2027-01-09", new_on="2027-01-09")
        self.assertEqual(reschedule.code, "PLAN_CHANGE_IS_A_NO_CHANGE")
        quantity = self.refusal(kind="QUANTITY_REVISED",
                                new_quantity_raw="12 kL")
        self.assertEqual(quantity.code, "PLAN_CHANGE_IS_A_NO_CHANGE")

    def test_the_vocabulary_and_the_basis_are_not_free_text(self):
        self.assertEqual(self.refusal(kind="POSTPONED").code,
                         "PLAN_CHANGE_KIND_UNKNOWN")
        with self.assertRaises(ApiError) as caught:
            self.change(kind="DIVERTED",
                        new_destination="Outfall B (fictional)", reason="   ")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertEqual(caught.exception.extra["missing_field"], "reason")

    def test_a_closed_case_takes_no_further_changes(self):
        self.store.conn.execute("UPDATE batches SET status='closed' WHERE id=?",
                                (self.batch["id"],))
        self.store.conn.commit()
        error = self.refusal(new_destination="Outfall B (fictional)")
        self.assertEqual(error.code, "BATCH_CLOSED")
        self.assertEqual(error.next_actions, ["RAISE_A_NEW_CASE"])

    def test_an_abandoned_plan_takes_no_further_changes(self):
        self.change(kind="ABANDONED", new_destination="",
                    reason="Cancelled (fictional)")
        error = self.refusal(new_destination="Outfall B (fictional)")
        self.assertEqual(error.code, "PLAN_ALREADY_ABANDONED")
        self.assertEqual(error.next_actions, ["RAISE_A_NEW_CASE"])


class WhatItCannotProveIsNamed(PlanFixture):
    def test_a_destination_the_profiles_do_not_name_is_unproved(self):
        out = self.diverted(new_destination="Outfall B (fictional)")
        flag = [f for f in out["flags"]
                if f["code"] == "NEW_DESTINATION_NOT_IN_THE_PROFILES"][0]
        self.assertEqual(flag["next_action"], "PROVE_THE_DESTINATION")
        for label in ("P-2", "INDUSTRIAL_NETWORK", "TTC-DC1"):
            with self.subTest(destination=label):
                out = self.change(kind="DIVERTED", new_destination=label,
                                  reason=f"Moved to {label} (fictional)")
                self.assertNotIn("NEW_DESTINATION_NOT_IN_THE_PROFILES",
                                 [f["code"] for f in out["flags"]])

    def test_a_named_decision_resolves_and_a_letter_does_not(self):
        decision = self.authorisation()
        out = self.diverted(authority_ref=decision["id"])
        self.assertEqual(out["authority"]["status"], "NAMED_AND_FOUND")
        self.assertEqual(out["authority"]["decision_id"], decision["id"])
        self.assertEqual(out["authority"]["kind"], "DECISION")
        self.assertNotIn("AUTHORITY_REFERENCE_NOT_FOUND",
                         [f["code"] for f in out["flags"]])
        letter = self.change(kind="QUANTITY_REVISED", new_quantity_raw="9 kL",
                             reason="Half the tank (fictional)",
                             authority_ref="LETTER-ON-A-SHELF")
        self.assertEqual(letter["authority"]["status"], "NAMED_NOT_FOUND")
        flag = [f for f in letter["flags"]
                if f["code"] == "AUTHORITY_REFERENCE_NOT_FOUND"][0]
        self.assertEqual(flag["authority_ref"], "LETTER-ON-A-SHELF")
        self.assertEqual(flag["next_action"], "VERIFY_THE_AUTHORITY")

    def test_no_authority_is_stored_as_none_and_named_as_a_gap(self):
        out = self.diverted(authority_ref="")
        self.assertEqual(out["authority"]["status"], "NONE_NAMED")
        flag = [f for f in out["flags"] if f["code"] == "AUTHORITY_NOT_NAMED"][0]
        self.assertEqual(flag["next_action"], "NAME_THE_AUTHORITY")

    def test_a_change_decided_after_the_activity_without_authority_is_an_exception(self):
        report = self.activity()
        out = self.diverted(authority_ref="")
        self.assertEqual(out["known_when"], "AFTER_ACTIVITY")
        self.assertEqual(out["earliest_activity_at"], report["started_at"])
        flag = [f for f in out["flags"]
                if f["code"] == "CHANGE_DECIDED_AFTER_ACTIVITY"][0]
        self.assertEqual(flag["next_action"], "RECORD_THE_EXCEPTION")

    def test_activity_reported_before_the_plan_existed_still_counts(self):
        self.activity()
        with_authority = self.diverted(authority_ref=(
            self.authorisation()["id"]))
        self.assertEqual(with_authority["known_when"], "AFTER_ACTIVITY")
        self.assertNotIn("CHANGE_DECIDED_AFTER_ACTIVITY",
                         [f["code"] for f in with_authority["flags"]])

    def test_a_reschedule_outside_the_authorisation_window_is_named(self):
        decision = self.authorisation(
            effective_from="2026-12-01T00:00:00+00:00",
            effective_to="2026-12-15T00:00:00+00:00")
        inside = self.change(kind="RESCHEDULED", new_destination="",
                             new_on="2026-12-10", reason="A day earlier "
                             "(fictional)", authority_ref=decision["id"])
        self.assertNotIn("NEW_DATE_OUTSIDE_AUTHORITY_WINDOW",
                         [f["code"] for f in inside["flags"]])
        outside = self.change(kind="RESCHEDULED", new_destination="",
                              new_on="2027-01-09", reason="Past the window "
                              "(fictional)", authority_ref=decision["id"])
        flag = [f for f in outside["flags"]
                if f["code"] == "NEW_DATE_OUTSIDE_AUTHORITY_WINDOW"][0]
        self.assertEqual(flag["window"]["decision_id"], decision["id"])
        self.assertEqual(flag["next_action"], "OBTAIN_A_NEW_DECISION")

    def test_a_decision_recorded_before_the_change_is_named(self):
        earlier = signing.record_decision(
            self.store, self.reviewer, revision_id=self.rev, intent="RECEIPT",
            issuer_org_id=UTIL_ORG, issuer_ref="RCV-1 (fictional)")
        out = self.diverted()
        flag = [f for f in out["flags"]
                if f["code"] == "DECISION_PREDATES_THE_CHANGE"][0]
        self.assertEqual(flag["decisions"], [earlier["id"]])
        self.assertEqual(flag["next_action"], "RECORD_A_REVISED_DECISION")

    def test_the_reports_and_the_change_disagree_until_one_of_them_moves(self):
        self.activity(route="OUTFALL-B")
        matching = self.diverted(new_destination="OUTFALL-B")
        self.assertNotIn("CHANGE_NOT_YET_OBSERVED",
                         [f["code"] for f in matching["flags"]])
        disagreeing = self.change(kind="DIVERTED",
                                  new_destination="Outfall C (fictional)",
                                  reason="A different outfall again (fictional)")
        flag = [f for f in disagreeing["flags"]
                if f["code"] == "CHANGE_NOT_YET_OBSERVED"][0]
        self.assertEqual(flag["next_action"], "REPORT_THE_ACTIVITY")

    def test_the_prose_deviation_is_shown_beside_the_structured_one(self):
        self.activity(deviations="diverted to outfall B on the day (fictional)")
        out = self.diverted()
        self.assertEqual(out["activity"]["prose_deviations"][0]["text"],
                         "diverted to outfall B on the day (fictional)")
        self.assertEqual(out["activity"]["routes_seen"], ["INDUSTRIAL_NETWORK"])


class ItIsNotADecision(PlanFixture):
    def test_recording_a_change_writes_no_decision_status_or_signature(self):
        tables = ("decisions", "signatures", "submissions", "holds",
                  "evidence_files")
        before = {table: self.count(table) for table in tables}
        status_before = self.core_status()
        out = self.diverted()
        for table in tables:
            with self.subTest(table=table):
                self.assertEqual(self.count(table), before[table])
        self.assertEqual(self.core_status(), status_before)
        self.assertFalse(out["changes_status"])
        self.assertFalse(out["decides"])

    def test_the_status_is_still_about_the_sealed_plan(self):
        self.diverted()
        plan = plan_changes.effective_plan(self.store, self.preparer,
                                           self.batch["id"])
        self.assertEqual(plan["status_applies_to"], "SEALED_PLAN")
        self.assertEqual(plan["plan_status"], "CHANGED")
        self.assertEqual(plan["presentation_basis"], "REVISED_PLAN")
        self.assertFalse(plan["evidence_for_original_plan"])
        self.assertIn("not evidence for the plan it changed from",
                      plan["sentence"])
        sealed_only = cases.create_batch(self.store, self.preparer,
                                        project_id=self.pid,
                                        opening_litres_raw="2 kL",
                                        opening_state="measured")
        untouched = plan_changes.effective_plan(self.store, self.preparer,
                                                sealed_only["id"])
        self.assertEqual(untouched["plan_status"], "AS_SEALED")
        self.assertEqual(untouched["status_applies_to"], "CURRENT_PLAN")
        self.assertTrue(untouched["evidence_for_original_plan"])

    def test_a_reschedule_is_the_same_plan_in_a_later_window(self):
        out = self.change(kind="RESCHEDULED", new_destination="",
                          new_on="2027-01-09", reason="Moved (fictional)")
        self.assertEqual(out["presentation_basis"], "REVISED_PLAN")
        self.assertTrue(out["evidence_for_original_plan"])
        plan = plan_changes.effective_plan(self.store, self.preparer,
                                           self.batch["id"])
        self.assertIn("still evidence for the sealed plan", plan["sentence"])


class SupersedingAndHistory(PlanFixture):
    def test_a_later_change_supersedes_and_the_earlier_one_stays(self):
        first = self.diverted()
        second = self.change(kind="QUANTITY_REVISED", new_quantity_raw="6 kL",
                             reason="Only half the tank (fictional)")
        self.assertEqual(second["supersedes_change_id"], first["change_id"])
        history = plan_changes.get_change(self.store, self.preparer,
                                          first["change_id"])
        self.assertEqual(history["state"], "SUPERSEDED")
        listing = plan_changes.list_changes(self.store, self.preparer,
                                            self.batch["id"])
        self.assertEqual(listing["count"], 2)
        self.assertEqual(listing["effective"]["change_id"], second["change_id"])
        self.assertEqual([item["state"] for item in listing["changes"]],
                         ["SUPERSEDED", "EFFECTIVE"])

    def test_the_same_facts_are_one_change(self):
        first = self.diverted()
        again = self.diverted()
        self.assertFalse(first["duplicate"])
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["change_id"], first["change_id"])
        self.assertEqual(self.count("plan_changes"), 1)

    def test_a_reused_reference_is_its_own_refusal(self):
        self.diverted(change_ref="UTL/CHG/1")
        error = self.refusal(change_ref="UTL/CHG/1",
                             new_destination="Outfall C (fictional)")
        self.assertEqual(error.code, "PLAN_CHANGE_REF_CONFLICT")
        self.assertEqual(error.extra["change_ref"], "UTL/CHG/1")
        self.assertEqual(self.count("plan_changes"), 1)

    def test_every_change_appends_to_the_audit_chain(self):
        self.diverted()
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events ORDER BY seq")]
        self.assertIn("PLAN_CHANGE_RECORDED", actions)
        self.assertTrue(self.store.verify_chain())

    def test_a_change_cannot_predate_the_plan_or_the_clock(self):
        past = iso_z(now_dt() - timedelta(days=3))
        self.assertEqual(self.refusal(decided_at=past,
                                      new_destination="Outfall B (fictional)").code,
                         "DECIDED_BEFORE_THE_PLAN_EXISTED")
        future = iso_z(now_dt() + timedelta(days=1))
        self.assertEqual(self.refusal(decided_at=future,
                                      new_destination="Outfall B (fictional)").code,
                         "TIME_INCONSISTENT")

    def test_the_decider_must_resolve(self):
        error = self.refusal(decided_by_org="ORG-NOPE",
                             new_destination="Outfall B (fictional)")
        self.assertEqual(error.code, "ORG_UNKNOWN")
        error = self.refusal(decided_by_org=UTIL_ORG,
                             new_destination="Outfall B (fictional)",
                             decided_by_person="PER-NOPE-DEMO")
        self.assertEqual(error.code, "PERSON_UNRESOLVED")

    def test_a_change_is_readable_by_the_project_and_concealed_from_others(self):
        out = self.diverted()
        one = plan_changes.get_change(self.store, self.records, out["change_id"])
        self.assertEqual(one["change_id"], out["change_id"])
        stranger = actor(self.store, ASHA)
        stranger.acting_org_id = "ORG-NOPE"
        with self.assertRaises(ApiError) as caught:
            plan_changes.get_change(self.store, stranger, out["change_id"])
        self.assertEqual(caught.exception.status, 404)


class TheProjectAndTheRegister(PlanFixture):
    def test_the_project_counts_what_changed_and_what_is_no_longer_evidence(self):
        self.diverted()
        batch, rev, _ = self.build_case()
        sub = submissions.seal_revision(self.store, self.preparer,
                                       revision_id=rev, destination=DESK)
        submissions.record_dispatch(self.store, self.preparer, sub["id"],
                                    dispatch_ref="DSP-2 (fictional)")
        plan_changes.record_change(
            self.store, self.preparer, batch_id=batch["id"], kind="ABANDONED",
            reason="Cancelled (fictional)", decided_by_org=EPC_ORG)
        view = plan_changes.project_changes(self.store, self.preparer, self.pid)
        self.assertEqual(view["count"], 2)
        self.assertEqual(view["by_kind"], {"DIVERTED": 1, "ABANDONED": 1})
        self.assertEqual(view["changed_cases"], 1)
        self.assertEqual(view["abandoned_cases"], 1)
        self.assertEqual(view["not_evidence_for_the_original_plan"], 2)

    def test_the_register_lists_the_plan_actually_in_force(self):
        self.diverted(new_destination="P-2")
        listing = register.list_cases(self.store, self.preparer, self.pid)
        case = [item for item in listing["cases"]
                if item["batch_id"] == self.batch["id"]][0]
        self.assertEqual(case["plan"]["plan_status"], "CHANGED")
        self.assertEqual(case["plan"]["presentation_basis"], "REVISED_PLAN")
        self.assertFalse(case["plan"]["evidence_for_original_plan"])
        self.assertEqual(case["plan"]["effective_destination"], "P-2")
        self.assertEqual(case["plan"]["change_count"], 1)
        self.assertEqual(case["plan"]["kinds"], ["DIVERTED"])
        self.assertEqual(listing["plan_changes"]["changed_cases"], 1)
        self.assertEqual(listing["plan_changes"]["by_kind"], {"DIVERTED": 1})
        self.assertEqual(
            listing["plan_changes"]["not_evidence_for_the_original_plan"], 1)

    def test_a_case_with_no_change_reports_the_sealed_plan(self):
        listing = register.list_cases(self.store, self.preparer, self.pid)
        case = [item for item in listing["cases"]
                if item["batch_id"] == self.batch["id"]][0]
        self.assertEqual(case["plan"]["plan_status"], "AS_SEALED")
        self.assertTrue(case["plan"]["evidence_for_original_plan"])
        self.assertEqual(case["plan"]["change_count"], 0)
        self.assertEqual(listing["plan_changes"]["count"], 0)

    def test_an_abandoned_case_is_counted_as_no_discharge(self):
        self.change(kind="ABANDONED", new_destination="",
                    reason="Cancelled (fictional)", decided_by_org=EPC_ORG)
        listing = register.list_cases(self.store, self.preparer, self.pid)
        case = [item for item in listing["cases"]
                if item["batch_id"] == self.batch["id"]][0]
        self.assertEqual(case["plan"]["presentation_basis"], "NO_DISCHARGE")
        self.assertEqual(listing["plan_changes"]["abandoned_cases"], 1)


class PlanChangesOverHttp(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        preparer = actor(self.store, ASHA)
        batch = cases.create_batch(self.store, preparer, project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        revision = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, preparer, revision_id=revision,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, preparer,
                                        revision_id=revision, assertion="none")
        evidence.record_evidence_file(
            self.store, preparer, issuer="Lab (fictional)",
            report_id=f"RPT-{batch['id']}", raw_content=b"certificate body",
            media_type="text/plain", batch_revision_id=revision,
            scan_status="cleared")
        self.batch = batch
        sub = submissions.seal_revision(self.store, preparer,
                                        revision_id=revision, destination=DESK)
        self.sub = submissions.record_dispatch(self.store, preparer, sub["id"],
                                               dispatch_ref="DSP-HTTP")

    def body(self, **overrides):
        body = {"kind": "DIVERTED", "new_destination": "Outfall B (fictional)",
                "reason": "The utility asked for a diversion (fictional)",
                "decided_by_org": UTIL_ORG}
        body.update(overrides)
        return body

    def test_the_change_is_posted_and_read_back(self):
        status_code, filed = self.call(
            "POST", f"/v1/batches/{self.batch['id']}/plan-changes",
            self.body(), token=self.preparer_tok)
        self.assertEqual(status_code, 201, filed)
        self.assertEqual(filed["plan_status"], "CHANGED")
        self.assertFalse(filed["evidence_for_original_plan"])
        status_code, listed = self.call(
            "GET", f"/v1/batches/{self.batch['id']}/plan-changes",
            token=self.preparer_tok)
        self.assertEqual((status_code, listed["count"]), (200, 1))
        self.assertEqual(listed["effective"]["change_id"], filed["change_id"])
        status_code, one = self.call(
            "GET", f"/v1/plan-changes/{filed['change_id']}",
            token=self.preparer_tok)
        self.assertEqual((status_code, one["kind"]), (200, "DIVERTED"))

    def test_the_plan_endpoint_says_what_the_status_is_about(self):
        self.call("POST", f"/v1/batches/{self.batch['id']}/plan-changes",
                  self.body(), token=self.preparer_tok)
        status_code, plan = self.call(
            "GET", f"/v1/batches/{self.batch['id']}/plan",
            token=self.preparer_tok)
        self.assertEqual(status_code, 200, plan)
        self.assertEqual(plan["status_applies_to"], "SEALED_PLAN")
        self.assertEqual(plan["effective_plan"]["destination"],
                         "Outfall B (fictional)")

    def test_a_retry_is_200_and_a_reused_reference_is_a_refusal(self):
        first = self.call("POST", f"/v1/batches/{self.batch['id']}/plan-changes",
                          self.body(change_ref="CHG-HTTP-1"),
                          token=self.preparer_tok)[1]
        status_code, again = self.call(
            "POST", f"/v1/batches/{self.batch['id']}/plan-changes",
            self.body(change_ref="CHG-HTTP-1"), token=self.preparer_tok)
        self.assertEqual(status_code, 200, again)
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["change_id"], first["change_id"])
        status_code, body = self.call(
            "POST", f"/v1/batches/{self.batch['id']}/plan-changes",
            self.body(change_ref="CHG-HTTP-1",
                      new_destination="Outfall C (fictional)"),
            token=self.preparer_tok)
        self.assertEqual((status_code, body["code"]),
                         (422, "PLAN_CHANGE_REF_CONFLICT"))

    def test_a_missing_field_and_an_unknown_kind_are_422s(self):
        status_code, body = self.call(
            "POST", f"/v1/batches/{self.batch['id']}/plan-changes",
            {"kind": "DIVERTED"}, token=self.preparer_tok)
        self.assertEqual((status_code, body["code"]),
                         (422, "PLAN_CHANGE_FIELD_MISSING"))
        status_code, body = self.call(
            "POST", f"/v1/batches/{self.batch['id']}/plan-changes",
            self.body(kind="POSTPONED"), token=self.preparer_tok)
        self.assertEqual((status_code, body["code"]),
                         (422, "PLAN_CHANGE_KIND_UNKNOWN"))

    def test_a_role_that_cannot_amend_a_case_cannot_record_a_change(self):
        status_code, body = self.call(
            "POST", f"/v1/batches/{self.batch['id']}/plan-changes",
            self.body(), token=self.records_tok)
        self.assertEqual((status_code, body["code"]), (403, "OUT_OF_SCOPE"))
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS c FROM plan_changes")["c"], 0)
        status_code, read = self.call(
            "GET", f"/v1/batches/{self.batch['id']}/plan-changes",
            token=self.records_tok)
        self.assertEqual((status_code, read["count"]), (200, 0))

    def test_an_unknown_case_is_concealed_and_the_project_view_counts(self):
        status_code, body = self.call(
            "POST", "/v1/batches/BAT-NOPE/plan-changes", self.body(),
            token=self.preparer_tok)
        self.assertEqual((status_code, body["code"]), (404, "NOT_FOUND"))
        self.call("POST", f"/v1/batches/{self.batch['id']}/plan-changes",
                  self.body(), token=self.preparer_tok)
        status_code, view = self.call(
            "GET", f"/v1/projects/{self.pid}/plan-changes",
            token=self.preparer_tok)
        self.assertEqual((status_code, view["count"]), (200, 1))
        self.assertEqual(view["changed_cases"], 1)

    def test_the_release_marker_matches_the_server(self):
        # PR-68 moved the marker into `app.RELEASE` (one spelling for the code,
        # the health response and the README's Current state block).
        from app import RELEASE, http_api
        router = http_api.Router(self.store, False)
        _, health = router.health(None, {}, {}, {})
        self.assertEqual(health["release"], RELEASE)
        with open(http_api.__file__, encoding="utf-8") as handle:
            self.assertIn('"release": RELEASE', handle.read())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
