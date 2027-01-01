"""PR-52 — PRD §31: who signs off, and what remains open.

§31's owner table, the evidence each owner needs before use, the default that
holds until they sign, the local decisions with their six fields, the baseline
updates that put an area back to sign-off, and the approval that cannot be
manufactured.  These tests pin the refusals as much as the records, because the
refusals are what stop "the document exists" becoming "the pilot is approved".
"""
from __future__ import annotations

import contextlib
import io
import json
import unittest

from app import pilot_signoff as signoff
from app import planning_study, projects
from app.errors import ApiError
from app.seed import ASHA, EPC_ORG, FARAH, KABIR, MEERA, NIKHIL, ROHAN
from tests.support import actor, project_id, seeded_store
from tests import clock

#: The decision the fixtures sign: the operations owner authorising live
#: dependence for the window the staffed roster covers.
OPERATIONS_DECISION = {
    "area": "OPERATIONS",
    "decision": ("Authorise live dependence for the 2027 window on the staffed "
                 "roster, with the direct procedure kept as the fallback."),
    "owner_person": MEERA,
    "owner_role": "utility_decision_officer",
    "evidence": ["ROSTER-2027", "A11-DRILL", "FALLBACK-REGISTER"],
    "effective_from": "2026-12-01T00:00:00+00:00",
    "requirement_ids": ["PR-17", "PR-31"],
    "changes_when": "A11",
}


class SignoffCase(unittest.TestCase):
    """A seeded store, the release-meeting operator, and the demo project."""

    def setUp(self):
        self.store = seeded_store()
        self.operator = actor(self.store, FARAH)
        self.project = project_id(self.store)

    # -- helpers ---------------------------------------------------------
    def sign(self, **overrides):
        """Sign as the named owner: §31 makes the accountable owner the signer."""
        payload = dict(OPERATIONS_DECISION)
        payload.update(overrides)
        signer = actor(self.store, payload["owner_person"])
        return signoff.record_decision(self.store, signer, **payload)

    def sign_operations(self):
        return self.sign()

    def approve(self, capabilities=None, approvers=None, **kwargs):
        return signoff.record_approval(
            self.store, self.operator, kwargs.pop("project", self.project),
            release_ref=kwargs.pop("release_ref", "REL-PR52-TEST"),
            approvers=(approvers if approvers is not None
                       else [MEERA, ROHAN]),
            capabilities=capabilities, **kwargs)

    def category(self, key, **kwargs):
        project = kwargs.pop("project", self.project)
        return signoff.capability(self.store, self.operator, project, key)

    def area(self, key, **kwargs):
        project = kwargs.pop("project", self.project)
        return signoff.area_state(self.store, self.operator, project, key)

    def state(self, **kwargs):
        project = kwargs.pop("project", self.project)
        return signoff.pilot_state(self.store, self.operator, project, **kwargs)

    def refusal(self, call, code):
        with self.assertRaises(ApiError) as caught:
            call()
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        return caught.exception


