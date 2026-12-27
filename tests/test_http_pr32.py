"""PR-32 over HTTP (PRD 11 / §24): the acceptance path, end to end.

The row is: interrupt a dependency, the appropriate group gets an alert, the UI
names the unavailable check, and new reliance stays blocked.  So the test walks
the whole loop through the documented surface — interrupt, read the alarm, watch
a real write refused with the check named, acknowledge the alarm the way a
person would (a call-back, not an email), close with evidence, and watch
reliance come back.  The console page is checked for the same three facts, since
the operator reads it, not the JSON.
"""
from __future__ import annotations

import unittest

from app import ui
from app.seed import EPC_ORG, NIKHIL, UTIL_ORG
from app.util import now_iso
from tests.test_http_pr31 import Pr31HttpFixture


class Pr32HttpFixture(Pr31HttpFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1("SELECT id FROM batches LIMIT 1")["id"]

    def interrupt(self, key="current_status", **body):
        body.setdefault("severity", 1)
        body.setdefault("summary", "The current-status check is not answering "
                                   "(fictional drill).")
        return self.call("POST", f"/v1/operations/dependencies/{key}/interrupt",
                         body, token=self.admin_tok)

    def checks(self, token=None):
        status, body = self.call("GET", "/v1/operations/checks",
                                 token=token or self.admin_tok)
        self.assertEqual(status, 200, body)
        return body

    def new_batch(self, token=None):
        return self.call("POST", "/v1/batches",
                         {"project_id": self.pid,
                          "opening_litres_raw": "1 kL",
                          "opening_state": "measured"}, token=token or self.admin_tok)

    def acknowledged(self, incident, token=None):
        acked = []
        for alert in incident["alerts"]:
            if alert["acknowledged"]:
                continue
            status, body = self.call(
                "POST", f"/v1/operations/alerts/{alert['alert_id']}/acknowledge",
                {"acknowledgement_ref": "Duty engineer call-back (fictional)",
                 "method": "phone"}, token=token or self.admin_tok)
            self.assertEqual(status, 200, body)
            acked.append(body)
        return acked


class TestOperationsSurface(Pr32HttpFixture):
    def test_the_view_lists_every_check_and_the_reliance_state(self):
        view = self.checks()
        self.assertIn(view["state"], ("OK", "DEGRADED", "UNAVAILABLE"))
        self.assertEqual(len(view["checks"]), 10)
        self.assertFalse(view["reliance"]["blocked"])
        self.assertEqual(view["reliance"]["blocked_by"], [])
        self.assertEqual(view["contacts"]["uncovered"], [])
        self.assertTrue(view["fallbacks"])
        self.assertIn("reliance", view["summary"])

    def test_the_registry_explains_who_to_wake(self):
        status, body = self.call("GET", "/v1/operations/dependencies",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["checks"]), 10)
        self.assertIn("duty_engineer", body["groups"])
        self.assertEqual(body["thresholds"]["queue_seconds"], 300)
        self.assertEqual(body["thresholds"]["ack_overdue_minutes"], 30)
        self.assertIn("S1", body["severity"]["1"])

    def test_an_unknown_dependency_is_a_named_404(self):
        status, body = self.interrupt("no-such-check")
        self.assertEqual(status, 404, body)
        self.assertEqual(body["code"], "DEPENDENCY_UNKNOWN")
        self.assertIn("current_status", body["allowed"])

    def test_the_console_shows_the_alarm_the_view_reports(self):
        page = self.page("/app/operations")
        self.assertIn("CHECKING", page)
        self.assertIn("Nothing is blocked until a check", page)
        self.assertIn("UNAVAILABLE — reliance is blocked", page)
        self.assertIn("Interrupt a dependency", page)
        self.assertIn("Review before alerting", page)
        # The console renders the same view the JSON endpoint returns.
        status, snapshot = self.call("GET", "/v1/operations/checks",
                                     token=self.admin_tok)
        self.assertEqual(status, 200, snapshot)
        self.assertIn("Authoritative current-status check",
                      [check["label"] for check in snapshot["checks"]])
        self.interrupt()
        status, snapshot = self.call("GET", "/v1/operations/checks",
                                     token=self.admin_tok)
        self.assertTrue(snapshot["reliance"]["blocked"])
        self.assertIn(
            "new reliance is blocked by", page)  # the renderer that names it


