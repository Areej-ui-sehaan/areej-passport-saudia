"""PR-54 — the register on a page, signed by its owner, and gating the display.

Three follow-ups from PR-52/53's own limits, in one PR because they are the same
sentence read three ways: §31 says *who* signs off and *what remains open*, and the
product should say so on its own surfaces without inventing authority.

* **The page.**  `/app/pilot` renders the six owners, the artefacts each needs, the
  default that holds while they are unsigned and the ADR log — from the register's
  own data, as a core path inside §29's accessibility audit.
* **The signature.**  A local decision is signed by its accountable owner.  A
  decision minuted on somebody else's behalf is refused, so a sponsor cannot sign
  the records row by proxy.
* **The display gate.**  "Historical replay only. No current decision display." is
  a capability the EHS owner withholds by default, and the status surface now asks
  the register before it presents a current decision.
"""
from __future__ import annotations

import unittest

from app import accessibility, discovery, pilot_signoff as signoff, projects, status, ui
from app.errors import ApiError
from app.seed import (DEV_ORG, EPC_ORG, FARAH, KABIR, MEERA, ROHAN, UTIL_ORG)
from tests.support import actor, project_id, seeded_store
from tests.test_http_pr31 import Pr31HttpFixture

DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"
HISTORICAL = "Historical replay only. No current decision display."

#: The six required parties, resolved with delegation evidence.  The seeded fixture
#: leaves the EHS lead unresolved on purpose, which is what keeps the EHS default in
#: force there; a fixture that needs the other branch sets them.
PARTIES = (("owner", DEV_ORG), ("consent_holder", DEV_ORG), ("ehs_lead", EPC_ORG),
           ("network_controller", UTIL_ORG),
           ("destination_operator", UTIL_ORG),
           ("statutory_issuer", "ORG-ISSUER-DEMO"), ("preparer", EPC_ORG))


class RegisterFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.operator = actor(self.store, FARAH)
        self.pid = project_id(self.store)
        self.batch = self.store.q1("SELECT id FROM batches LIMIT 1")["id"]

    # -- helpers ---------------------------------------------------------
    def resolve_parties(self):
        for role, org in PARTIES:
            projects.set_party(self.store, self.operator, self.pid, role,
                               {"organisation_id": org,
                                "delegation_ref": DELEGATION})

    def record_discovery(self):
        instrument = self.store.q1(
            "SELECT id FROM instruments WHERE instrument_status!='cancelled' "
            "AND superseded_by_instrument_id IS NULL ORDER BY id LIMIT 1")["id"]
        channel = self.store.q1(
            "SELECT id FROM field_channels WHERE purpose='records' "
            "ORDER BY id LIMIT 1")["id"]
        return discovery.record_discovery(
            self.store, actor(self.store, ROHAN), project_id=self.pid,
            phase="PHASE-2", holding_entity_org_id=DEV_ORG,
            basis_kind="INSTRUMENTS", instrument_ids=[instrument],
            receiver_mode="RECEIVER_LETTER",
            reporting_route="INDUSTRIAL_NETWORK",
            reporting_route_channel_id=channel)

    def sign_ehs(self, **overrides):
        payload = {"area": "EHS",
                   "decision": ("Current decision display is authorised for the "
                                "2027 window over the instruments on file."),
                   "owner_person": FARAH, "owner_role": "org_admin",
                   "evidence": ["INSTRUMENTS-2027", DELEGATION],
                   "effective_from": "2026-12-01T00:00:00+00:00",
                   "requirement_ids": ["PR-33", "PR-34"],
                   "changes_when": "A14"}
        payload.update(overrides)
        return signoff.record_decision(self.store, self.operator, **payload)

    def sign_operations(self):
        return signoff.record_decision(
            self.store, actor(self.store, MEERA), area="OPERATIONS",
            decision="Live dependence for the 2027 window.",
            owner_person=MEERA, owner_role="utility_decision_officer",
            evidence=["ROSTER-2027"],
            effective_from="2026-12-01T00:00:00+00:00",
            requirement_ids=["PR-17"], changes_when="A11")

    def authorise_ehs(self):
        """Every EHS precondition present, then the owner signs it."""
        self.resolve_parties()
        self.record_discovery()
        return self.sign_ehs()

    def status_of(self, batch=None):
        return status.compute_status(self.store, self.operator, batch or self.batch)


