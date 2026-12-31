"""PR-31 access (PRD 11): WCAG 2.2 AA for the core paths.

The acceptance test for this slice is behavioural — complete a return, a stop
report and an export with a keyboard and a screen reader, and at 200% zoom no
decision text is hidden.  What can be asserted here is the structure that makes
those runs possible, plus the honesty of the claim: the audit must pass on the
pages that ship and must *fail* when a defect is injected.
"""
from __future__ import annotations

import re
import unittest

from app import accessibility, ui


def parsed(html):
    return accessibility.parse(html)


def rules_for(html):
    return accessibility.css_rules("".join(parsed(html).css_chunks))


def finding(html, rule, source="page"):
    report = accessibility.audit_page(html, source)
    return {item["rule"]: item for item in report["findings"]}[rule]


class TestPagesShipTheCorePaths(unittest.TestCase):
    def test_every_core_path_renders_a_complete_document(self):
        for path, renderer in ui.PAGES.items():
            with self.subTest(path=path):
                html = renderer()
                self.assertTrue(html.startswith("<!doctype html>\n<html lang=\"en\">"), path)
                self.assertIn("</html>", html)
                root = parsed(html).root
                self.assertEqual(len(list(root.find("main"))), 1, path)
                self.assertEqual(len(list(root.find("h1"))), 1, path)
                self.assertTrue(list(root.find("title"))[0].text().strip(), path)

    def test_the_three_acceptance_flows_have_their_own_page(self):
        self.assertIn("/app/return", ui.PAGES)
        self.assertIn("/app/stop-report", ui.PAGES)
        self.assertIn("/app/export", ui.PAGES)
        return_page = ui.PAGES["/app/return"]()
        self.assertIn("/v1/batches", return_page)
        self.assertIn("/declaration-assertion", return_page)
        stop_page = ui.PAGES["/app/stop-report"]()
        self.assertIn("/holds", stop_page)
        self.assertIn("protective stop", stop_page)
        export_page = ui.PAGES["/app/export"]()
        self.assertIn("/exports", export_page)
        self.assertIn("audience", export_page)

    def test_navigation_marks_the_current_path(self):
        for path, renderer in ui.PAGES.items():
            with self.subTest(path=path):
                root = parsed(renderer()).root
                current = [link.attrs["href"] for link in root.find("a")
                           if link.attrs.get("aria-current") == "page"]
                self.assertEqual(current, [path])

    def test_pages_need_no_build_step_or_remote_asset(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                self.assertNotIn("http://", html.replace("http://www.w3.org", ""))
                self.assertNotIn("https://", html)
                self.assertNotIn("<link rel=\"stylesheet\"", html)
                self.assertNotIn("<iframe", html)


class TestAuditPassesOnWhatShips(unittest.TestCase):
    def setUp(self):
        self.report = accessibility.audit_pages()

    def test_the_audit_passes_with_no_failures(self):
        self.assertTrue(self.report["passed"], self.report["failures"])
        self.assertEqual(self.report["failures"], [])
        self.assertEqual(self.report["checks_passed"], self.report["checks"])

    def test_every_named_criterion_is_reported_with_a_state(self):
        criteria = {item["criterion"]: item for item in self.report["criteria"]}
        for criterion, level, name in accessibility.CRITERIA:
            with self.subTest(criterion=criterion):
                self.assertIn(criterion, criteria)
                self.assertEqual(criteria[criterion]["level"], level)
                self.assertEqual(criteria[criterion]["name"], name)
                self.assertEqual(criteria[criterion]["state"], "PASS")

    def test_the_headline_criteria_are_actually_covered(self):
        covered = {item["criterion"] for item in self.report["criteria"]}
        for criterion in ("1.4.1", "1.4.4", "1.4.10", "2.1.1", "2.4.1",
                          "2.4.7", "3.3.1", "3.3.2", "3.3.4", "4.1.2", "4.1.3"):
            self.assertIn(criterion, covered)

    def test_what_cannot_be_checked_is_declared_not_claimed(self):
        manual = {item["criterion"] for item in self.report["manual"]}
        self.assertIn("2.1.2", manual)   # a keyboard trap needs a person
        covered = {item["criterion"] for item in self.report["criteria"]}
        self.assertFalse(manual & covered)
        limits = " ".join(self.report["limits"]).lower()
        self.assertIn("screen reader", limits)
        self.assertIn("keyboard trap", limits)

    def test_contrast_is_measured_rather_than_asserted(self):
        criteria = {item["criterion"]: item for item in self.report["criteria"]}
        self.assertEqual(criteria["1.4.3"]["state"], "PASS")
        self.assertEqual(criteria["1.4.11"]["state"], "PASS")
        page = self.report["pages"][0]
        contrast = {item["rule"]: item for item in page["findings"]}["text_contrast"]
        self.assertTrue(any(":1" in row and "minimum" in row
                            for row in contrast["evidence"]), contrast["evidence"])
        body = contrast["evidence"][0]
        self.assertIn("#12211b on #f3f5f4 = 15.23:1", body)

    def test_zoom_claim_is_read_from_the_markup(self):
        zoom = self.report["zoom"]
        self.assertTrue(zoom["viewport_allows_zoom"])
        self.assertTrue(zoom["reflow_single_column"])
        self.assertTrue(zoom["decision_text_not_clipped"])
        self.assertFalse(zoom["decision_text_hidden"])

    def test_the_audit_page_is_itself_accessible(self):
        report = accessibility.audit_page(accessibility.report_page(), "/app/audit")
        self.assertTrue(report["passed"], report["failures"])


class TestKeyboardAndFocus(unittest.TestCase):
    def test_a_skip_link_is_first_and_resolves_to_main(self):
        for path, renderer in ui.PAGES.items():
            with self.subTest(path=path):
                html = renderer()
                self.assertIn('<a class="skip" href="#main">', html)
                self.assertTrue(finding(html, "skip_link")["status"] == "PASS")
                self.assertLess(html.index('class="skip"'), html.index("<main"))

    def test_focus_is_visible_and_never_removed(self):
        html = ui.render_index()
        focus_rules = [(selector, declarations) for selector, declarations in rules_for(html)
                       if ":focus-visible" in selector and "outline" in declarations]
        self.assertTrue(focus_rules)
        widths = [declarations["outline"].split()[0] for _, declarations in focus_rules]
        self.assertTrue(all(width.endswith("px") and float(width[:-2]) >= 2
                            for width in widths), widths)
        self.assertNotIn("outline: none", html)
        self.assertNotIn("outline:none", html)

    def test_no_pointer_only_handlers_and_no_tabindex_hijack(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                self.assertEqual(finding(html, "keyboard_operable")["status"], "PASS")
                self.assertEqual(finding(html, "focus_order")["status"], "PASS")
                self.assertIsNone(re.search(r'\son(click|mousedown|mouseover|dblclick)=', html))

    def test_every_control_is_a_native_control_with_a_name(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                root = parsed(html).root
                rows = accessibility._labelled_controls(root)
                self.assertTrue(rows, path)
                self.assertTrue(all(row[1] for row in rows), rows)
                self.assertEqual(finding(html, "control_names")["status"], "PASS")
                self.assertEqual(finding(html, "button_types_declared")["status"], "PASS")

    def test_groups_of_choices_sit_in_a_labelled_fieldset(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                root = parsed(html).root
                for fieldset in root.find("fieldset"):
                    legends = [node for node in fieldset.walk() if node.tag == "legend"]
                    self.assertTrue(legends, path)
                    self.assertTrue(legends[0].text().strip(), path)

    def test_buttons_keep_the_minimum_target_size(self):
        self.assertEqual(finding(ui.render_index(), "target_size")["status"], "PASS")


class TestScreenReaderStatus(unittest.TestCase):
    def test_every_page_has_a_named_status_region_with_text(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                self.assertIn('id="status"', html)
                self.assertIn('role="status"', html)
                self.assertIn('aria-live="polite"', html)
                self.assertEqual(finding(html, "status_messages_available")["status"],
                                 "PASS")

    def test_results_are_announced_not_only_rendered(self):
        for path in ("/app/return", "/app/stop-report", "/app/export",
                     "/app/signing-review"):
            html = ui.PAGES[path]()
            with self.subTest(path=path):
                self.assertIn("announce(", html)
                self.assertIn("$(\"#status\")", html.replace("$('#status')", "$(\"#status\")"))

    def test_errors_land_in_a_focusable_alert(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                self.assertIn('role="alert"', html)
                self.assertIn('tabindex="-1"', html)
                self.assertEqual(finding(html, "error_region_focusable")["status"], "PASS")
                self.assertIn("box.focus()", html)

    def test_status_is_never_carried_by_colour_alone(self):
        example = ui.render_index()
        badges = [node for node in parsed(example).root.walk()
                  if "status" in node.cls.split()]
        self.assertEqual(len(badges), 3)
        for badge in badges:
            text = badge.text().strip()
            self.assertRegex(text, r"[A-Z]{3,}", text)
            self.assertTrue(any(child.attrs.get("aria-hidden") == "true"
                                for child in badge.walk()), text)
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                for badge in (node for node in parsed(html).root.walk()
                              if "status" in node.cls.split()):
                    self.assertTrue(any(child.attrs.get("aria-hidden") == "true"
                                        for child in badge.walk()),
                                    badge.text())
                status_css = [declarations for selector, declarations in rules_for(html)
                              if selector.strip() == ".status"]
                self.assertTrue(status_css, path)
                self.assertIn("border", status_css[0], path)
                # Every runtime badge goes through the same symbol-plus-word helper.
                self.assertIn("function badge(word, kind)", html)
                self.assertIn('<span aria-hidden="true">■</span>', html)

    def test_the_palette_is_not_the_only_difference(self):
        html = ui.render_index()
        for word in ("HELD", "REVIEW", "READY"):
            self.assertIn(word, html)


class TestZoomAndReflow(unittest.TestCase):
    def test_zoom_is_not_blocked(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                viewport = re.search(r'<meta name="viewport" content="([^"]+)"', html)
                self.assertIsNotNone(viewport, path)
                self.assertNotIn("user-scalable=no", viewport.group(1).replace(" ", ""))
                self.assertNotIn("maximum-scale", viewport.group(1))
                self.assertEqual(finding(html, "resize_text")["status"], "PASS")

    def test_text_is_measured_in_relative_units(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                self.assertIn("html { font-size: 100%", html)
                self.assertIsNone(re.search(r"font-size:\s*\d+px", html))

    def test_the_layout_reflows_to_one_column(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                self.assertIn("@media (max-width: 40rem)", html)
                self.assertEqual(finding(html, "reflow")["status"], "PASS")
                self.assertNotIn("overflow-x: hidden", html)

    def test_no_decision_text_is_clipped_or_pinned_to_one_line(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                self.assertEqual(finding(html, "text_not_clipped")["status"], "PASS")
                self.assertIsNone(re.search(r"white-space:\s*nowrap", html))

    def test_focused_controls_scroll_clear_of_the_top(self):
        for path, renderer in ui.PAGES.items():
            html = renderer()
            with self.subTest(path=path):
                self.assertIn("scroll-margin-top", html)
                self.assertEqual(finding(html, "focus_not_obscured")["status"], "PASS")
                self.assertNotIn("position: sticky", html)


class TestReviewBeforeSigning(unittest.TestCase):
    def setUp(self):
        self.html = ui.PAGES["/app/signing-review"]()
        self.root = parsed(self.html).root

    def test_the_review_comes_before_the_sign_control(self):
        self.assertIn('id="review-h"', self.html)
        self.assertLess(self.html.index('id="review-summary"'),
                        self.html.index('id="sign"'))

    def test_signing_starts_disabled_until_the_review_is_confirmed(self):
        sign = self.root.by_id("sign")
        self.assertIn("disabled", sign.attrs)
        self.assertEqual(sign.attrs["type"], "submit")
        self.assertIn('id="reviewed"', self.html)
        self.assertIn('$("#reviewed").checked', self.html)
        self.assertIn("$(\"#sign\").disabled = !$(\"#reviewed\").checked", self.html)
        self.assertEqual(finding(self.html, "review_before_signing")["status"], "PASS")

    def test_the_review_lists_what_will_be_signed(self):
        summary = self.root.by_id("review-summary")
        self.assertIsNotNone(summary)
        terms = [node.text().strip() for node in summary.walk() if node.tag == "dt"]
        for term in ("Revision", "Case", "Quantity", "Declaration", "Sealed",
                     "Decision on record", "Conditions", "What you are signing"):
            self.assertIn(term, terms)

    def test_the_review_is_read_only(self):
        review = self.root.by_id("review")
        inputs = [node for node in review.walk()
                  if node.tag in {"input", "select", "textarea"}]
        self.assertTrue(inputs)  # the confirmation checkbox only
        for node in inputs:
            self.assertEqual(node.attrs.get("id"), "reviewed")
        self.assertNotIn("<form", self.html[self.html.index('id="review"'):])


class TestThePagesCallRealEndpoints(unittest.TestCase):
    """Every path a page builds is registered, so no button is decorative."""

    CALLS = (
        ("GET", "/v1/dev/users"),
        ("POST", "/v1/dev/sessions"),
        ("GET", "/v1/me"),
        ("GET", "/v1/projects"),
        ("GET", "/v1/projects/PRJ-X"),
        ("POST", "/v1/projects/PRJ-X/exports"),
        ("POST", "/v1/batches"),
        ("POST", "/v1/batches/BAT-X/holds"),
        ("GET", "/v1/revisions/REV-X"),
        ("GET", "/v1/revisions/REV-X/decisions"),
        ("POST", "/v1/revisions/REV-X/declaration-assertion"),
        ("POST", "/v1/signing/challenges"),
    )

    def test_every_endpoint_the_pages_use_is_registered(self):
        import json

        from app.errors import ApiError
        from app.http_api import Router
        from tests.support import seeded_store

        router = Router(seeded_store(), dev_mode=True)
        for method, path in self.CALLS:
            with self.subTest(method=method, path=path):
                try:
                    router.dispatch(method, path, {}, json.dumps({}).encode())
                except ApiError as error:
                    self.assertNotEqual(
                        error.status, 404,
                        f"{method} {path} is not registered on the server")
                except Exception as error:  # pragma: no cover - shape guard
                    self.fail(f"{method} {path} raised {error!r}")

    def test_the_paths_appear_in_the_pages_that_use_them(self):
        pairs = {
            "/app/return": ("/v1/batches", "/declaration-assertion"),
            "/app/stop-report": ("/holds", "/v1/batches/"),
            "/app/export": ("/v1/projects", "/exports"),
            "/app/signing-review": ("/v1/revisions/", "/decisions",
                                    "/v1/signing/challenges"),
        }
        for path, needles in pairs.items():
            html = ui.PAGES[path]()
            with self.subTest(path=path):
                for needle in needles:
                    self.assertIn(needle, html, needle)


class TestTheAuditActuallyFails(unittest.TestCase):
    """Inject one defect at a time; the matching rule must catch it."""

    def test_missing_skip_link_is_caught(self):
        html = ui.render_index().replace('<a class="skip" href="#main">Skip to main content</a>', "")
        self.assertEqual(finding(html, "skip_link")["status"], "FAIL")

    def test_removed_outline_is_caught(self):
        html = ui.render_index().replace("outline: 3px solid var(--focus);", "outline: none;")
        self.assertEqual(finding(html, "focus_visible")["status"], "FAIL")

    def test_blocked_zoom_is_caught(self):
        html = ui.render_index().replace(
            'content="width=device-width, initial-scale=1"',
            'content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no"')
        self.assertEqual(finding(html, "resize_text")["status"], "FAIL")

    def test_missing_language_is_caught(self):
        html = ui.render_index().replace('<html lang="en">', "<html>")
        self.assertEqual(finding(html, "html_lang_declared")["status"], "FAIL")

    def test_unlabelled_control_is_caught(self):
        html = ui.render_index().replace(
            '<label for="person">Demo person</label>', "")
        self.assertEqual(finding(html, "control_names")["status"], "FAIL")

    def test_colour_only_state_is_caught(self):
        html = ui.render_index().replace(
            '<span class="status status--held"><span aria-hidden="true">■</span> HELD — stop in force</span>',
            '<span class="status status--held"></span>')
        self.assertEqual(finding(html, "status_not_colour_only")["status"], "FAIL")

    def test_status_without_announcement_is_caught(self):
        html = ui.PAGES["/app/export"]().replace("announce(", "console.log(")
        self.assertEqual(finding(html, "status_messages_available")["status"], "FAIL")

    def test_fixed_height_text_is_caught(self):
        html = ui.render_index().replace(
            "dl.summary dd { margin: 0; overflow-wrap: anywhere; }",
            "dl.summary dd { margin: 0; height: 2rem; overflow: hidden; }")
        self.assertEqual(finding(html, "text_not_clipped")["status"], "FAIL")

    def test_nowrap_on_decision_text_is_caught(self):
        html = ui.PAGES["/app/signing-review"]().replace(
            "dl.summary dd { margin: 0; overflow-wrap: anywhere; }",
            "dl.summary dd { margin: 0; white-space: nowrap; }")
        self.assertEqual(finding(html, "text_not_clipped")["status"], "FAIL")

    def test_enabled_signing_before_review_is_caught(self):
        html = ui.PAGES["/app/signing-review"]().replace(
            '<button id="sign" type="submit" form="sign-form" disabled',
            '<button id="sign" type="submit" form="sign-form"')
        self.assertEqual(finding(html, "review_before_signing")["status"], "FAIL")

    def test_positive_tabindex_is_caught(self):
        html = ui.render_index().replace(
            '<button id="sign-in" type="button">',
            '<button id="sign-in" type="button" tabindex="3">')
        self.assertEqual(finding(html, "focus_order")["status"], "FAIL")

    def test_pointer_only_handler_is_caught(self):
        html = ui.render_index().replace(
            '<button id="sign-in" type="button">',
            '<button id="sign-in" type="button" onclick="startSession()">')
        self.assertEqual(finding(html, "keyboard_operable")["status"], "FAIL")

    def test_the_report_page_turns_red_when_a_page_fails(self):
        broken = dict(ui.PAGES)
        broken["/app/export"] = ui.render_export_page().replace(
            '<a class="skip" href="#main">Skip to main content</a>', "")
        report = accessibility.audit_pages(broken)
        self.assertFalse(report["passed"])
        self.assertEqual([item["rule"] for item in report["failures"]], ["skip_link"])
        failing = {item["criterion"]: item["state"] for item in report["criteria"]}
        self.assertEqual(failing["2.4.1"], "FAIL")
        self.assertEqual(failing["4.1.3"], "PASS")


class TestCommandLineReport(unittest.TestCase):
    def test_report_command_prints_the_result_and_exits_zero(self):
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = accessibility._cli(["report"])
        self.assertEqual(code, 0)
        text = buffer.getvalue()
        self.assertIn("target: WCAG 2.2 AA", text)
        self.assertIn("RESULT PASS", text)
        self.assertIn(f"{accessibility.audit_pages()['checks']}/"
                      f"{accessibility.audit_pages()['checks']}", text)

    def test_json_flag_emits_the_whole_report(self):
        import contextlib
        import io
        import json

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = accessibility._cli(["report", "--json"])
        self.assertEqual(code, 0)
        report = json.loads(buffer.getvalue())
        self.assertTrue(report["passed"])
        self.assertEqual(report["target"], "WCAG 2.2 AA")

    def test_a_failing_report_exits_three(self):
        import contextlib
        import io
        from unittest import mock

        buffer = io.StringIO()
        with mock.patch.object(accessibility, "audit_pages",
                               return_value={"passed": False, "pages": [],
                                             "failures": [], "checks": 0,
                                             "checks_passed": 0,
                                             "criteria": [], "manual": [],
                                             "zoom": {"decision_text_hidden": False},
                                             "target": "WCAG 2.2 AA",
                                             "summary": "injected failure"}):
            with contextlib.redirect_stdout(buffer):
                code = accessibility._cli(["report"])
        self.assertEqual(code, 3)

    def test_bad_arguments_are_refused(self):
        import contextlib
        import io

        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(accessibility._cli(["nonsense"]), 2)
            self.assertEqual(accessibility._cli(["--page"]), 2)
            self.assertEqual(accessibility._cli(["report", "--page", "/nope"]), 2)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(accessibility._cli(["report", "--page", "/app/export"]), 0)
        self.assertIn("/app/export", buffer.getvalue())


class TestServedSurfaceWiring(unittest.TestCase):
    def test_the_page_map_is_what_the_server_serves(self):
        from app import http_api
        source = http_api.__file__
        with open(source, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("ui.PAGES", text)
        self.assertIn("ui.render_index()", text)
        self.assertIn("/v1/accessibility/audit", text)
        # The marker the server reports is the marker the module holds: asserting a
        # literal here meant every PR that bumped it broke this test, which taught
        # nothing about the wiring it exists to check.  PR-68 moved the marker into
        # `app.RELEASE`, so the source check follows it there and the value check
        # compares the served marker with the constant (the README's Current state
        # block is held to the same constant by tests/test_pr68_readme.py).
        from app import RELEASE
        from app.db import Store
        self.assertIn("from . import RELEASE", text)
        self.assertIn('"release": RELEASE', text)
        router = http_api.Router(Store(":memory:"), False)
        _, health = router.health(None, {}, {}, {})
        self.assertEqual(health["release"], RELEASE)

    def test_the_conformance_report_is_json_serialisable(self):
        import json
        report = accessibility.audit_pages()
        blob = json.dumps(report, sort_keys=True)
        self.assertGreater(len(blob), 1000)
        self.assertEqual(json.loads(blob)["target"], "WCAG 2.2 AA")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
