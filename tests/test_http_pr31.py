"""PR-31 access over HTTP (PRD 11): the accessible core paths, end to end.

Two things are asserted here.  First, the server serves the marked-up pages and
the conformance report.  Second, the calls those pages make actually complete a
return, a stop report and an export — the acceptance criterion is about
*finishing* the paths, so the tests drive the same endpoints, payloads and
result fields the pages use, and check that each result carries the text a
status region can announce.
"""
from __future__ import annotations

import unittest
import urllib.error
import urllib.request

from app import accessibility, ui
from app.seed import UTIL_ORG
from tests.test_http_pr24 import Pr24HttpFixture

PAGES = ("/", "/app", "/app/return", "/app/stop-report", "/app/export",
         "/app/signing-review", "/app/audit")


class Pr31HttpFixture(Pr24HttpFixture):
    def fetch(self, path):
        """Fetch a page as bytes: the JSON reader in ``call`` cannot read HTML."""
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method="GET")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return (response.status,
                        response.headers.get("Content-Type", ""),
                        response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get("Content-Type", ""), error.read().decode("utf-8")

    def page(self, path):
        status, content_type, body = self.fetch(path)
        self.assertEqual(status, 200, (path, body[:120]))
        self.assertIn("text/html", content_type, path)
        return body


class TestPagesAreServed(Pr31HttpFixture):
    def test_every_core_path_is_served_as_html(self):
        for path in PAGES:
            with self.subTest(path=path):
                status, content_type, body = self.fetch(path)
                self.assertEqual(status, 200, path)
                self.assertIn("text/html; charset=utf-8", content_type)
                self.assertTrue(body.startswith("<!doctype html>"), body[:80])
                self.assertIn('<html lang="en">', body)
                self.assertIn('href="#main"', body)
                self.assertIn('role="status"', body)

    def test_the_audit_endpoint_reports_conformance(self):
        status, report = self.call("GET", "/v1/accessibility/audit",
                                   token=self.records_tok)
        self.assertEqual(status, 200, report)
        self.assertTrue(report["passed"], report["failures"])
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["target"], "WCAG 2.2 AA")
        self.assertEqual(report["zoom"]["decision_text_hidden"], False)
        covered = {item["criterion"] for item in report["criteria"]}
        self.assertIn("2.4.7", covered)
        self.assertIn("4.1.3", covered)
        self.assertEqual(len(report["pages"]), len(ui.PAGES))

    def test_the_html_report_agrees_with_the_json_report(self):
        html = self.page("/app/audit")
        report = accessibility.audit_pages()
        self.assertIn("Conformance summary", html)
        self.assertIn(report["summary"], html)
        self.assertIn("PASS", html)

    def test_an_unknown_page_is_not_served(self):
        status, body = self.call("GET", "/app/does-not-exist")
        self.assertEqual(status, 404, body)
        self.assertEqual(body["code"], "NOT_FOUND")

    def test_the_replaced_demo_route_serves_the_audited_page(self):
        # PR-1's static demo was replaced by the accessible paths; nothing may
        # serve a stale copy that the audit does not cover.
        self.assertIn("Core paths", self.page("/index.html"))
        self.assertIn("Core paths", self.page("/"))


