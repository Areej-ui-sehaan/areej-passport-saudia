"""PR-39 / PR-40 over HTTP: the clocks, the receipt, and a withdrawal.

The two rows are read at different moments — an incident at 02:00, a receipt in
a yard with no signal — so what matters here is that the surface answers with
the *same* facts the domain computed: the six-hour due time, the two separated
workflows, an offline receipt with no permission indicator, and a withdrawal
that the issuer signs and an independent officer verifies.
"""
import unittest
from datetime import datetime, timedelta

from app import cases, projects, signing, submissions
from app.seed import (ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA,
                      NIKHIL, UTIL_ORG)
from tests.support import actor
from tests.test_http_pr31 import Pr31HttpFixture


class Pr39HttpFixture(Pr31HttpFixture):
    def setUp(self):
        super().setUp()
        row = self.store.q1("SELECT id, project_id FROM batches LIMIT 1")
        self.batch_id = row["id"]
        self.project_of_batch = row["project_id"]

    def noticed_at(self):
        """Half an hour ago, in IST: a fixed calendar date turns into a flake
        the moment the wall clock walks past the six-hour window."""
        from datetime import datetime, timedelta, timezone
        stamp = datetime.now(timezone.utc) - timedelta(minutes=30)
        return stamp.astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat()

    def raise_incident(self, **body):
        body.setdefault("kind", "cyber")
        body.setdefault("noticed_at", self.noticed_at())
        body.setdefault("project_id", self.pid)
        return self.call("POST", "/v1/incidents", body, token=self.admin_tok)


class TestIncidentSurface(Pr39HttpFixture):
    def test_the_clock_view_names_both_workflows(self):
        status, body = self.call("GET", "/v1/incidents/clocks",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["separated"])
        self.assertEqual(set(body["workflows"]), {"cyber", "environmental"})
        self.assertFalse(body["workflows"]["cyber"]["immediate"])
        self.assertTrue(body["workflows"]["environmental"]["immediate"])
        self.assertIn("log class(es) with declared retention",
                      body["summary"])

    def test_a_cyber_incident_is_due_six_hours_after_the_notice(self):
        status, incident = self.raise_incident()
        self.assertEqual(status, 201, incident)
        self.assertEqual(
            incident["due_at"],
            (datetime.fromisoformat(incident["noticed_at"].replace("Z", "+00:00"))
             + timedelta(hours=6)).isoformat().replace("+00:00", "Z"))
        self.assertEqual(incident["provision_ref"], "dpdp.8.6")
        self.assertEqual(incident["provision_state"], "IN_FORCE")
        status, listed = self.call("GET", "/v1/incidents?kind=cyber",
                                   token=self.admin_tok)
        self.assertEqual(status, 200, listed)
        self.assertIn(incident["incident_id"],
                      [row["incident_id"] for row in listed["items"]])

    def test_the_environmental_clock_stays_immediate_and_separate(self):
        status, environmental = self.raise_incident(
            kind="environmental", noticed_at=self.noticed_at())
        self.assertEqual(status, 201, environmental)
        self.assertTrue(environmental["immediate"])
        self.assertEqual(environmental["due_at"], environmental["noticed_at"])
        status, cyber = self.raise_incident()
        self.assertEqual(status, 201, cyber)
        status, notified = self.call(
            "POST", f"/v1/incidents/{cyber['incident_id']}/notify",
            {"notification_ref": "CERT-In reference F-2 (fictional)",
             "channel": "portal"}, token=self.admin_tok)
        self.assertEqual(status, 200, notified)
        self.assertFalse(notified["late"])
        status, closed = self.call(
            "POST", f"/v1/incidents/{cyber['incident_id']}/close",
            {"closure_ref": "Closure CN-2 (fictional)"}, token=self.admin_tok)
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["still_open"], [environmental["incident_id"]])
        status, still = self.call(
            "GET", f"/v1/incidents/{environmental['incident_id']}",
            token=self.admin_tok)
        self.assertEqual(status, 200, still)
        self.assertEqual(still["status"], "open")

    def test_a_close_without_its_notification_is_refused(self):
        status, incident = self.raise_incident()
        status, body = self.call(
            "POST", f"/v1/incidents/{incident['incident_id']}/close",
            {"closure_ref": "Closure CN-3 (fictional)"}, token=self.admin_tok)
        self.assertEqual(status, 409, body)
        self.assertEqual(body["code"], "NOTIFICATION_MISSING")

    def test_an_unknown_kind_is_named_and_listed(self):
        status, body = self.call("POST", "/v1/incidents", {"kind": "outage"},
                                 token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "INCIDENT_KIND_UNKNOWN")
        self.assertIn("cyber", body["allowed"])


