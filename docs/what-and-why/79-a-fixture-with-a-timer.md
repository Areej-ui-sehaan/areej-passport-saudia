# 79 — A fixture with a timer

The suite was green at 23:59 on 31 December and had thirteen failures by 00:01. Nothing had been
deployed, nothing edited. The failures were in the decision record, in standing determinations, in
key-trust resolution, in lab scope — four subsystems that share one property: they are asked a
question about **time**.

```
FAIL: test_rotated_key_is_resolved_by_its_window
AssertionError: 'INDETERMINATE_TRUST' != 'VERIFIED_WITHIN_SCOPE'
  reasons: [{'code': 'SIGNER_KEY_NOT_VALID_AT_SIGNING_TIME'}]
```

The code was right both times. A key window that ends at `2027-01-01T00:00:00Z` is a valid window
until midnight and an expired one after, and the fixture that wrote it meant "valid now". The test
did not fail because the software changed; it failed because **the fixture was a claim about when
the test runs**, dressed as data.

Every long-lived repository accumulates these. They are easy to write — a date in the future reads
as "far away" — and nearly impossible to spot in review, because the reviewer's clock agrees with
the author's. They surface years later, at midnight, as "flaky tests", which is the wrong lesson:
the test was not flaky, it was precise, and it was measuring the calendar.

There are only two honest ways to write a dated fixture, and they are opposites:

**If the fixture must be true now, derive it from now.** `tests/clock.open_window()` returns a
window a year either side of the moment of the call; `expired_window()` closes yesterday;
`never()` is a century ahead, because a sentinel that eventually becomes a real date is the same
bug with a longer timer. The fixture then means what it says: "a row in force today".

**If the fixture describes a fixed moment, pin it entirely in the past.** A lab report sampled on
2026-10-07 and the certificate that covers it are about that instant, never about the clock. They
need literal dates — and making *those* relative is the interesting mistake, because a certificate
built from "now minus a year" drifts away from a sample that never moves, so the test would rot in
the same way, only slower and less visibly.

The rule that follows is checkable, which is why this repository has a test rather than a
paragraph: **no literal window may reach into the future.** Past literals are facts; future
literals are timers. On top of that, the three modules that build live records may not use literal
windows at all, and the six modules with pinned certificates must name the instant they pin *to*,
so that the exemption is a claim the test makes out loud.

Two things are deliberately outside the rule. The demo fixture is a historical case — a
commissioning discharge in October 2026, a consent printed for 2026 — and its dates are the story,
not a timer; rewriting them would make the demo a different case. And the scan cannot see the
fixture nobody has written yet: a new live record in a new module with a literal window will pass
review and fail at midnight. The guard is a proof about today's suite. Naming that limit is part
of the point — a check that claims more than it does is the same failure in a different costume as
a fixture that claims to be about a row when it is about a date.
