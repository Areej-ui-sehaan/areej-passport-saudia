"""PR-70: the suite cannot expire at midnight.

At `2027-01-01T00:00:00Z` thirteen tests failed that had passed minutes earlier, with no code
change: a decision row was recorded effective until exactly that instant, and the record's job is
to answer `CURRENT` or `NOT_CURRENT`. The window closed, the row aged, and the test — which was
asserting the code's behaviour — was really asserting the calendar.

`tests/clock.py` makes the fix easy. This module is what makes it stay fixed, and it states the
two rules it can actually check:

* **A literal window may only be in the past.** A past window is a fact — a record that expired
  in 2020 is expired at every future run — so it is deterministic forever. A literal window that
  reaches into the future is a timer: it means "valid today" and will mean "expired" on some
  date nobody chose. The suite may not contain one.
* **A fixture that must be true now is built from `tests.clock`.** The modules that build *live*
  records (`test_pr41_decision_record`, `test_http_pr41`, `test_pr25_verify`) may not hand a
  literal to any window key at all — not even a past one, because their records are read as of
  now and a past window would be a different test.
* **A fixture that describes a fixed historical moment keeps its literal dates.** A lab report
  sampled on 2026-10-07 and the certificate that covers it are compared to that instant, never to
  the clock; making them relative would slide the sample out of its own window within a couple of
  years. `test_the_historical_fixtures_stay_pinned_to_an_instant` requires those modules to name
  that instant, so the exemption is a claim they make rather than a hole in the rule.

What is *not* checked is the case nobody has written yet: a new live record in a new module with a
literal validity window. The scan is a proof about today's suite, not about tomorrow's.
"""
from __future__ import annotations

import ast
import glob
import os
import re
import unittest
from datetime import datetime, timezone

from tests import clock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Every key a window is written into.  One rule for all of them: a literal may be in the past,
#: never in the future.
WINDOW_KEYS = ("expires_at", "revoked_at", "effective_from", "effective_to",
               "valid_from", "valid_to", "recognised_from", "recognised_to", "signed_at")

#: Modules whose records are read as of *now*, so every window in them must move with the clock.
LIVE_CASE_MODULES = ("test_pr41_decision_record.py", "test_http_pr41.py",
                     "test_pr25_verify.py")

#: Modules that cover a fixed historical sample: they must say which instant they are about.
HISTORICAL_MODULES = ("test_pr37_lab_scope.py", "test_http_pr37.py", "test_pr10_evidence.py",
                      "test_http_pr10.py", "test_pr58_evidence_levels.py",
                      "test_custody_evidence_transport.py")


def parse(value: str):
    text = value.replace("Z", "+00:00")
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def time_literals(path: str) -> list:
    """`(line, key, value, parsed)` for every window key given a string literal."""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    out = []
    for node in ast.walk(tree):
        pairs = []
        if isinstance(node, ast.Call):
            pairs = [(k.arg, k.value) for k in node.keywords if k.arg]
        elif isinstance(node, ast.Dict):
            pairs = [(k.value, v) for k, v in zip(node.keys, node.values)
                     if isinstance(k, ast.Constant) and isinstance(k.value, str)]
        for key, value in pairs:
            if key in WINDOW_KEYS and isinstance(value, ast.Constant) \
                    and isinstance(value.value, str) and parse(value.value):
                out.append((node.lineno, key, value.value, parse(value.value)))
    return out


def test_modules() -> list:
    return sorted(glob.glob(os.path.join(ROOT, "tests", "test_*.py")))


class TestTheClock(unittest.TestCase):
    def test_an_open_window_contains_today_and_next_month(self):
        start, end = clock.open_window()
        self.assertLess(parse(start), parse(clock.instant()))
        self.assertGreater(parse(end), parse(clock.instant(days=30)))

    def test_a_window_built_now_is_still_open_a_year_later(self):
        _, end = clock.open_window()
        self.assertGreater(parse(end), parse(clock.instant(days=clock.YEAR - 1)))

    def test_an_expired_window_has_already_closed(self):
        start, end = clock.expired_window()
        self.assertLess(parse(end), parse(clock.instant()))
        self.assertLess(parse(start), parse(end))

    def test_the_sentinel_is_beyond_any_run(self):
        self.assertGreater(parse(clock.never()), parse(clock.instant(days=clock.YEAR * 99)))
        self.assertGreater(len(clock.never_day()), 9)      # a plain YYYY-MM-DD

    def test_days_are_dates_and_instants_are_instants(self):
        self.assertRegex(clock.day(days=1), r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(clock.instant(days=1), r"^\d{4}-\d{2}-\d{2}T[0-9:.]+Z$")

    def test_open_days_and_expired_days_order_themselves(self):
        start, end = clock.open_days()
        self.assertLess(start, end)
        past_start, past_end = clock.expired_days()
        self.assertLess(past_start, past_end)
        self.assertLess(past_end, clock.day())


class TestNoFixtureExpires(unittest.TestCase):
    def test_no_window_reaches_into_the_future(self):
        now = parse(clock.instant())
        offenders = []
        for path in test_modules():
            for line, key, value, stamp in time_literals(path):
                if stamp > now:
                    offenders.append(f"{os.path.basename(path)}:{line} {key}={value!r}")
        self.assertEqual(offenders, [],
                         "a literal window that reaches into the future is a test with a timer "
                         "on it: build it with tests.clock, or date it in the past")

    def test_the_live_case_modules_name_no_window_at_all(self):
        offenders = []
        for name in LIVE_CASE_MODULES:
            for line, key, value, _ in time_literals(os.path.join(ROOT, "tests", name)):
                offenders.append(f"{name}:{line} {key}={value!r}")
        self.assertEqual(offenders, [])

    def test_the_scan_looks_at_the_whole_suite(self):
        files = test_modules()
        self.assertGreater(len(files), 100, "the scan is not reading the test tree")

    def test_the_historical_fixtures_stay_pinned_to_an_instant(self):
        # The exemption is a claim: these modules compare against a fixed moment, so they must
        # state one.  A lab report with no sample time is stamped "now", which is how PR-70's
        # last failure happened.
        pattern = re.compile(r"(sampled_at|issue_time)[\"']?\s*[=:]\s*[\"']20\d\d-")
        for name in HISTORICAL_MODULES:
            with open(os.path.join(ROOT, "tests", name), encoding="utf-8") as handle:
                text = handle.read()
            self.assertTrue(pattern.search(text),
                            f"{name} builds historical evidence without naming its instant")

    def test_the_live_case_modules_use_the_clock(self):
        for name in LIVE_CASE_MODULES:
            with open(os.path.join(ROOT, "tests", name), encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn("clock.", text, name)


if __name__ == "__main__":
    unittest.main()