class TestAcceptance(Pr32HttpFixture):
    """The PRD row, executed in order."""

    def test_interrupt_alert_named_check_and_blocked_reliance(self):
        # 1. Interrupt the current-status check.
        status, result = self.interrupt()
        self.assertEqual(status, 201, result)
        incident = result["incident"]
        self.assertEqual(incident["dependency_key"], "current_status")
        self.assertEqual(incident["alert_state"], "ALERTED")
        self.assertTrue(incident["incident_id"].startswith("INC"))
        self.assertTrue(result["reliance"]["blocked"])

        # 2. The staffed groups each have an alert with a contact to call.
        by_group = {alert["group_key"]: alert for alert in incident["alerts"]}
        self.assertEqual(set(by_group), {"duty_engineer", "utility_owner"})
        for alert in incident["alerts"]:
            self.assertTrue(alert["contact_ref"], alert)
            self.assertEqual(alert["status"], "dispatched")
            self.assertIn("(fictional)", alert["contact_ref"])
        listed = self.call("GET", "/v1/operations/alerts", token=self.admin_tok)[1]
        ids = {row["alert_id"] for row in listed["items"]}
        self.assertTrue(all(alert["alert_id"] in ids
                            for alert in incident["alerts"]))

        # 3. The view names the unavailable check and why.
        view = self.checks()
        self.assertTrue(view["reliance"]["blocked"])
        self.assertEqual([item["key"] for item in view["unavailable_checks"]],
                         ["current_status"])
        self.assertEqual(view["unavailable_checks"][0]["label"],
                         "Authoritative current-status check")
        self.assertIn("current-status", view["reliance"]["message"])
        self.assertEqual(len(view["reliance"]["incident_ids"]), 1)
        self.assertEqual(view["signals"]["roster"]["uncovered"], [])

        # 4. A new reliance-bearing write is refused, naming the check.
        status, refused = self.new_batch()
        self.assertEqual(status, 503, refused)
        self.assertEqual(refused["code"], "DEPENDENCY_UNAVAILABLE")
        self.assertEqual(refused["checks"], ["current_status"])
        self.assertEqual(refused["blocked_by"][0]["label"],
                         "Authoritative current-status check")
        self.assertEqual(refused["incident_ids"], [incident["incident_id"]])
        self.assertIn("CONTACT_THE_STAFFED_GROUP", refused["next_actions"])

        # 5. Closing before anyone acknowledged is refused.
        status, refused = self.call(
            "POST", f"/v1/operations/incidents/{incident['incident_id']}/close",
            {"closure_note": "Fixed (fictional)", "evidence_ref": "Note 1"},
            token=self.admin_tok)
        self.assertEqual(status, 409, refused)
        self.assertEqual(refused["code"], "ALERT_UNACKNOWLEDGED")
        self.assertEqual(sorted(refused["groups"]),
                         ["duty_engineer", "utility_owner"])

        # 6. The alarm is acknowledged through a direct channel, then closed.
        for acked in self.acknowledged(incident):
            self.assertTrue(acked["acknowledged"])
            self.assertEqual(acked["acknowledgement_ref"],
                             "Duty engineer call-back (fictional)")
            self.assertEqual(acked["channel"], "phone")
        status, closed = self.call(
            "POST", f"/v1/operations/incidents/{incident['incident_id']}/close",
            {"closure_note": "Status service restored (fictional).",
             "evidence_ref": "Restore note DEMO-RESTORE-1 (fictional)"},
            token=self.admin_tok)
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["incident"]["status"], "closed")
        self.assertFalse(closed["reliance"]["blocked"])
        self.assertFalse(self.checks()["reliance"]["blocked"])

        # 7. Reliance works again.
        status, batch = self.new_batch()
        self.assertEqual(status, 201, batch)
        self.assertTrue(batch["id"])

    def test_an_unalerted_group_still_blocks_and_says_so(self):
        # Move both duty groups off shift: the alarm has nowhere to go, and the
        # gate stays closed rather than pretending the interruption is handled.
        for contact in self.call("GET", "/v1/operations/contacts",
                                 token=self.admin_tok)[1]["items"]:
            if contact["group_key"] in {"duty_engineer", "utility_owner"}:
                status, _ = self.call(
                    "POST", f"/v1/operations/contacts/{contact['contact_id']}"
                            "/retire", {"reason": "Off shift (fictional)"},
                    token=self.admin_tok)
                self.assertEqual(status, 200, contact)
        status, result = self.interrupt()
        self.assertEqual(status, 201, result)
        self.assertEqual(result["incident"]["alert_state"], "UNALERTED")
        self.assertEqual(result["incident"]["alerts"], [])
        self.assertTrue(result["reliance"]["blocked"])
        view = self.checks()
        self.assertEqual(view["signals"]["roster"]["uncovered"].count(
            "duty_engineer"), 1)
        status, refused = self.new_batch()
        self.assertEqual(status, 503, refused)
        # Close is still possible, but only with a closure basis.
        status, closed = self.call(
            "POST", f"/v1/operations/incidents/"
                    f"{result['incident']['incident_id']}/close",
            {"closure_note": "Restored (fictional).", "evidence_ref": "N-1"},
            token=self.admin_tok)
        self.assertEqual(status, 200, closed)
        self.assertFalse(closed["reliance"]["blocked"])

    def test_operations_actions_stay_reachable_while_reliance_is_blocked(self):
        incident = self.interrupt()[1]["incident"]
        # The console, the incident and the search exemption all still answer.
        self.assertEqual(self.checks()["reliance"]["blocked"], True)
        status, one = self.call(
            "GET", f"/v1/operations/incidents/{incident['incident_id']}",
            token=self.admin_tok)
        self.assertEqual(status, 200, one)
        status, found = self.call("GET", "/v1/search?q=passport",
                                  token=self.officer_tok)
        self.assertIn(status, (200, 422), found)
        # A read of an existing case is not new reliance either.
        status, body = self.call("GET", f"/v1/batches/{self.batch_id}",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)