class TheRenderedRegister(RegisterFixture):
    """`/app/pilot` — §31's table as a page, inside the §29 audit."""

    def test_the_page_is_a_core_path_and_part_of_the_audit(self):
        self.assertIn("/app/pilot", ui.PAGES)
        self.assertIn("/app/pilot", [path for path, _ in ui.CORE_PATHS])
        rendered = accessibility.pages()
        self.assertIn("/app/pilot", rendered)
        report = accessibility.audit_pages(rendered)
        self.assertTrue(report["passed"], report["failures"])
        self.assertEqual(report["checks_passed"], report["checks"])
        self.assertIn("Pilot register — Batch Passport",
                      [page["title"] for page in report["pages"]])

    def test_the_audit_now_covers_eight_pages(self):
        report = accessibility.audit_pages()
        self.assertEqual(len(report["pages"]), len(ui.PAGES))
        self.assertEqual(len(report["pages"]), 8)
        self.assertEqual(len(report["failures"]), 0)
        self.assertGreater(report["checks"], 196)

    def test_every_owner_artefact_default_and_capability_is_on_the_page(self):
        html = ui.render_pilot_page()
        for area in signoff.AREAS:
            with self.subTest(area=area["key"]):
                self.assertIn(area["owner"].split(",")[0], html)
                self.assertIn(area["default"], html)
                for artefact in area["artefacts"]:
                    self.assertIn(artefact.split(",")[0], html)
                for capability in area["capabilities"]:
                    self.assertIn(capability, html)

    def test_the_decision_log_is_on_the_page_with_its_triggers(self):
        html = ui.render_pilot_page()
        for row in signoff.decision_log():
            with self.subTest(adr=row["adr"]):
                self.assertIn(row["adr"], html)
                self.assertIn(row["reopen_when"], html)

    def test_the_page_carries_a_working_control_for_the_live_register(self):
        html = ui.render_pilot_page()
        self.assertIn('<label for="project-id">Project identifier</label>', html)
        self.assertIn('<input id="project-id"', html)
        self.assertIn('<button id="lookup" type="submit">', html)
        self.assertIn("/pilot", html)
        self.assertIn('id="pilot-summary" class="status-region" role="status"', html)

    def test_the_page_says_it_approves_nothing_and_where_the_live_register_is(self):
        html = ui.render_pilot_page()
        self.assertIn("Nothing on this page", html)
        self.assertIn("approves a pilot", html)
        self.assertIn("/v1/projects/{project_id}/pilot", html)
        self.assertIn("Skip to main content", html)

    def test_the_live_render_passes_the_same_audit(self):
        state = signoff.pilot_state(self.store, self.operator, self.pid)
        report = accessibility.audit_page(ui.render_pilot_page(state),
                                         "/app/pilot/live")
        self.assertEqual(report["failures"], [])
        html = ui.render_pilot_page(state)
        self.assertIn("This baseline as it stands", html)
        self.assertIn(HISTORICAL, html)
        self.assertIn("historical replay until the owner signs", html)

    def test_the_live_render_shows_each_area_state(self):
        self.sign_operations()
        state = signoff.pilot_state(self.store, self.operator, self.pid)
        html = ui.render_pilot_page(state)
        self.assertIn("AUTHORISED", html)
        self.assertIn("UNRESOLVED DEFAULT", html)
        self.assertIn("Open blocking areas", html)


