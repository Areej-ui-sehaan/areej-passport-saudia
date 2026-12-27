# ADR 36 — Unresolved obligations, owner approval, disposal evidence and the
conflict referral

Status: accepted (2026-12-27). Applies to PRD §23 (Retention, rights and
deletion) and the PR-26 row of PRD §10.

## Context

The first PR-26 slice answered the acceptance test — cancel a contract during
an unresolved hold, the records stay retrievable, one owner cannot lift
another's hold — and stopped there. PRD §23 says more, and three of its
sentences describe the moments where a retention system usually fails:

- *"If a retention obligation is unresolved, hold the record for review and
  escalate the decision."* The pilot had no notion of an unresolved
  obligation. A record class with no schedule simply did not appear, and a
  disposition of it was authorised.
- *"After all obligations expire and owners approve, retire copies according
  to policy, preserve permitted disposal evidence and account for backup
  expiry."* The pilot authorised and decided in one call by one actor, and
  wrote no disposal evidence. "Authorised" meant "done", which is exactly the
  conflation the PRD separates.
- *"If a contractor seeks deletion while a utility hold is active, log the
  request, preserve covered records, segregate access and refer the conflict
  to the responsible officers."* The pilot logged and preserved, then let the
  requesting organisation keep reading.

Two further sentences shape the schedule itself: a rule is defined *by
instrument* with a *trigger date*, and ICT logs carry a rolling 180-day
minimum that is explicitly not a blanket rule for the passport.

## Decision

1. **Presence is derived, classification is explicit.** The set of record
   classes a batch holds comes from the durable rows (revisions, evidence
   originals, signatures, receipts and disputes), not from the schedules that
   exist. A class without an active schedule is an `UNCLASSIFIED` exception
   in the queue and an `UNRESOLVED` blocker in obligations. Absence of a
   schedule therefore grants nothing and disposes of nothing.
2. **Unresolved obligations are reviewed, not guessed.** A disposition with
   an unresolved class answers `RETAINED` / `state: under_review`, opens one
   review per class with an accountable officer and a review date, and the
   review can only be closed by pointing at the schedule that resolved it
   (`REVIEW_NEEDS_SCHEDULE`). A review is a decision record, not a comment
   box.
3. **Approval is a separate act from authorisation, and execution rechecks.**
   `AUTHORISED` means "the obligations allow retirement, pending an owner".
   Approval requires a party organisation and a different person, and is
   refused if obligations bind again. Execution rechecks holds immediately
   before disposition, which is the only place the race between "deletion in
   flight" and "hold placed" can be settled: the check happens at the last
   possible moment and its result (`checked_at: execution`) is recorded.
   A blocked execution does not silently revive; a fresh request is required,
   so a hold that arrived between approval and execution cannot be lost.
4. **Disposal evidence is a certificate, not a status.** Execution writes a
   `disposal_certificates` row with per-class record counts, a
   `ledger_digest` over the canonical ledger, and a `backup_expires_at` —
   the pilot keeps one durable copy, so the certificate states when the last
   backup of the disposed content expires and that a restore applies the
   ledger.
5. **Segregation excludes the party seeking deletion.** During a referral the
   hold owners and the responsible officers may read; the requesting
   organisation may not (`ACCESS_SEGREGATED`). The conflict is a row with a
   referred-to organisation and a resolution that is bound to it, so a
   contractor cannot close a conflict about a utility hold.
6. **The schedule names its instrument.** `instrument` is required, and
   `trigger_date` is accepted only where a trigger is explicit
   (`RECORDED`), because "case closed" and "1 December 2026" are alternatives,
   not multipliers. The CERT-In 180-day floor is applied to `ACCESS_LOGS`
   only, and research use can only be granted by a restricted schedule.

## Consequences

- A disposition can no longer retire a class whose retention basis was never
  decided. The pre-amendment behaviour (authorise what has no schedule) was
  the defect this ADR records.
- Four-eyes approval and the execution recheck make the cancellation-during-
  hold scenario safe in both orderings: a hold that exists at request time
  blocks with a referral, a hold that arrives later blocks at execution with
  `RETENTION_HELD_IN_FLIGHT`.
- The disposition log now reads as a lifecycle —
  `DISPOSITION_AUTHORISED` → `DISPOSITION_APPROVED` → `RECORDS_DISPOSED`
  (or `RETENTION_HELD` / `RETENTION_HELD_IN_FLIGHT`) — and every state is
  visible through `GET /v1/batches/{id}/disposition-requests`.
- Retrieval, restore and the certificates share one ledger: a restored copy
  comes back with the disposed classes withheld and named, so "the records
  are back" never reads as "the records are searchable again".
- Open items stay open on purpose: the pilot still keeps bytes after a
  disposition (the certificate delegates physical erasure to the storage
  operator) and backup expiry is a configured window rather than a measured
  backup inventory.