class OwnerTable(SignoffCase):
    """§31's six owners, their artefacts, defaults and withheld capabilities."""

    def test_the_six_owners_are_the_prds_table_in_its_order(self):
        self.assertEqual(signoff.AREA_ORDER,
                         ("EHS", "RECORDS_COUNSEL", "CONTRACTOR_SPONSOR",
                          "ENGINEERING", "OPERATIONS", "RESEARCH"))
        self.assertEqual(len(signoff.AREAS), 6)
        for row in signoff.AREAS:
            with self.subTest(area=row["key"]):
                self.assertTrue(row["owner"])
                self.assertGreaterEqual(len(row["artefacts"]), 4)
                self.assertTrue(row["default"].endswith("."))
                self.assertTrue(row["requirements"])
                self.assertTrue(row["capabilities"])

    def test_each_default_is_the_prds_own_sentence(self):
        defaults = {row["key"]: row["default"] for row in signoff.AREAS}
        self.assertEqual(defaults["EHS"],
                         "Historical replay only. No current decision display.")
        self.assertIn("No required filing through the product",
                      defaults["RECORDS_COUNSEL"])
        self.assertIn("Preparation exercise only", defaults["CONTRACTOR_SPONSOR"])
        self.assertIn("Do not activate unresolved integrity",
                      defaults["ENGINEERING"])
        self.assertIn("No live dependence", defaults["OPERATIONS"])
        self.assertIn("Layer 2 and Layer 3 remain disabled",
                      defaults["RESEARCH"])

    def test_every_area_names_requirement_rows_the_matrix_carries(self):
        known = signoff.known_requirements()
        for row in signoff.AREAS:
            with self.subTest(area=row["key"]):
                unknown = [item for item in row["requirements"]
                           if item not in known]
                self.assertEqual(unknown, [])

    def test_every_capability_belongs_to_exactly_one_owner(self):
        owned = [capability for row in signoff.AREAS
                 for capability in row["capabilities"]]
        self.assertEqual(len(owned), len(set(owned)))
        self.assertEqual(set(signoff.CAPABILITY_AREA), set(owned))
        self.assertEqual(signoff.CAPABILITY_AREA["current_decision_display"],
                         "EHS")
        self.assertEqual(signoff.CAPABILITY_AREA["research_layer_3"], "RESEARCH")

    def test_the_research_owner_does_not_block_the_pilot(self):
        blocking = {row["key"] for row in signoff.AREAS if row["blocks_pilot"]}
        self.assertNotIn("RESEARCH", blocking)
        self.assertEqual(len(blocking), 5)

    def test_the_change_tests_are_the_ones_this_repository_runs(self):
        tests = signoff.known_change_tests()
        for expected in ("A01", "A08", "A11", "A12", "A13", "A14", "A21"):
            with self.subTest(test=expected):
                self.assertIn(expected, tests)


class Evidence(SignoffCase):
    """Readiness is computed from the product's records, not from a signature."""

    def test_the_seeded_project_has_delegation_gaps_on_the_ehs_row(self):
        row = self.area("EHS")
        self.assertFalse(row["evidence_present"])
        self.assertIn("delegation_roster", row["missing_evidence"])
        detail = {check["check"]: check["detail"] for check in row["evidence"]}
        self.assertIn("consent_holder", detail["delegation_roster"])
        self.assertIn("ehs_lead", detail["delegation_roster"])

    def test_a_missing_discovery_record_is_named_with_its_missing_facts(self):
        detail = {check["check"]: check["detail"] for check in
                  self.area("EHS")["evidence"]}
        self.assertTrue(detail["discovery_record"].startswith(
            "The discovery record is incomplete"))
        self.assertIn("current_holding_entity", detail["discovery_record"])

    def test_the_operations_row_reads_the_live_roster_and_fallbacks(self):
        row = self.area("OPERATIONS")
        self.assertTrue(row["evidence_present"], row["missing_evidence"])
        checks = {check["check"]: check for check in row["evidence"]}
        self.assertIn("fallbacks current", checks["failure_messages"]["detail"])
        self.assertIn("criteria", checks["accessibility_acceptance"]["detail"])

    def test_a_refused_probe_is_an_absent_finding_not_an_exception(self):
        """G5 has nothing to cite, so the sponsor's economics check is absent."""
        checks = {check["check"]: check for check in
                  self.area("CONTRACTOR_SPONSOR")["evidence"]}
        self.assertFalse(checks["economic_baseline"]["present"])
        self.assertIn("G5", checks["economic_baseline"]["detail"])

    def test_a_refused_probe_is_recorded_as_absent(self):
        """A refusal becomes a finding, not an exception that hides the rest."""
        checks = []

        def refused():
            raise ApiError(403, "OUT_OF_SCOPE", "No grant for this evidence.")

        signoff._probe(checks, "unreadable", "Unreadable evidence", refused)
        self.assertEqual(checks[0]["check"], "unreadable")
        self.assertFalse(checks[0]["present"])
        self.assertIn("OUT_OF_SCOPE", checks[0]["detail"])

    def test_a_caller_with_limited_rights_still_gets_a_row(self):
        row = signoff.area_state(self.store, actor(self.store, ASHA),
                                 self.project, "EHS")
        self.assertEqual(row["state"], "UNRESOLVED_DEFAULT")
        self.assertTrue(all(check["detail"] for check in row["evidence"]))

    def test_the_unknown_area_is_refused_with_the_permitted_keys(self):
        error = self.refusal(lambda: self.area("MARKETING"), "AREA_UNKNOWN")
        self.assertEqual(error.extra["allowed"],
                         list(signoff.AREA_ORDER))