class TheStatusRouteCarriesTheGate(Pr31HttpFixture):
    """The documented status routes report the mode they are presented under."""

    def test_the_status_route_reports_the_historical_replay(self):
        batch = self.store.q1("SELECT id FROM batches LIMIT 1")["id"]
        status_code, body = self.call("GET", f"/v1/batches/{batch}/status",
                                      token=self.records_tok)
        self.assertEqual(status_code, 200, body)
        self.assertEqual(body["display_mode"], "HISTORICAL_REPLAY_ONLY")
        self.assertEqual(body["presented_as"], "HISTORICAL_REPLAY")
        self.assertEqual(body["current_decision_display"]["area"], "EHS")

    def test_the_status_list_reports_the_mode_per_case(self):
        status_code, body = self.call("GET", "/v1/statuses",
                                      token=self.records_tok)
        self.assertEqual(status_code, 200, body)
        self.assertTrue(body["items"])
        for row in body["items"]:
            with self.subTest(batch=row["batch_id"]):
                self.assertEqual(row["display_mode"], "HISTORICAL_REPLAY_ONLY")


class ThePageOverHttp(Pr31HttpFixture):
    """The page is served without a session; it exposes no case data."""

    def test_the_page_is_served_without_a_session(self):
        html = self.page("/app/pilot")
        self.assertIn("Pilot register — Batch Passport", html)
        self.assertIn("Do not mark the pilot approved", html)
        self.assertIn("Nothing on this page", html)
        self.assertIn('href="/app/pilot" aria-current="page"', html)

    def test_the_audit_route_lists_the_register(self):
        status_code, report = self.call("GET", "/v1/accessibility/audit",
                                        token=self.records_tok)
        self.assertEqual(status_code, 200, report)
        self.assertTrue(report["passed"], report["failures"])
        self.assertIn("Pilot register — Batch Passport",
                      [item["title"] for item in report["pages"]])


class SignedByItsOwner(RegisterFixture):
    """§31 makes the accountable owner the signer, not the operator."""

    def test_a_decision_minuted_for_someone_else_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            signoff.record_decision(
                self.store, self.operator, area="OPERATIONS",
                decision="Live dependence for the 2027 window.",
                owner_person=MEERA, owner_role="utility_decision_officer",
                evidence=["ROSTER-2027"],
                effective_from="2026-12-01T00:00:00+00:00",
                requirement_ids=["PR-17"], changes_when="A11")
        self.assertEqual(caught.exception.code, "NOT_THE_OWNER")
        self.assertEqual(caught.exception.extra["owner_person"], MEERA)
        self.assertEqual(signoff.decisions(self.store), [])

    def test_a_records_officer_signs_their_row_and_not_another(self):
        records = actor(self.store, KABIR)
        own = signoff.record_decision(
            self.store, records, area="RECORDS_COUNSEL",
            decision="No required filing in this window.",
            owner_person=KABIR, owner_role="records_officer",
            evidence=["FILING-ROUTE-2027"],
            effective_from="2026-12-01T00:00:00+00:00",
            requirement_ids=["PR-24"], changes_when="A09")
        self.assertEqual(own["recorded_by"], KABIR)
        with self.assertRaises(ApiError) as caught:
            signoff.record_decision(
                self.store, records, area="OPERATIONS",
                decision="Live dependence.", owner_person=MEERA,
                owner_role="utility_decision_officer", evidence=["ROSTER-2027"],
                effective_from="2026-12-01T00:00:00+00:00",
                requirement_ids=["PR-17"], changes_when="A11")
        self.assertEqual(caught.exception.code, "NOT_THE_OWNER")

    def test_a_stop_is_not_a_signature_so_a_withdrawal_need_not_be_owned(self):
        row = self.sign_operations()
        withdrawn = signoff.withdraw_decision(
            self.store, self.operator, row["decision_id"],
            reason="The roster was withdrawn.")
        self.assertEqual(withdrawn["state"], "WITHDRAWN")
        self.assertEqual(withdrawn["withdrawn_reason"], "The roster was withdrawn.")