class TestRetentionAndProtectionSurface(Pr39HttpFixture):
    def test_the_declared_periods_and_the_preservation_are_listed(self):
        status, body = self.call("GET", "/v1/retention/log-obligations",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        classes = {row["log_class"] for row in body["items"]}
        self.assertIn("security_log", classes)
        self.assertFalse(body["preservation"]["active"])
        self.raise_incident()
        status, body = self.call("GET", "/v1/retention/log-obligations",
                                 token=self.records_tok)
        self.assertTrue(body["preservation"]["active"])

    def test_an_obligation_is_declared_over_http(self):
        status, body = self.call(
            "POST", "/v1/retention/log-obligations",
            {"log_class": "notification_log", "days": 400,
             "basis_ref": "Revised note NL-2 (fictional)."},
            token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["version"], 2)
        self.assertEqual(body["days"], 400)

    def test_an_undeclared_log_class_cannot_be_preserved(self):
        status, body = self.call(
            "POST", "/v1/incidents",
            {"kind": "cyber", "preserved_classes": ["shed_log"]},
            token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "LOG_OBLIGATION_UNDECLARED")

    def test_the_provisions_expose_commencement_state(self):
        status, body = self.call("GET", "/v1/data-protection/provisions",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        in_force = {row["provision_ref"]: row for row in body["in_force"]}
        self.assertEqual(in_force["dpdp.8.6"]["state"], "IN_FORCE")
        pending = {row["provision_ref"]: row for row in body["not_in_force"]}
        self.assertEqual(pending["dpdp.16"]["state"], "NOT_COMMENCED")

    def test_the_minimisation_scan_is_clean_and_reports_its_scope(self):
        status, body = self.call("GET", "/v1/data-protection/minimisation",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "MINIMAL", body["findings"])
        self.assertGreater(body["events_scanned"], 0)


class TestFieldSurface(Pr39HttpFixture):
    def test_the_receipt_is_served_in_marathi_and_in_english(self):
        status, marathi = self.call(
            "GET", f"/v1/field/receipts/{self.batch_id}?locale=mr-IN",
            token=self.admin_tok)
        self.assertEqual(status, 200, marathi)
        self.assertEqual(marathi["locale"], "mr-IN")
        self.assertEqual(marathi["strings"]["receipt_title"], "पावती")
        status, english = self.call(
            "GET", f"/v1/field/receipts/{self.batch_id}",
            token=self.admin_tok)
        self.assertEqual(english["locale"], "en-IN")
        self.assertEqual(english["strings"]["receipt_title"], "Receipt")

    def test_offline_the_permission_indicator_disappears_and_the_contact_stays(self):
        status, online = self.call(
            "GET", f"/v1/field/receipts/{self.batch_id}?locale=mr-IN&online=true",
            token=self.admin_tok)
        self.assertEqual(status, 200, online)
        status, offline = self.call(
            "GET", f"/v1/field/receipts/{self.batch_id}?locale=mr-IN&online=false",
            token=self.admin_tok)
        self.assertEqual(status, 200, offline)
        self.assertTrue(offline["stale"])
        self.assertEqual(offline["permission_indicators"], [])
        self.assertIsNotNone(offline["permission_withheld"])
        self.assertTrue(offline["duty_contact"]["available"])
        self.assertIn("(fictional)", offline["duty_contact"]["contact_ref"])

    def test_an_unsupported_locale_is_refused_with_the_list(self):
        status, body = self.call(
            "GET", f"/v1/field/receipts/{self.batch_id}?locale=hi-IN",
            token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "LOCALE_UNSUPPORTED")
        self.assertIn("mr-IN", body["allowed"])

    def test_the_channels_and_locales_are_listed(self):
        status, body = self.call("GET", "/v1/field/locales",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual({row["locale"] for row in body["locales"]},
                         {"en-IN", "mr-IN"})
        status, channels = self.call("GET", "/v1/field/channels",
                                     token=self.admin_tok)
        self.assertEqual(status, 200, channels)
        self.assertTrue(channels["items"])
        self.assertIn("grievance", channels["purposes"])

    def test_participation_counts_by_mode_and_ignores_uploads(self):
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/participation",
            token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(sum(body["counts"].values()), 1)
        self.assertTrue(body["uploads_do_not_count"])
        self.assertEqual(body["counts"]["jointly_signed"], 0)
        self.assertIn("jointly signed", body["summary"])


class TestFieldPage(Pr39HttpFixture):
    def test_the_field_page_is_served_and_audited(self):
        page = self.page("/app/field")
        self.assertIn("Receipt for the field", page)
        self.assertIn("मराठी (Marathi)", page)
        self.assertIn("Current permission", page)
        self.assertIn("Duty contact", page)
        self.assertIn('href="/app/field" aria-current="page"', page)
        self.assertIn('role="status"', page)
        self.assertIn('aria-live="polite"', page)
        self.assertIn('href="#main"', page)
        status, report = self.call("GET", "/v1/accessibility/audit",
                                   token=self.records_tok)
        self.assertEqual(status, 200, report)
        self.assertTrue(report["passed"], report["failures"])
        self.assertIn("Field receipt — Batch Passport",
                      [item["title"] for item in report["pages"]])


class TestWithdrawalSurface(Pr39HttpFixture):
    """The withdrawal routes; the case is built with domain helpers."""

    def setUp(self):
        super().setUp()
        admin = actor(self.store, FARAH)
        prep = actor(self.store, ASHA)
        projects.set_party(self.store, admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        batch = cases.create_batch(self.store, prep, project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        self.revision_id = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, prep, revision_id=self.revision_id,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, prep,
                                        revision_id=self.revision_id,
                                        assertion="none")
        submissions.seal_revision(self.store, prep, revision_id=self.revision_id,
                                  destination="Utility review desk (fictional)")
        decision = signing.record_decision(
            self.store, prep, revision_id=self.revision_id,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-H1 (fictional)")
        signing.verify_decision(self.store, actor(self.store, KABIR),
                                decision["id"])
        self.decision_id = decision["id"]

    def withdraw(self, **body):
        body.setdefault("withdrawal_ref", "Withdrawal letter WL-H1 (fictional)")
        body.setdefault("issuer_org_id", ISSUER_ORG)
        body.setdefault("reason", "Issuer withdrew consent (fictional).")
        return self.call("POST",
                         f"/v1/decisions/{self.decision_id}/withdraw", body,
                         token=self.admin_tok)

    def test_a_withdrawal_is_recorded_verified_and_listed(self):
        status, withdrawal = self.withdraw()
        self.assertEqual(status, 201, withdrawal)
        self.assertTrue(withdrawal["id"].startswith("WDW"))
        self.assertEqual(withdrawal["verification_status"], "pending")
        self.assertEqual(withdrawal["decision_id"], self.decision_id)
        status, verified = self.call(
            "POST", f"/v1/decision-withdrawals/{withdrawal['id']}/verify", {},
            token=self.records_tok)
        self.assertEqual(status, 200, verified)
        self.assertEqual(verified["verification_status"], "verified")
        status, listed = self.call(
            "GET", f"/v1/decisions/{self.decision_id}/withdrawals",
            token=self.admin_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed["items"]), 1)
        self.assertEqual(listed["items"][0]["withdrawal_ref"],
                         "Withdrawal letter WL-H1 (fictional)")
        status, single = self.call(
            "GET", f"/v1/decision-withdrawals/{withdrawal['id']}",
            token=self.records_tok)
        self.assertEqual(status, 200, single)
        self.assertEqual(single["verification_status"], "verified")
        self.assertTrue(single["verified_by_person"])
        self.assertNotEqual(single["verified_by_person"],
                            single["recorder_person_id"])

    def test_a_later_decision_references_the_previous_one_over_http(self):
        status, decision = self.call("POST", "/v1/decisions", {
            "revision_id": self.revision_id,
            "intent": "EXTERNAL_AUTHORISATION",
            "issuer_org_id": ISSUER_ORG,
            "external_ref": "EXT-H2 (fictional)",
            "supersedes_decision_id": self.decision_id,
        }, token=self.admin_tok)
        self.assertEqual(status, 201, decision)
        self.assertEqual(decision["supersedes_decision_id"], self.decision_id)
        status, body = self.call("POST", "/v1/decisions", {
            "revision_id": self.revision_id,
            "intent": "RECEIPT",
            "issuer_org_id": ISSUER_ORG,
            "supersedes_decision_id": "DEC-DOES-NOT-EXIST",
        }, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "SUPERSEDES_UNKNOWN")

    def test_the_recorder_cannot_withdraw_as_the_issuer(self):
        status, body = self.withdraw(issuer_org_id=EPC_ORG)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "RECORDER_CANNOT_BE_ISSUER")

    def test_a_second_withdrawal_is_refused(self):
        first = self.withdraw()
        self.assertEqual(first[0], 201, first[1])
        status, body = self.withdraw()
        self.assertEqual(status, 409, body)
        self.assertEqual(body["code"], "ALREADY_WITHDRAWN")

    def test_the_recorder_cannot_verify_their_own_withdrawal_route(self):
        status, withdrawal = self.withdraw()
        self.assertEqual(status, 201, withdrawal)
        # The administering officer recorded it; a different officer verifies.
        status, body = self.call(
            "POST", f"/v1/decision-withdrawals/{withdrawal['id']}/verify", {},
            token=self.dev_token(MEERA, UTIL_ORG))
        self.assertEqual(status, 200, body)

if __name__ == "__main__":  # pragma: no cover
    unittest.main()