class ProposedBaseline(SignoffCase):
    """The state the PRD leaves the programme in."""

    def test_the_pilot_starts_as_a_proposed_baseline(self):
        state = self.state()
        self.assertEqual(state["state"], "PROPOSED_BASELINE")
        self.assertFalse(state["approved"])
        self.assertEqual(state["open_areas"],
                         ["EHS", "RECORDS_COUNSEL", "CONTRACTOR_SPONSOR",
                          "ENGINEERING", "OPERATIONS"])

    def test_every_default_states_the_capability_it_withholds(self):
        state = self.state()
        by_area = {row["area"]: row for row in state["defaults_in_force"]}
        self.assertEqual(by_area["EHS"]["withheld"],
                         ["current_decision_display"])
        self.assertIn("filing_through_product", by_area["RECORDS_COUNSEL"][
            "withheld"])
        self.assertIn("research_layer_2", by_area["RESEARCH"]["withheld"])

    def test_the_initial_decision_log_carries_adr_01_to_06(self):
        log = self.state()["adr_log"]
        self.assertEqual([row["adr"] for row in log],
                         ["ADR-01", "ADR-02", "ADR-03", "ADR-04", "ADR-05",
                          "ADR-06"])
        for row in log:
            with self.subTest(adr=row["adr"]):
                self.assertTrue(row["title"])
                self.assertTrue(row["default"])
                self.assertTrue(row["reopen_when"])

    def test_the_state_is_not_an_approval_by_itself(self):
        state = self.state()
        self.assertFalse(state["approved"])
        self.assertIn("not an approval", state["approved_means"])

    def test_the_state_carries_the_rule_that_forbids_a_document_approval(self):
        self.assertIn("Do not mark the pilot approved because this document "
                      "exists.", self.state()["rule"])

    def test_both_research_layers_are_disabled_independently(self):
        layers = planning_study.layer_state(self.store)["layers"]
        self.assertEqual(layers["LAYER2"]["state"], "DISABLED")
        self.assertEqual(layers["LAYER3"]["state"], "DISABLED")
        row = self.area("RESEARCH")
        self.assertTrue(row["default_in_force"])
        self.assertEqual(row["withheld"],
                         ["research_layer_2", "research_layer_3"])

    def test_a_capability_reports_whose_default_withholds_it(self):
        row = self.category("current_decision_display")
        self.assertFalse(row["authorised"])
        self.assertEqual(row["area"], "EHS")
        self.assertEqual(row["report_as"], "HISTORICAL_REPLAY_ONLY")
        self.assertEqual(row["default"],
                         "Historical replay only. No current decision display.")

    def test_an_unknown_capability_is_refused(self):
        error = self.refusal(lambda: self.category("model_training"),
                             "CAPABILITY_UNKNOWN")
        self.assertIn("research_layer_2", error.extra["allowed"])

    def test_the_baseline_begins_at_the_prd_as_issued(self):
        latest = signoff.baseline(self.store)
        self.assertEqual(latest["version_no"], 0)
        self.assertIsNone(latest["baseline_id"])
        self.assertIn("PRD as issued", latest["reason"])
        self.assertEqual(signoff.baselines(self.store), [])

    def test_nothing_is_approved_by_computing_the_state(self):
        self.state()
        self.assertEqual(signoff.approvals(self.store), [])
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS n FROM pilot_approvals")["n"], 0)


