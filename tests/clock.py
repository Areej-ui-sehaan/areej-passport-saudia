"""PR-70: fixtures relative to now, so the suite cannot expire at midnight.

On 2027-01-01T00:00:00Z thirteen tests failed that had passed an hour earlier, and nothing in
the code had changed. The cause was a fixture: a decision row was recorded effective
``2026-01-01T00:00:00Z`` until ``2027-01-01T00:00:00Z``, and the record's whole point is that a
row is ``CURRENT`` or it is not. At midnight the window closed and the row stopped being
current — correctly. The test was asserting the code's behaviour; the fixture was asserting the
calendar.

A fixture with a literal end date in the future is a test with a timer on it. Two rules follow,
and this module exists to make the first one easy and the second one checkable:

* **A fixture that must be true *now* is built from this module.** ``open_window()`` returns a
  window that opens a year ago and closes a year from now; ``expired_window()`` returns one that
  closed yesterday; ``never()`` is the far-future sentinel a grant or a policy uses to mean
  "does not expire" without naming a date that will matter.
* **A fixture that describes a fixed historical moment keeps its literal dates.** A lab report
  sampled on 2026-10-07 and the certificate that covers it are history: they are compared to
  that instant, never to the clock, and making them relative would slowly slide the sample out
  of its own window. Those literals are safe forever, and ``tests/test_pr70_clock.py`` says so
  explicitly rather than pretending they are the same kind of thing.

The rule is about *time*, not about dates: a date is a fact, a window that has to contain the
present is a claim about when the test runs.
"""
from __future__ import annotations

from datetime import timedelta

from app.util import iso_z, now_dt

#: How far the fixtures look by default: a year either side, which is long enough that a run
#: at any hour of any day sits comfortably inside the window.
YEAR = 365


def instant(*, days: int = 0, hours: int = 0) -> str:
    """An ISO-8601 instant, ``days``/``hours`` away from the moment of the call."""
    return iso_z(now_dt() + timedelta(days=days, hours=hours))


def day(*, days: int = 0) -> str:
    """A plain ``YYYY-MM-DD`` date, ``days`` away from the moment of the call."""
    return (now_dt() + timedelta(days=days)).date().isoformat()


def open_window(*, back: int = YEAR, ahead: int = YEAR) -> tuple:
    """A window that opened ``back`` days ago and closes ``ahead`` days from now."""
    return instant(days=-back), instant(days=ahead)


def open_days(*, back: int = YEAR, ahead: int = YEAR) -> tuple:
    """``open_window`` for fixtures that take dates rather than instants."""
    return day(days=-back), day(days=ahead)


def expired_window(*, closed: int = 1, length: int = YEAR) -> tuple:
    """A window that closed ``closed`` days ago — expired, deterministically, forever."""
    return instant(days=-closed - length), instant(days=-closed)


def expired_days(*, closed: int = 1, length: int = YEAR) -> tuple:
    """``expired_window`` for fixtures that take dates rather than instants."""
    return day(days=-closed - length), day(days=-closed)


def never_day() -> str:
    """``never()`` for fixtures that take a plain date rather than an instant."""
    return day(days=YEAR * 100)


def never() -> str:
    """The sentinel for "no end": a century from now, which no run will reach.

    Used where the fixture means *does not expire* — a grant that stays live, a policy in
    force. It is deliberately not ``2099-01-01``: a sentinel that one day becomes a real date
    is the same bug with a longer timer.
    """
    return instant(days=YEAR * 100)
