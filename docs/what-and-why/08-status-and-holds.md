# ADR 08 — Current status, protective holds, escalation (PR-17/18/19)

**Context.** PR-17: status is a time-dependent calculation over verified
instruments/decisions, exact revision, window, scope, policy, conditions,
conflicts, allocation and freshness — a historical decision stays retrievable
but stoppable. PR-18: scoped users record a verbal/written concern *fast*;
the app imposes a protective hold immediately, while confirmation, issuer,
scope, effective time and acknowledgement are separate later facts. PR-19:
the approved direct contact is always shown; dispatch, failure, acknowledgement,
backup and reconciliation with formal notices are distinct transitions, and
email alone is never acknowledgement.

**Alternatives considered.**
1. *A mutable `status` column on the batch.* Rejected: it would rewrite
   history and cannot express "authorised at 13:15, held at 16:40, expired at
   18:00" or answer "what was known at 11:00".
2. *Holds as a boolean flag.* Rejected: covering holds are additive (§12
   invariant 3) — releasing one must never release others, and original vs
   corrected scope must both survive.
3. *Status computed once at decision time.* Rejected: §18 requires expiry,
   exhaustion and holds evaluated at read time, with scope epochs + as-of +
   freshness window on every response.

**Decision.**
- `holds` rows (scope type/id covering BATCH/PROJECT/POINT/EVENT_CLASS/
  PROGRAMME/AUTHORITY, kind, source, occurred/effective times, contact ref,
  uncertainty flag) go protective-on-record inside the same `store.tx()` that
  advances the relevant **scope epochs**; audit seq is the ordering truth §18
  needs. Confirmation, scope correction (original preserved), field-cessation
  confirmations and releases (named target + authorising source) are separate
  transitions by authorised roles; release requires documented utility review.
  Programme-wide scope needs `hold_programme`; other reporters are scoped down
  to their case instead of silently issuing programme orders.
- Signing completion re-checks for covering holds recorded *after* the
  challenge (by audit seq): the race resolves to `409 HOLD_ACTIVE` if the hold
  commits first, or the signature persists and status turns HELD if it
  commits first — both orders auditable, exactly §18.
- `status.compute_status` is a pure read implementing the §08 precedence table
  top-down (HELD → UNVERIFIED → REFUSED_OR_DIVERTED → REVIEW_REQUIRED →
  CONDITIONS_OPEN → FUTURE → EXPIRED_OR_EXHAUSTED → positive), collecting
  *all* reasons, carrying case version, covering scope epochs, as-of and a
  30-second freshness expiry, last confirmation, the four §12 histories, the
  direct-contact path, and remaining allocation. Evaluation is read-only:
  it reuses immutable check runs/decisions/assessments instead of minting new
  ones, and [start, end) window semantics make the exclusive end expired.
- Escalation notices are their own rows: attempted ≠ delivered ≠ acknowledged
  ≠ reconciled-with-formal-notice; a failed primary delivery assigns the
  staffed backup and the case stays blocked while any hold is active.

**Consequences.** No client can resurrect a superseded positive status from a
cached response (epochs + freshness ride along), and Iteration 5's decisions
gain a reliance layer without being rewritten — reversing the stop needs a
new verified decision, not an edit.