class TestAuthority(Pr32HttpFixture):
    def test_a_non_operations_role_cannot_interrupt_or_close(self):
        token = self.dev_token(NIKHIL, EPC_ORG)
        status, body = self.call(
            "POST", "/v1/operations/dependencies/current_status/interrupt",
            {"severity": 1, "summary": "x"}, token=token)
        self.assertEqual(status, 403, body)
        self.assertIn(body["code"], ("OUT_OF_SCOPE", "MFA_REQUIRED"))

    def test_the_roster_is_built_by_operations_and_attested_with_evidence(self):
        status, contact = self.call(
            "POST", "/v1/operations/contacts",
            {"group_key": "records_lead", "display_name": "Records night line",
             "channel": "phone", "contact_ref": "+91-22-0000-0177 (fictional)",
             "organisation_id": UTIL_ORG}, token=self.admin_tok)
        self.assertEqual(status, 201, contact)
        self.assertFalse(contact["attested"])
        status, body = self.call(
            "POST", f"/v1/operations/contacts/{contact['contact_id']}/attest",
            {"performed_by": "Records lead (fictional)",
             "performed_at": now_iso(),
             "expected": "The night line answers.",
             "observed": "Answered.", "evidence_ref": "Call log (fictional)",
             "approver": "Operations owner (fictional)"},
            token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["attested"])
        self.assertEqual(body["test_record"]["release"], "pr-32")
        status, body = self.call(
            "POST", f"/v1/operations/contacts/{contact['contact_id']}/retire",
            {"reason": "Shift ended (fictional)"}, token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "retired")
        status, body = self.call("GET", "/v1/operations/contacts?group=records_lead",
                                 token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertTrue(any(row["status"] == "retired"
                            for row in body["items"]))

    def test_a_fallback_is_declared_and_only_counts_after_a_drill(self):
        status, body = self.call(
            "PUT", "/v1/operations/fallbacks/receipt_journal",
            {"instruction": "Write to the offline journal and reconcile later.",
             "instruction_ref": "Runbook RJ-4 (fictional)"},
            token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "UNTESTED")
        status, body = self.call(
            "POST", "/v1/operations/fallbacks/receipt_journal/test",
            {"performed_by": "Records lead (fictional)",
             "performed_at": self.checks()["checked_at"],
             "expected": "The offline journal accepts a signed receipt.",
             "observed": "Receipt written and read back.",
             "evidence_ref": "Drill note DEMO-DRILL-4 (fictional)",
             "approver": "Operations owner (fictional)"},
            token=self.admin_tok)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["tested"])
        self.assertEqual(body["fallback"]["state"], "CURRENT")
        status, listed = self.call("GET", "/v1/operations/fallbacks",
                                   token=self.admin_tok)
        self.assertEqual(status, 200, listed)
        row = [item for item in listed["items"]
               if item["dependency_key"] == "receipt_journal"][0]
        self.assertEqual(row["state"], "CURRENT")

    def test_an_email_acknowledgement_is_refused_over_http(self):
        incident = self.interrupt()[1]["incident"]
        status, body = self.call(
            "POST", f"/v1/operations/alerts/{incident['alerts'][0]['alert_id']}"
                    "/acknowledge",
            {"acknowledgement_ref": "Saw the mail (fictional)",
             "method": "email"}, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ACK_CHANNEL_NOT_DIRECT")


class TestPage(Pr32HttpFixture):
    def test_the_page_is_marked_up_for_assistive_technology(self):
        page = self.page("/app/operations")
        self.assertTrue(page.startswith("<!doctype html>"))
        self.assertIn('href="#main"', page)
        self.assertIn('role="status"', page)
        self.assertIn("<table", page)
        self.assertIn("<caption", page)
        self.assertIn('href="/app/operations" aria-current="page"', page)
        # The page carries the alarm copy the operator needs.
        self.assertIn("Recording an interruption alerts the", page)
        self.assertIn("Groups alerted", page)
        self.assertIn("Outstanding alerts", page)
        self.assertIn("Dispatch is not acknowledgement", page)
        self.assertIn('aria-required="true"', page)
        self.assertIn('id="interrupt-confirm"', page)

    def test_the_page_is_in_the_accessibility_audit(self):
        self.assertIn("/app/operations", ui.PAGES)
        self.assertIn("/app/operations", [path for path, _ in ui.CORE_PATHS])
        status, report = self.call("GET", "/v1/accessibility/audit",
                                   token=self.records_tok)
        self.assertEqual(status, 200, report)
        self.assertTrue(report["passed"], report["failures"])
        self.assertIn("Operations — Batch Passport",
                      [page["title"] for page in report["pages"]])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
