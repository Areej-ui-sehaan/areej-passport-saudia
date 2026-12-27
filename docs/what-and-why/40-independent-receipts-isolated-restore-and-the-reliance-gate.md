# ADR 40 — Independent receipts, an isolated restore, and a reliance gate that
opens only on evidence

Status: accepted (2026-12-27). Applies to PRD §11 (the PR-30 recovery row and
its acceptance test) and to PRD §07 (acknowledgement) and §08 (protective
stops) as they are relied on after a loss.

## Context

PRD §11 asks for two numbers and two promises:

> Target recovery within four hours and at most five minutes of primary
> database loss after regional failure. Preserve independent receipts for
> acknowledged evidence. Block current reliance until reconciled.
>
> **Acceptance:** restore an isolated copy. Compare sequence heads and object
> inventory with independent receipts. A missing committed stop must prevent
> reopening.

Each clause fails in a characteristic way. A recovery target is claimed from a
stopwatch on a laptop, not from a measured restore. "Independent" receipts are
kept in the same database they are meant to outlive. "Blocked until
reconciled" becomes a banner nobody enforces, and the copy goes back into
service with a missing stop and a head that is quietly behind.

## Decision

1. **The receipt lives outside the database, and the chain proves it.** A
   receipt is appended to a hash-chained journal file before it is mirrored
   into the store. Every line carries `previous_receipt_digest` and
   `receipt_digest`, so a deletion, a reordering or an edit is detectable and
   the first broken receipt is named. Reconciliation reads the journal only.
   The in-database copy is deliberately named `recovery_receipt_mirror`.
2. **Receipts cover the three things a restore can lose that matter.**
   Acknowledged evidence objects (key, digest, byte length — the object
   inventory), committed stops (protective and confirmed holds, with a digest
   of the canonical scope) and commit boundaries (the audit head at a
   checkpoint). A released hold is not a committed stop
   (`STOP_NOT_COMMITTED`).
3. **The head comparison is explicit and the loss window is measured from
   missing commits.** `restored_head_seq`, `receipted_head_seq`, `head_gap`,
   `lost_commits` and a loss window spanning the copy's head commit to the
   newest receipted commit it lacks. A quiet period with no lost commits is not
   loss; receipted commits the copy is missing are. Five minutes is the target
   and going over it blocks (`LOSS_WINDOW_EXCEEDED`).
4. **The inventory is compared both ways.** Missing receipted objects block
   (`ACKNOWLEDGED_EVIDENCE_MISSING`), a changed digest blocks
   (`EVIDENCE_DIGEST_MISMATCH`), and objects without receipts are listed as
   `unreceipted` rather than pretended away.
5. **A missing committed stop prevents reopening.** `COMMITTED_STOP_MISSING` is
   its own reason and blocker, independent of the percentages, the head gap and
   everything else that reconciles: a copy that lost a stop is not a copy you
   may reopen.
6. **Both targets carry their measurement.** `recovery_seconds` is computed
   against the declared `incident_at` (four hours), and the loss window against
   receipts (five minutes). An incident time is part of the record, not a
   footnote.
7. **Reliance is gated in the authorisation path, not in a banner.** While the
   latest run on a copy is unreconciled or unreopened, `auth.check_action`
   refuses every action that would create, decide, transfer, disclose or
   dispose with `423 RELIANCE_BLOCKED` and the reasons. Reads, verification
   exports and the recovery actions themselves stay reachable — a copy you
   cannot inspect or reconcile is a copy you cannot recover.
8. **Reopening is a separate, recorded act.** A reconciled copy reports
   `RECOVERY_NOT_REOPENED` and stays blocked until `POST …/reopen` records who
   reopened it and why. Reopening twice is refused (`ALREADY_REOPENED`).

## Consequences

- The recovery claim is reproducible: run the drill, read the comparison, and
  either the reasons list is empty or it says exactly what is missing.
- The gate changes the behaviour of existing sensitive endpoints on a restored
  copy — deliberately. In normal operation (no recovery run) nothing changes.
- The journal is a dependency: losing *it* is losing the independent evidence,
  which is why it belongs in a separate region/bucket and why an unreadable
  journal blocks reconciliation rather than being ignored
  (`RECEIPT_JOURNAL_UNREADABLE`).
- A verification export and ordinary reads remain available while blocked, so
  an operator can establish what happened before deciding to reopen.

## Demonstration (seeded pilot data, development sandbox)

```
clean  : RECONCILED []
        heads {head_gap: 0, lost_commits: 0, receipted_head_seq: 30, restored_head_seq: 31}
        stops {receipted: 1, restored: 1, missing: []}, receipts 2, chain_ok True
        reopen_allowed True, reliance_blocked True (until reopened)
no stop: BLOCKED ['COMMITTED_STOP_MISSING']
        missing ['HLD-8E0638FC43CA'], reopen_allowed False
```

The first run is the acceptance test passing end to end against a real SQLite
copy. The second is the same drill with the stop dropped from the copy: the
object inventory reconciles, the head gap is zero, and reopening is still
refused.

## Open items

- One journal file, one writer. Multi-writer deployment needs a broker or a
  sequenced object store; the chain shape is the same.
- The loss window measures missing receipted commits. Unreceipted commits
  cannot be measured from receipts, which is exactly why the acknowledgment
  path receipts what it acknowledges.
- This ADR does not implement automated backup scheduling, cross-region
  replication or the identity provider's recovery; those are hosting
  commitments, and the report says so.
