# 47 — The instrument is scoped on six dimensions, and its validity is a state

**Decision.** An instrument is scoped to jurisdiction, holder, parcel, phase,
point and stream, and every one of those dimensions is checked before it may
satisfy an obligation (`app/authority.py:instrument_scope_check`). Validity is a
state with a reason, not a date comparison: `WITHIN_PRINTED_VALIDITY`,
`CONTINUING_VALIDITY_DETERMINED`, `EXPIRED_SCOPE_DETERMINATION_REQUIRED`,
`UNRESOLVED_TRANSITION`, and the states that never pass at all. Supersession and
cancellation are relations with their own events, exemptions are a species of
instrument rather than an exception, and a documented scope determination is the
only thing that cures an old printed date.

## Why

A14 is a small test with a long shadow: *an expired-looking historical order
plus a generic continuing-validity rule; require a documented scope
determination; a blank expiry never passes.* Each clause names a way an
instrument can be misunderstood.

* **An old printed date is not an expiry.** Orders that are decades old are
  routinely treated as continuing by the authority that issued them. The system
  cannot know that, so it must be able to record *that someone determined it*,
  by document, and must refuse to infer it from a general rule.
* **A blank date is not an open-ended date.** "No expiry printed" is the most
  dangerous state of all, because it looks permanent to a reader who wants it to
  be. It never passes, and no determination cures it: a determination can speak
  to whether an ended order still speaks; it cannot invent an end date.
* **Scope is where instruments go wrong quietly.** An order issued to another
  entity, for another parcel, in another jurisdiction, satisfies the *proposal*
  perfectly — it just does not authorise the person relying on it. Recording the
  holder and then never comparing it, which is what the pilot did, is worse than
  not recording it: it looks like diligence.
* **Cancellation and supersession are different facts.** A cancelled authority
  is withdrawn; a superseded one is replaced. Treating both as "status" hides the
  question an auditor asks (was the later letter a continuation or a new basis?),
  so each has its own event, its own basis, and its own refusal codes.

## What was chosen

* **Six named axes, one function.** `instrument_scope_check` returns the exact
  codes, and the assessment carries each instrument's `scope_ok` and
  `scope_reasons` so the refusal is visible without re-deriving it.
* **A blank is reported, never inherited** — for jurisdiction, holder and parcel,
  the three dimensions that make an order *someone's*. Phase, point and stream
  are narrowing dimensions and compare only when the instrument states them.
* **Validity as a state machine**, with a reason code per state, because the
  difference between "expired" and "in transition" is the difference between
  finding out and asking.
* **A determination is a finding** (`basis_kind='documented_determination'`) and
  therefore carries the reviewer, the grant, the scope and the document. It is
  recorded through `POST /v1/scope-determinations`, which refuses an empty
  citation.
* **Supersession validated at record time**: the predecessor exists, is the same
  issuer's act, is not cancelled, and has no successor. Both rows record the
  relation.
* **Cancellation is an act**, reachable only through `cancel_instrument`, and it
  outranks a determination — the issuer's withdrawal is not something a reviewer
  can decide away.
* **Exemptions are instruments**, so they inherit scoping, printed dates,
  cancellation and the prohibition rule instead of needing their own path.

## Consequences

* An instrument can no longer satisfy anything merely by existing: the
  assessment now reports a validity and a scope verdict for every instrument on
  the profile version, including ones no finding cites.
* The seeded pilot refuses on its own fixture data — `EXPIRED_SCOPE_DETERMINATION_REQUIRED`
  with exit 3 from `python3 -m app.authority instruments` — so A14 is
  demonstrable without writing a test.
* Existing positive fixtures had to state jurisdiction, holder and parcel. That
  is the intended cost: the model now asks the question the statute asks.
* PR-04's rule (a profile change clears eligibility) is undisturbed; PR-34's
  dimension outcomes gain `EXEMPTION` as a mode, and a prohibition still forces
  `HELD` with every reason preserved.