class TestCompletedByKeyboardOnly(Pr31HttpFixture):
    """The three paths, driven with the exact calls the pages make."""

    def record_return(self, quantity="12 kL", state="measured",
                      declaration="complete"):
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": self.pid,
            "opening_litres_raw": quantity,
            "opening_state": state,
            "event_purpose": "COMMISSIONING_DISCHARGE",
        }, token=self.admin_tok)
        self.assertEqual(status, 201, batch)
        revision = batch["revisions"][-1]
        if declaration != "none":
            status, _ = self.call(
                "POST", f"/v1/revisions/{revision['id']}/declaration-assertion",
                {"assertion": declaration,
                 "basis": "Return form (fictional pilot)"},
                token=self.admin_tok)
            self.assertEqual(status, 200, _)
        return batch, revision

    def stop(self, batch_id, concern="Observed sheen at the outfall (fictional)"):
        return self.call("POST", f"/v1/batches/{batch_id}/holds", {
            "scope_type": "BATCH",
            "concern_text": concern,
            "occurred_at": "2026-12-27T09:30:00+05:30",
            "issuer_ref": "Field officer walk-round (fictional)",
            "source": "written",
        }, token=self.admin_tok)

    def export(self, purpose="AUDIT", audience=None):
        return self.call("POST", f"/v1/projects/{self.pid}/exports", {
            "purpose": purpose,
            "audience": audience or [UTIL_ORG], "profile": "FULL",
        }, token=self.records_tok)

    def test_a_return_completes(self):
        batch, revision = self.record_return()
        self.assertTrue(batch["id"].startswith("BAT"))
        self.assertEqual(revision["revision_no"], 1)
        status, detail = self.call("GET", f"/v1/revisions/{revision['id']}",
                                   token=self.admin_tok)
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["declaration_assertion"]["assertion"], "complete")
        self.assertEqual(batch["opening_litres"], "12000")
        self.assertEqual(batch["opening_state"], "measured")
        # The page announces these exact fields.
        return_page = ui.PAGES["/app/return"]()
        self.assertIn("batch.id", return_page)
        self.assertIn("revision.revision_no", return_page)

    def test_a_stop_report_completes_and_reads_back(self):
        batch, _ = self.record_return()
        status, hold = self.stop(batch["id"])
        self.assertEqual(status, 201, hold)
        self.assertTrue(hold["id"].startswith("HLD"))
        self.assertEqual(hold["status"], "protective")
        status, listed = self.call("GET", f"/v1/batches/{batch['id']}/holds",
                                   token=self.admin_tok)
        self.assertEqual(status, 200, listed)
        self.assertIn(hold["id"], [item["id"] for item in listed["items"]])
        # The page announces the id and the state word, not a colour.
        self.assertIn('"Stop " + hold.id + " recorded with state " + hold.status',
                      ui.PAGES["/app/stop-report"]())

    def test_an_export_completes(self):
        status, package = self.export()
        self.assertEqual(status, 201, package)
        self.assertTrue(package["package_id"].startswith("PKG"))
        self.assertTrue(package["content_digest"])
        status, fetched = self.call("GET", f"/v1/exports/{package['package_id']}",
                                    token=self.records_tok)
        self.assertEqual(status, 200, fetched)
        self.assertEqual(fetched["content_digest"], package["content_digest"])
        export_page = ui.PAGES["/app/export"]()
        self.assertIn("content_digest", export_page)
        self.assertIn("package_id", export_page)

    def test_the_three_paths_complete_in_one_session(self):
        batch, _ = self.record_return(quantity="45000 L", state="estimated")
        status, hold = self.stop(batch["id"], "Foam at the outfall (fictional)")
        self.assertEqual(status, 201, hold)
        status, package = self.export()
        self.assertEqual(status, 201, package)
        status, ready = self.call("GET", "/health")
        self.assertEqual(status, 200)

    def test_signature_review_precedes_the_challenge(self):
        _, revision = self.record_return()
        # What the review page reads before it will enable the sign control.
        status, detail = self.call("GET", f"/v1/revisions/{revision['id']}",
                                   token=self.admin_tok)
        self.assertEqual(status, 200, detail)
        status, decisions = self.call(
            "GET", f"/v1/revisions/{revision['id']}/decisions", token=self.admin_tok)
        self.assertEqual(status, 200, decisions)
        self.assertIn("items", decisions)
        page = ui.PAGES["/app/signing-review"]()
        self.assertLess(page.index('id="review-summary"'), page.index('id="sign"'))
        self.assertIn("disabled", page[page.index('id="sign"'):page.index('id="sign"') + 120])


class TestRefusalsAreAnnounceable(Pr31HttpFixture):
    def test_a_rejected_action_returns_the_fields_the_alert_shows(self):
        status, error = self.call("POST", "/v1/batches/BAT-DOES-NOT-EXIST/holds",
                                  {"scope_type": "BATCH", "concern_text": "x"},
                                  token=self.admin_tok)
        self.assertGreaterEqual(status, 400, error)
        self.assertTrue(error["code"])
        self.assertTrue(error["message"])
        self.assertIn("next_actions", error)
        # ``fail()`` renders exactly code, message and next actions.
        script = ui.PAGES["/app/stop-report"]()
        self.assertIn("error.code", script)
        self.assertIn("error.nextActions", script)
        self.assertIn('role="alert"', script)

    def test_sensitive_actions_still_need_a_session(self):
        status, body = self.call("POST", "/v1/projects/%s/exports" % self.pid,
                                 {"purpose": "x", "audience": "y", "profile": "FULL"})
        self.assertEqual(status, 401, body)

    def test_an_unknown_scope_is_refused_with_a_correctable_code(self):
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": self.pid, "opening_litres_raw": "1 kL",
            "opening_state": "measured", "event_purpose": "COMMISSIONING_DISCHARGE",
        }, token=self.admin_tok)
        self.assertEqual(status, 201, batch)
        status, body = self.call("POST", f"/v1/batches/{batch['id']}/holds",
                                 {"scope_type": "GALAXY", "concern_text": "x"},
                                 token=self.admin_tok)
        self.assertGreaterEqual(status, 400, body)
        self.assertTrue(body["code"], body)
        self.assertIn("next_actions", body)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
