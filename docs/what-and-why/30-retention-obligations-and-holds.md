# ADR 30 — Retention by record class and holding party (PR-26)

**Status:** accepted · implemented (482 tests) · **PR:** PR-26
(`app/retention.py`) · **See also:** ADR 20 (protective holds), ADR 31
(disclosure classes), ADR 32 (exit)

## Context and problem

PRD §10 PR-26 asks to resolve retention obligations by **record class and
party**, retain originals and proof through every binding period and hold, and
log authorised disposition. The acceptance test is:

> cancel a contract during an unresolved hold → required records remain
> retrievable; one owner cannot lift another owner's hold.

Retention is where a records product is most tempted to delete. Two failure
modes matter more than any feature: an obligation that silently stops
applying, and a disposition that runs while something still binds.

## Decision

1. **Obligations are (record class × party × trigger × period) rows.** A
   schedule names the class (`CASE_RECORD`, `EVIDENCE_ORIGINALS`,
   `RECEIPTS_AND_DISPUTES`, `ACCESS_LOGS`, `SIGNER_IDENTITY`,
   …), an optional party organisation (`*` = every party), a trigger
   (`RECORDED`, `CASE_CLOSED`, `CONTRACT_END`), minimum and extension days, a
   disclosure status, a jurisdiction and a basis reference. An obligation is
   materialised per applicable class and party with its own `due_at`.
   Identical shapes are idempotent; a different shape for the same key is
   `SCHEDULE_CONFLICT`.
2. **Blocking is a closed set.** `PENDING_TRIGGER`, `ACTIVE` and `HELD` block
   a disposition. `OVERDUE` does **not**: once the minimum period has run, the
   obligation is satisfied and a retirement may be authorised. Preservation
   holds block independently of the schedule state.
3. **A hold belongs to the organisation that placed it.** Releasing it is
   bound to that organisation (`FOREIGN_RETENTION_HOLD` otherwise), a released
   hold cannot be released twice, and releasing one of several holds leaves
   the others binding. Preservation is the mechanism by which a utility or a
   contractor protects a record the other side would otherwise retire.
4. **Disposition is a request with a logged outcome.** Each request carries a
   closed `request_kind` (`CONTRACT_CANCELLATION`, `RETIREMENT`, `DELETION`)
   and a non-empty reason. The outcome is `AUTHORISED` (nothing binds) or
   `RETAINED` (blockers listed), and both are written to the disposition log
   plus the audit journal. A cancellation is a *retention event*, not a
   deletion event.
5. **Retrieval is an endpoint, not an assertion.** `retrieve_records` reports
   what is still retrievable per class (batches, revisions, originals with
   bytes, audit events), so "the records remain retrievable" is checkable
   after a cancellation instead of being a promise.

## Consequences

- Cancelling a contract cannot quietly dispose of the evidence needed to
  defend or contest it: the required classes stay `HELD`/`ACTIVE` and the
  retrieval endpoint proves the bytes are there.
- Cross-tenant pressure is impossible by construction: the only actor who can
  lift a hold is its owner, and every attempt is journalled.
- Retention becomes arguable rather than binary — schedules carry a
  `basis_ref` and a disclosure status, so the pilot can show *why* a class is
  retained for a period.
- Overdue obligations still surface (they are reported, not blocking), which
  keeps a missed retirement visible without freezing the archive.