class Decision(SignoffCase):
    """One local decision, with the six fields §31 names."""

    def test_a_decision_records_the_six_fields_and_its_owner(self):
        row = self.sign_operations()
        self.assertEqual(row["area"], "OPERATIONS")
        self.assertEqual(row["state"], "ACCEPTED")
        self.assertEqual(row["owner_person"], MEERA)
        self.assertEqual(row["owner_org"], "ORG-UTIL-DEMO")
        self.assertEqual(row["owner_role"], "utility_decision_officer")
        self.assertEqual(row["requirement_ids"], ["PR-17", "PR-31"])
        self.assertEqual(row["changes_when"], "A11")
        self.assertEqual(row["effective_from"], "2026-12-01T00:00:00Z")
        self.assertEqual(row["evidence"],
                         ["ROSTER-2027", "A11-DRILL", "FALLBACK-REGISTER"])
        self.assertEqual(row["recorded_by"], MEERA)

    def test_the_six_fields_are_required(self):
        for field in ("decision", "evidence", "effective_from",
                      "requirement_ids", "changes_when"):
            with self.subTest(field=field):
                broken = {field: ([] if field in ("evidence",
                                                  "requirement_ids")
                                  else "")}
                self.refusal(lambda: self.sign(**broken), "MISSING_BASIS")

    def test_a_decision_cannot_affect_a_requirement_the_release_lacks(self):
        error = self.refusal(
            lambda: self.sign(requirement_ids=["PR-99"]),
            "REQUIREMENT_UNKNOWN")
        self.assertEqual(error.extra["unknown"], ["PR-99"])

    def test_a_decision_names_a_test_that_will_change_it(self):
        error = self.refusal(lambda: self.sign(changes_when="A99"),
                             "CHANGE_TEST_UNKNOWN")
        self.assertIn("A11", error.extra["known"])

    def test_an_effective_date_in_the_future_lifts_nothing(self):
        self.refusal(lambda: self.sign(
            effective_from=clock.instant(days=clock.YEAR * 100)), "EFFECTIVE_IN_FUTURE")

    def test_an_owner_must_hold_the_role_the_decision_cites(self):
        error = self.refusal(lambda: self.sign(owner_role="records_officer"),
                             "OWNER_ROLE_NOT_HELD")
        self.assertEqual(error.extra["owner_person"], MEERA)

    def test_an_owner_without_a_membership_cannot_be_credited(self):
        self.store.conn.execute("UPDATE memberships SET status='suspended' "
                                "WHERE person_id=?", (MEERA,))
        self.store.conn.commit()
        payload = dict(OPERATIONS_DECISION, owner_role="")
        self.refusal(lambda: signoff.record_decision(
            self.store, self.operator, **payload), "OWNER_UNATTACHED")

    def test_signing_needs_the_pilot_signoff_action(self):
        """A preparer may read the register; signing is the owners' action."""
        self.refusal(lambda: signoff.record_decision(
            self.store, actor(self.store, ASHA), **OPERATIONS_DECISION),
            "OUT_OF_SCOPE")
        self.refusal(lambda: signoff.record_baseline_update(
            self.store, actor(self.store, ASHA), reason="Roster change.",
            triggers=["role"], affected_requirements=["PR-17"]),
            "OUT_OF_SCOPE")

    def test_a_records_officer_signs_their_own_row(self):
        row = signoff.record_decision(
            self.store, actor(self.store, KABIR), area="RECORDS_COUNSEL",
            decision="No required filing through the product in this window.",
            owner_person=KABIR, owner_role="records_officer",
            evidence=["FILING-ROUTE-2027"],
            effective_from="2026-12-01T00:00:00+00:00",
            requirement_ids=["PR-24"], changes_when="A09")
        self.assertEqual(row["owner_person"], KABIR)
        self.assertEqual(row["recorded_by"], KABIR)
        self.assertEqual(row["state"], "ACCEPTED")

    def test_a_signature_without_mfa_is_refused(self):
        self.refusal(lambda: signoff.record_decision(
            self.store, actor(self.store, MEERA, mfa=False),
            **OPERATIONS_DECISION), "MFA_REQUIRED")

    def test_a_decision_is_signed_by_its_owner(self):
        error = self.refusal(
            lambda: signoff.record_decision(self.store, self.operator,
                                            **OPERATIONS_DECISION),
            "NOT_THE_OWNER")
        self.assertEqual(error.extra["owner_person"], MEERA)
        self.assertEqual(error.extra["actor_person"], FARAH)
        self.assertEqual(signoff.decisions(self.store), [])

    def test_a_signed_area_lifts_only_its_own_default(self):
        self.sign_operations()
        state = self.state()
        areas = {row["area"]: row for row in state["areas"]}
        self.assertEqual(areas["OPERATIONS"]["state"], "AUTHORISED")
        self.assertTrue(self.category("live_dependence")["authorised"])
        self.assertEqual(areas["EHS"]["state"], "UNRESOLVED_DEFAULT")
        self.assertFalse(self.category("current_decision_display")["authorised"])
        self.assertEqual(state["state"], "PROPOSED_BASELINE")

    def test_a_decision_over_absent_evidence_does_not_lift_the_default(self):
        row = self.sign(area="EHS", owner_person=FARAH, owner_role="org_admin",
                        requirement_ids=["PR-33"], changes_when="A14",
                        evidence=["INSTRUMENTS-DRAFT"])
        self.assertEqual(row["state"], "ACCEPTED")
        area = self.area("EHS")
        self.assertEqual(area["state"], "DECISION_LIVE_EVIDENCE_MISSING")
        self.assertTrue(area["default_in_force"])
        self.assertEqual(area["next_action"]["action"], "SUPPLY_EVIDENCE")
        self.assertFalse(self.category("current_decision_display")[
            "authorised"])

    def test_a_second_decision_supersedes_the_first(self):
        first = self.sign_operations()
        second = self.sign(decision="Re-signed on the March roster.",
                           evidence=["ROSTER-2027-B"])
        rows = {row["decision_id"]: row for row in signoff.decisions(self.store)}
        self.assertEqual(rows[first["decision_id"]]["state"], "SUPERSEDED")
        self.assertEqual(rows[first["decision_id"]]["superseded_by"],
                         second["decision_id"])
        self.assertEqual(rows[second["decision_id"]]["state"], "ACCEPTED")

    def test_withdrawal_returns_the_area_to_its_default(self):
        row = self.sign_operations()
        withdrawn = signoff.withdraw_decision(
            self.store, self.operator, row["decision_id"],
            reason="The roster was withdrawn.")
        self.assertEqual(withdrawn["state"], "WITHDRAWN")
        self.assertEqual(withdrawn["withdrawn_reason"],
                         "The roster was withdrawn.")
        area = self.area("OPERATIONS")
        self.assertEqual(area["state"], "EVIDENCE_READY_DECISION_MISSING")
        self.assertTrue(area["default_in_force"])
        self.assertFalse(self.category("live_dependence")["authorised"])

    def test_a_withdrawal_needs_a_reason_and_a_live_decision(self):
        row = self.sign_operations()
        self.refusal(lambda: signoff.withdraw_decision(
            self.store, self.operator, row["decision_id"], reason=""),
            "MISSING_BASIS")
        signoff.withdraw_decision(self.store, self.operator, row["decision_id"],
                                  reason="Withdrawn.")
        self.refusal(lambda: signoff.withdraw_decision(
            self.store, self.operator, row["decision_id"], reason="Again."),
            "DECISION_NOT_LIVE")

    def test_the_history_can_be_read_by_area_and_state(self):
        first = self.sign_operations()
        self.sign(decision="Re-signed.")
        self.assertEqual(len(signoff.decisions(self.store,
                                               area="OPERATIONS")), 2)
        self.assertEqual(len(signoff.decisions(self.store, state="ACCEPTED")), 1)
        self.assertEqual(
            signoff.decisions(self.store, state="SUPERSEDED")[0]["decision_id"],
            first["decision_id"])
        self.refusal(lambda: signoff.decisions(self.store, state="LOST"),
                     "DECISION_STATE_UNKNOWN")

    def test_a_recorded_decision_is_an_audited_event(self):
        self.sign_operations()
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE action LIKE 'PILOT%' "
            "ORDER BY seq")]
        self.assertEqual(actions, ["PILOT_DECISION_RECORDED"])


