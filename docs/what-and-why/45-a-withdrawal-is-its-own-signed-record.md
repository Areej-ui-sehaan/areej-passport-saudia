# 45 — A withdrawal is its own signed record

**Decision.** A withdrawal of an authorisation is recorded as
`decision_withdrawals` — a signed record that names the decision it withdraws,
carries the issuer that issued that decision, is verified by an independent
officer, and is the only thing that un-seats the authorisation in the status
computation.

## Why

PRD §01 says a batch passport is "the versioned record of … the authority's
response and its eventual disposition", and that a signed passport "can document
a refusal, a withdrawal or an unresolved disagreement just as clearly as an
authorisation". §14 adds the invariant: "a later decision references the previous
one and carries its own authority."

Refusals were representable (`REFUSAL`, `DIVERSION` intents), and unresolved
disagreement had its own module (PR-23 disputes). A **withdrawal** did not: the
decision intents had no value for it, a decision had no reference back to an
earlier one, and the status view treated a withdrawn authorisation as still on
file. That is a product statement that the record could not honour — the exact
kind of gap a reviewer would find by trying to write the sentence down in the
system.

## What was chosen

* **Its own table, not a new intent.** `decisions.intent` is constrained by a
  `CHECK`; altering that constraint on an existing database means rebuilding the
  table. A separate record is also more faithful: a withdrawal is an *act about
  another record*, not another kind of decision.
* **The issuer withdraws its own act.** `issuer_org_id` must equal the decision's
  issuer (or its issuer person), and the recorder may never be the issuer —
  the same `RECORDER_CANNOT_BE_ISSUER` rule that PR-16 applies to the decision
  itself. A withdrawal from a different authority is refused
  (`ISSUER_MISMATCH`).
* **Only a verified authorisation can be withdrawn.** `DECISION_NOT_VERIFIED`
  for a pending decision (nothing is relied on, so nothing needs withdrawing) and
  `ONLY_AUTHORISATION_CAN_BE_WITHDRAWN` for a refusal or a diversion.
* **Verification is independent.** The withdrawal starts `pending`, an officer
  holding `decision_verify` verifies or rejects it, and only a *verified*
  withdrawal removes the authorisation.
* **Status names it.** A verified withdrawal removes the decision from the
  applicable set and adds `EXTERNAL_AUTHORISATION_WITHDRAWN` with the withdrawal
  and its reference; the withdrawal stays in the histories, so the record still
  says what was authorised, by whom, and who withdrew it.

## Consequences

* A case can now reach `REVIEW_REQUIRED` because its authorisation was withdrawn
  rather than because nothing was ever recorded — the reason code distinguishes
  them, and both are honest.
* The decision record is append-only in the sense that matters: nothing is
  deleted or edited; the authorisation remains readable and is marked withdrawn.
* A rejected withdrawal changes nothing about reliance, and is itself part of the
  record — a mistaken withdrawal claim is visible, not silently discarded.
* Every future "a later record references an earlier one" case (supersession,
  correction, replacement decision) now has a pattern to follow: own row, own
  issuer, own verification, status reason named.
