# 48 — Three obligations, three kinds of support, and a prohibition that outranks

**Decision.** Site, network and destination obligations are evaluated
independently, each with its own `outcome`, `mode`, `reasons` and `supports`
(`app/authority.py:evaluate`). Three kinds of support are kept apart rather than
folded into one "satisfied": an instrument-backed finding, a **standing basis**
that covers a class of events inside its own window, and an **event-specific
decision** that covers exactly one event and may refuse it. A **verified
inapplicability** is a finding plus a second officer's confirmation. A verified
no-discharge restriction forces `HELD` and the reasons of the positive reply stay
in the record.

## Why

A15's negative fixture is a set of documents that each look like acceptance from
one step away: a CETP membership, a drainage connection record, and a domestic-STP
order. None of them names the industrial stream, and the pilot must be able to
say *which* dimension each fails to prove rather than producing a general
"review required". That is why the dimensions are separate and why each
insufficient document has its own code.

The positive side is subtler, and it is what "support a standing basis,
event-specific decision and verified inapplicability separately" is really
about. A CETP operator's standing acceptance covers a *class* of discharges; a
particular load can still be refused, and the refusal must win for that event
without erasing the standing basis. A decision recorded against one event must
not silently authorise the next one. And a reviewer's opinion that "this
obligation does not arise here" is exactly the kind of finding that is most
dangerous when one person can enter it and immediately rely on it — hence the
word *verified*.

## What was chosen

* **One dimension object, four fields.** `outcome`, `mode`, `reasons`,
  `supports[]`. The overall status is derived from the three dimensions; nothing
  summarises a route into a single boolean.
* **A standing basis carries a window** (`valid_from`, `valid_to`) and an
  `event_class`; out of window is `STANDING_BASIS_OUT_OF_WINDOW`, not a pass.
* **An event decision carries its event** (`event_ref`) and its outcome
  (`accepted` / `refused`). Without the event in the assessment there is
  `EVENT_REFERENCE_REQUIRED`; with a different one,
  `EVENT_DECISION_OTHER_EVENT`; a refusal produces `REFUSED`, which outranks the
  standing basis but never a prohibition.
* **Verification is a different officer's act** for both documents and
  inapplicabilities (`VERIFIER_MUST_DIFFER`, `ALREADY_VERIFIED`), with a new
  `finding_verify` action held by the decision officer and the records officer.
* **Missing-basis reasons are emitted for every dimension whatever the overall
  status**, so a `HELD` case records what the positive reply contained instead of
  replacing it with the restriction.
* **An unverified prohibition document does nothing.** "Verified" is not
  decoration on a record; it is the condition of reliance.

## Consequences

* A case can now be simultaneously satisfied on one dimension, refused on
  another and missing a basis on a third, and the report says so in three
  sentences rather than one.
* Recording evidence no longer implies relying on it: the recorder and the
  verifier are different people, and the assessment shows which documents are
  still unverified.
* The seeded pilot demonstrates all three supports in their unverified or
  event-bound state, so the A15 fixture is honest the moment it is loaded.
* `HELD` remains a status about a prohibition, not about a missing basis: a case
  with nothing on file is `REVIEW_REQUIRED`, and only a verified restriction
  (finding or document) holds it.