class TheDisplayGate(RegisterFixture):
    """The status surface asks the register before it presents a current decision."""

    def test_the_seeded_pilot_may_show_only_a_historical_replay(self):
        out = self.status_of()
        self.assertEqual(out["display_mode"], "HISTORICAL_REPLAY_ONLY")
        self.assertEqual(out["presented_as"], "HISTORICAL_REPLAY")
        gate = out["current_decision_display"]
        self.assertEqual(gate["capability"], "current_decision_display")
        self.assertEqual(gate["area"], "EHS")
        self.assertFalse(gate["authorised"])
        self.assertEqual(gate["default"], HISTORICAL)
        self.assertIn("delegation_roster", gate["missing_evidence"])
        self.assertIsNone(gate["decision_id"])

    def test_the_gate_and_the_capability_cannot_disagree(self):
        gate = signoff.display_gate(self.store, self.operator, self.pid)
        capability = signoff.capability(self.store, self.operator, self.pid,
                                       "current_decision_display")
        self.assertEqual(gate["authorised"], capability["authorised"])
        self.assertEqual(gate["mode"], "CURRENT_DECISION" if
                         capability["authorised"] else "HISTORICAL_REPLAY_ONLY")
        self.assertEqual(capability["report_as"], "HISTORICAL_REPLAY_ONLY")

    def test_every_listed_status_carries_the_mode(self):
        rows = status.list_statuses(self.store, self.operator)
        self.assertTrue(rows)
        for row in rows:
            with self.subTest(batch=row["batch_id"]):
                self.assertEqual(row["display_mode"], "HISTORICAL_REPLAY_ONLY")

    def test_a_snapshot_records_the_mode_it_was_taken_under(self):
        snapshot = status.create_snapshot(self.store, self.operator, self.batch)
        self.assertEqual(
            snapshot["snapshot_status"]["display_mode"],
            "HISTORICAL_REPLAY_ONLY")
        self.assertEqual(snapshot["snapshot_status"]["current_decision_display"]
                         ["area"], "EHS")

    def test_the_gate_adds_fields_without_rewriting_the_status_meaning(self):
        out = self.status_of()
        self.assertIn("does not direct equipment operation", out["meaning"])
        self.assertEqual(out["status"], self.status_of()["status"])

    def test_signing_the_ehs_row_switches_the_status_to_a_current_decision(self):
        self.authorise_ehs()
        gate = signoff.display_gate(self.store, self.operator, self.pid)
        self.assertTrue(gate["authorised"])
        self.assertEqual(gate["mode"], "CURRENT_DECISION")
        self.assertEqual(gate["present_as"], "CURRENT")
        self.assertIsNone(gate["default"])
        self.assertEqual(gate["decision_id"][:5], "PDEC-")
        out = self.status_of()
        self.assertEqual(out["display_mode"], "CURRENT_DECISION")
        self.assertEqual(out["presented_as"], "CURRENT")
        self.assertEqual(out["current_decision_display"]["area_state"],
                         "AUTHORISED")

    def test_withdrawing_the_ehs_decision_returns_the_historical_replay(self):
        row = self.authorise_ehs()
        self.assertEqual(self.status_of()["display_mode"], "CURRENT_DECISION")
        signoff.withdraw_decision(self.store, self.operator,
                                  row["decision_id"],
                                  reason="The instruments changed.")
        self.assertEqual(self.status_of()["display_mode"],
                         "HISTORICAL_REPLAY_ONLY")

    def test_a_baseline_update_returns_the_historical_replay(self):
        self.authorise_ehs()
        signoff.record_baseline_update(
            self.store, self.operator,
            reason="The site's instruments were superseded.",
            triggers=["EXTERNAL_DEPENDENCY"], affected_requirements=["PR-33"])
        self.assertEqual(signoff.area_state(self.store, self.operator, self.pid,
                                            "EHS")["state"],
                         "RE_SIGNATURE_REQUIRED")
        self.assertEqual(self.status_of()["display_mode"],
                         "HISTORICAL_REPLAY_ONLY")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