class Approval(SignoffCase):
    """An approval names only what an owner has signed, and says how it was made."""

    def test_an_approval_is_refused_while_a_blocking_area_is_open(self):
        error = self.refusal(lambda: self.approve(), "PILOT_NOT_APPROVED")
        self.assertIn("EHS", error.extra["blocked_areas"])
        self.assertEqual(len(error.extra["blocked_areas"]), 5)
        self.assertEqual(error.extra["defaults"]["EHS"],
                         "Historical replay only. No current decision display.")
        self.assertIn("Do not mark the pilot approved", error.extra["rule"])

    def test_a_capability_under_its_default_cannot_be_approved(self):
        self.sign_operations()
        error = self.refusal(
            lambda: self.approve(capabilities=["current_decision_display"]),
            "PILOT_NOT_APPROVED")
        self.assertEqual(error.extra["blocked_areas"], ["EHS"])

    def test_an_approval_of_a_signed_capability_records_what_it_withholds(self):
        self.sign_operations()
        row = self.approve(capabilities=["live_dependence"])
        self.assertEqual(row["capabilities"], ["live_dependence"])
        self.assertIn("current_decision_display", row["withheld"])
        self.assertIn("research_layer_2", row["withheld"])
        self.assertEqual(row["areas"], ["OPERATIONS"])
        self.assertEqual(row["participation_mode"], "TWO_PARTY")
        self.assertTrue(row["independent_adoption"])
        self.assertTrue(row["summary"]["build_identifier"])
        self.assertEqual(row["summary"]["baseline_version"], 0)
        self.assertTrue(row["summary"]["known_limitations"])

    def test_the_approval_summary_carries_the_prds_own_fields(self):
        self.sign_operations()
        summary = self.approve(capabilities=["live_dependence"])["summary"]
        for field in ("build_identifier", "release_ref", "baseline_version",
                      "capabilities", "withheld", "participation_mode",
                      "independent_adoption", "claim", "areas",
                      "known_limitations"):
            with self.subTest(field=field):
                self.assertIn(field, summary)
        self.assertEqual(summary["areas"][0]["area"], "OPERATIONS")
        self.assertTrue(summary["areas"][0]["evidence_present"])
        self.assertTrue(summary["areas"][0]["decision_id"].startswith("PDEC-"))

    def test_an_approval_needs_an_approver_and_a_release(self):
        self.sign_operations()
        self.refusal(lambda: self.approve(capabilities=["live_dependence"],
                                          approvers=[]), "MISSING_BASIS")
        self.refusal(lambda: self.approve(capabilities=["live_dependence"],
                                          release_ref=""), "MISSING_BASIS")

    def test_an_unknown_capability_is_refused(self):
        self.sign_operations()
        error = self.refusal(
            lambda: self.approve(capabilities=["model_training"]),
            "CAPABILITY_UNKNOWN")
        self.assertIn("live_dependence", error.extra["allowed"])

    def test_a_two_party_approval_names_a_partner_approver(self):
        self.sign_operations()
        error = self.refusal(
            lambda: self.approve(capabilities=["live_dependence"],
                                 approvers=[NIKHIL]),
            "APPROVAL_ONE_SIDED")
        self.assertIn("ORG-UTIL-DEMO", error.extra["required"])

    def test_a_recorded_approval_is_an_audited_event(self):
        self.sign_operations()
        self.approve(capabilities=["live_dependence"])
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE action LIKE 'PILOT%' "
            "ORDER BY seq")]
        self.assertEqual(actions, ["PILOT_DECISION_RECORDED",
                                   "PILOT_APPROVAL_RECORDED"])

    def test_a_unilateral_project_reports_only_the_reconstruction(self):
        project = projects.create_project(
            self.store, self.operator, name="Unilateral pilot",
            programme="IN-MH-TTC-UNILATERAL")
        projects.set_party(self.store, self.operator, project["id"],
                           "epc_contractor",
                           {"organisation_id": EPC_ORG,
                            "delegation_ref": "DEL-UNILATERAL"})
        participation = self.state(project=project["id"])["participation"]
        self.assertEqual(participation["mode"], "UNILATERAL")
        self.assertFalse(participation["independent_adoption"])
        self.assertEqual(participation["claim"], signoff.UNILATERAL_RULE)
        self.sign_operations()
        row = self.approve(capabilities=["live_dependence"],
                           approvers=[NIKHIL], project=project["id"])
        self.assertEqual(row["participation_mode"], "UNILATERAL")
        self.assertFalse(row["independent_adoption"])
        self.assertEqual(row["summary"]["claim"], signoff.UNILATERAL_RULE)

    def test_both_parties_participating_is_read_from_the_parties(self):
        participation = self.state()["participation"]
        self.assertEqual(participation["mode"], "TWO_PARTY")
        self.assertTrue(participation["both_parties_participated"])
        self.assertIn("ORG-EPC-DEMO", participation["organisations"])
        self.assertIn("ORG-UTIL-DEMO", participation["organisations"])


