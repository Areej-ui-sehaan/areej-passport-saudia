# ADR 24 — Escalation integrity and module extraction (PR-19)

**Status:** accepted · implemented (369 tests) · **PR:** PR-19 (audit of
the iteration-6 escalation slice, extracted from `app/holds.py` to
`app/escalation.py`) ·
**Amends:** ADR 08, ADR 23

## Context and problem

PRD §08 PR-19: *"Show the site-approved direct contact action immediately.
Track dispatch, failure, acknowledgement, backup assignment, escalation and
reconciliation with formal notices."* Acceptance: primary delivery fails →
alert the staffed backup, log the failure, keep the case blocked; e-mail
delivery alone never counts as acknowledgement.

The iteration-6 core is sound (legacy-pinned: e-mail delivered ≠
acknowledged; support ticket refused `SUPPORT_TICKET_NOT_ACK`; failed
primary assigns the named backup and the batch stays HELD; direct contact
surfaced in every status response). A 13-scenario probe found lifecycle
defects in the notice state machine:

1. **Acknowledged notices regress.** A `failed` attempt recorded after
   acknowledgement flips status/dispatch/delivery to `failed` while
   `acknowledgement_status` stays `acknowledged` — an incoherent row.
2. **Acknowledgement is overwritable.** A second `acknowledge` silently
   replaces the first acknowledger/ref; the row loses the original
   attribution (audit keeps it, the record does not).
3. **Backup assignment mutates acknowledged notices** the same way.
4. **Phantom backup.** A failure with no backup named anywhere assigns
   the literal placeholder `"Staffed duty backup (assign via
   assign-backup)"` and audits `backup_assigned: true`. A placeholder is
   not a staffed backup; acceptance requires alerting one.
5. **Ghost parties.** Recipient/backup/acknowledger person and org IDs
   are stored unresolved (ADR 21/23 pattern).
6. **Future-dated attempts** (`attempted_at` a week ahead) are accepted.
7. **Garbage channels** (`carrier_pigeon`, `smoke_signal`) are stored on
   notices and attempts; only the acknowledgement path validates channel.
8. **No follow-up queued for project-scoped holds** — `record_hold`
   queues the direct-channel notice only when `batch_id` is set, so a
   project-wide stop gets no escalation trail (§08 command table:
   record concern → queue direct-channel follow-up, unconditionally).
9. **Notices can be created for released holds** — minting an urgent
   notice about a lifted stop (ADR 23 terminal-hold rule).

Confirmed-correct pins: fail → later delivered retry is legitimate
(attempts preserve the failure; backup fields survive); reconcile and
acknowledge are independent axes (either order converges, fields carry
the truth); e-mail/socket acknowledgement refusals; empty recipient
falls back to the hold's contact route.

## Alternatives considered

1. *Leave escalation inside `holds.py`.* Rejected: at 897 lines the file
   breaches the 500-line aim and PR-19 fixes would push it toward the
   1,000 ceiling; the escalation half is a clean SRP seam (its own rows,
   transitions and access checks) already delimited in the file.
2. *Refuse to record a failure attempt when no backup is named.*
   Rejected: the failure is a fact that must be loggable immediately
   (§08 urgent notices); blocking its recording to force a backup field
   loses the very signal escalation exists to capture. Record the
   failure, assign only real backups, audit honestly.
3. *Allow post-acknowledgement attempts as pure history.* Rejected: the
   notice row is the current-state projection screens read (A06); a
   regressed row misstates reality. Attempts before acknowledgement
   remain the history. Reconciliation stays allowed after acknowledgement
   — it is the designed final step (legacy flow).
4. *Require a recipient on the auto-queued notice too.* Rejected: §08 —
   a stop report must remain recordable even during setup failure; the
   record-hold path stays permissive, the explicit create path requires
   a recipient (or the hold's contact fallback).

## Decision

**Extraction (behaviour-preserving).** Escalation moves to
`app/escalation.py`: notice creation/listing, attempts, acknowledgement,
backup assignment, reconciliation, plus `insert_notice` (used by
`holds.record_hold`) and `notices_for_hold` (used by
`holds._public_hold`). `_resolve_party_refs` moves to `app/auth.py` as
`auth.resolve_party_refs` (both modules need it; `signing` keeps its own
ADR 21 variant). `app/http_iter6.py`, the `http_api.py` notice lambda and
the legacy test file now call `escalation.*`.

**Integrity fixes in `app/escalation.py`:**

- **Acknowledged is terminal for attempts/ack/backup.**
  `record_escalation_attempt`, `acknowledge_escalation` and
  `assign_backup` refuse `NOTICE_ALREADY_ACKNOWLEDGED` (422) once
  acknowledged. `reconcile_escalation` remains available (final step,
  either order vs acknowledgement).
- **No phantom backups.** A failed attempt assigns backup fields only
  from real refs (attempt params, else the notice's named backup); the
  audit payload's `backup_assigned` reflects reality. Failure with no
  named backup: status `failed`, backup fields empty, until
  `assign_backup` names one (then status `backup_assigned`).
- **Parties resolve.** Recipient, backup and acknowledger person/org refs
  resolve via `auth.resolve_party_refs` on create/attempt/ack/assign.
- **Channels allowlisted.** `ATTEMPT_CHANNELS = DIRECT_CHANNELS ∪
  {"email"}` validated on notice creation and on attempts
  (`CHANNEL_UNKNOWN`); acknowledgement keeps its direct-only rule.
- **No future attempts.** `attempted_at` more than 60s ahead of server
  time is refused (`ATTEMPT_IN_FUTURE`).
- **Terminal holds spawn no notices.** `create_escalation_notice` on a
  released/cleared hold refuses `HOLD_ALREADY_RELEASED`; attempts against
  *existing* notices of released holds remain recordable facts.
- **Explicit creates need a recipient** (`recipient_ref`,
  `recipient_person_id`, or the hold's contact route) else
  `MISSING_BASIS recipient`.
- **Project-scoped holds queue follow-up too**: `record_hold` inserts the
  notice whenever a project is known, batch-scoped or not.

## Consequences and failure modes

- Screens reading a notice row can trust the ack axis: once
  `acknowledged`, status never regresses to `failed`, and attribution is
  the first acknowledger's.
- A failure with no staffed backup now honestly shows `failed` with an
  empty backup (and the audit says so) instead of a comforting
  placeholder — the duty owner must call `assign-backup`, which is the
  alert §A06 expects to see recorded.
- `holds.py` drops to ~620 lines, `escalation.py` ~350; the PR-18
  terminal-hold rule now has one home per module.