class BaselineUpdates(SignoffCase):
    """§31: update the baseline when a role, route, policy or dependency moves."""

    def test_an_update_names_its_triggers_and_the_areas_that_must_sign(self):
        row = signoff.record_baseline_update(
            self.store, self.operator,
            reason="The utility's duty roster changes in March.",
            triggers=["role"], affected_requirements=["PR-17"])
        self.assertEqual(row["version_no"], 1)
        self.assertEqual(row["triggers"], ["ROLE"])
        self.assertEqual(row["affected_areas"], ["EHS", "OPERATIONS"])
        self.assertTrue(row["tests_to_rerun"])
        self.assertIn("A06", [entry["test"] for entry in row["tests_to_rerun"]])
        self.assertTrue(all(entry["replay"] for entry in row["tests_to_rerun"]))
        self.assertEqual(signoff.baseline(self.store)["baseline_id"],
                         row["baseline_id"])

    def test_the_five_triggers_of_31_are_the_whole_permitted_set(self):
        self.assertEqual(signoff.TRIGGERS,
                         ("ROLE", "REPORTING_ROUTE", "POLICY",
                          "RETENTION_OBLIGATION", "EXTERNAL_DEPENDENCY"))
        error = self.refusal(lambda: signoff.record_baseline_update(
            self.store, self.operator, reason="A new pricing model.",
            triggers=["marketing"], affected_requirements=["PR-17"]),
            "TRIGGER_UNKNOWN")
        self.assertEqual(error.extra["allowed"], list(signoff.TRIGGERS))

    def test_an_update_needs_a_reason_a_trigger_and_a_requirement(self):
        for field in ("reason", "triggers", "affected_requirements"):
            with self.subTest(field=field):
                kwargs = {"reason": "The route changes.",
                          "triggers": ["REPORTING_ROUTE"],
                          "affected_requirements": ["PR-17"]}
                kwargs[field] = [] if field != "reason" else ""
                self.refusal(lambda: signoff.record_baseline_update(
                    self.store, self.operator, **kwargs), "MISSING_BASIS")

    def test_a_change_that_reaches_no_owner_is_refused(self):
        self.refusal(lambda: signoff.record_baseline_update(
            self.store, self.operator, reason="Something else.",
            triggers=["policy"], affected_requirements=["PR-04"]),
            "NO_AFFECTED_AREA")

    def test_an_update_puts_the_signed_area_back_to_sign_off(self):
        decision = self.sign_operations()
        signoff.record_baseline_update(
            self.store, self.operator, reason="The duty roster changes.",
            triggers=["ROLE"], affected_requirements=["PR-17"])
        area = self.area("OPERATIONS")
        self.assertEqual(area["state"], "RE_SIGNATURE_REQUIRED")
        self.assertTrue(area["re_signature_required"])
        self.assertTrue(area["default_in_force"])
        self.assertEqual(area["next_action"]["action"], "SIGN_AGAIN")
        self.assertFalse(self.category("live_dependence")["authorised"])
        self.assertEqual(area["decision"]["decision_id"], decision["decision_id"])

    def test_an_approval_against_an_older_baseline_is_not_current(self):
        self.sign_operations()
        self.approve(capabilities=["live_dependence"])
        signoff.record_baseline_update(
            self.store, self.operator, reason="The duty roster changes.",
            triggers=["ROLE"], affected_requirements=["PR-17"])
        self.assertIsNone(self.state()["approval"]["recorded"])
        self.assertTrue(signoff.approvals(self.store))

    def test_signing_again_after_an_update_restores_the_area(self):
        self.sign_operations()
        signoff.record_baseline_update(
            self.store, self.operator, reason="The duty roster changes.",
            triggers=["ROLE"], affected_requirements=["PR-17"])
        self.sign_operations()
        self.assertEqual(self.area("OPERATIONS")["state"], "AUTHORISED")
        self.assertTrue(self.category("live_dependence")["authorised"])

    def test_an_area_the_change_does_not_reach_keeps_its_signoff(self):
        self.sign_operations()
        signoff.record_baseline_update(
            self.store, self.operator, reason="The disclosure policy changes.",
            triggers=["POLICY"], affected_requirements=["PR-09"])
        self.assertEqual(self.area("OPERATIONS")["state"], "AUTHORISED")
        self.assertEqual(self.area("RECORDS_COUNSEL")["state"],
                         "UNRESOLVED_DEFAULT")
        self.assertIn("RECORDS_COUNSEL",
                      signoff.baseline(self.store)["affected_areas"])

    def test_each_update_is_a_new_version_that_supersedes_the_last(self):
        first = signoff.record_baseline_update(
            self.store, self.operator, reason="Roster change.",
            triggers=["role"], affected_requirements=["PR-17"])
        second = signoff.record_baseline_update(
            self.store, self.operator,
            reason="Reporting route change.",
            triggers=["reporting_route"], affected_requirements=["PR-18"])
        self.assertEqual((first["version_no"], second["version_no"]), (1, 2))
        self.assertEqual(second["supersedes_id"], first["baseline_id"])
        self.assertEqual([row["version_no"] for row in
                          signoff.baselines(self.store)], [2, 1])

    def test_the_replay_matrix_is_read_from_the_section_32_rows(self):
        row = signoff.record_baseline_update(
            self.store, self.operator, reason="The instruments change.",
            triggers=["EXTERNAL_DEPENDENCY"], affected_requirements=["PR-34"])
        tests = {entry["test"]: entry for entry in row["tests_to_rerun"]}
        self.assertIn("A15", tests)
        self.assertIn("app.authority", tests["A15"]["replay"])

    def test_a_baseline_update_is_an_audited_event(self):
        signoff.record_baseline_update(
            self.store, self.operator, reason="Roster change.",
            triggers=["role"], affected_requirements=["PR-17"])
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE action LIKE 'PILOT%' "
            "ORDER BY seq")]
        self.assertEqual(actions, ["PILOT_BASELINE_UPDATED"])


class Reporting(SignoffCase):
    """What the meeting reads, and what the command line prints."""

    def test_the_report_names_every_default_and_the_rule(self):
        lines = signoff._summary_lines(self.state())
        text = "\n".join(lines)
        self.assertIn("PROPOSED_BASELINE", text)
        for row in signoff.AREAS:
            self.assertIn(row["default"], text)
        self.assertIn(signoff.RULE, text)
        self.assertIn("independent adoption: True", text)
        self.assertIn("ADR-01, ADR-02, ADR-03, ADR-04, ADR-05, ADR-06", text)

    def test_the_report_carries_the_next_action_for_each_open_area(self):
        state = self.state()
        actions = {row["area"]: row["next_action"]["action"]
                   for row in state["areas"]}
        self.assertEqual(actions["EHS"], "SUPPLY_EVIDENCE_AND_DECISION")
        self.assertEqual(actions["OPERATIONS"], "RECORD_DECISION")

    def test_the_command_line_reports_the_proposed_baseline(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = signoff._cli(["report"])
        self.assertEqual(code, 0)
        self.assertIn("PROPOSED_BASELINE", out.getvalue())
        self.assertIn("Do not mark the pilot approved", out.getvalue())

    def test_the_command_line_refuses_an_approval_with_a_reason(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = signoff._cli(["approve", "--release", "REL-CLI",
                                 "--approver", MEERA, "--json"])
        self.assertEqual(code, 2)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["code"], "PILOT_NOT_APPROVED")
        self.assertIn("EHS", payload["blocked_areas"])
        self.assertIn("Do not mark the pilot approved", payload["rule"])

    def test_the_command_line_records_a_decision_and_reports_it(self):
        args = ["decision", "--area", "OPERATIONS",
                "--decision", "Live dependence for the 2027 window.",
                "--owner", MEERA, "--owner-role", "utility_decision_officer",
                "--person", MEERA,
                "--evidence", "ROSTER-2027", "--effective-from",
                "2026-12-01T00:00:00+00:00", "--requirement", "PR-17",
                "--changes-when", "A11", "--json"]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = signoff._cli(args)
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["area"], "OPERATIONS")
        self.assertEqual(payload["state"], "ACCEPTED")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
