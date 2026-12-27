# ADR 22 — Status computation integrity (PR-17)

**Status:** accepted · implemented (335 tests) · **PR:** PR-17 (audit of
the iteration-6 status slice, `app/status.py`) · **Amends:** ADR 08, ADR 21

## Context and problem

PRD §08 PR-17: *"Compute status from all applicable verified
instruments and decisions, exact revision, any time window, scope,
policy, conditions, conflicts, allocation and freshness. Show last
confirmation time and source."* Acceptance: *"At the exclusive end of
the window the detail view and refreshed list show expired. A saved
PDF only describes its creation-time snapshot."*

The iteration-6 implementation (`compute_status`) is a faithful
top-down §08 precedence evaluation, and the boundary semantics for
instant bounds are correct (probe: end−1s authorised, at-end expired
in both detail and list). A probe found three integrity defects
around it:

- **Date-only decision windows crash status computation.** PR-16
  stores effective bounds as `YYYY-MM-DD` when recorded that way;
  `status._bound` feeds them to `parse_instant`, which refuses naive
  dates — so any such decision makes detail, list and snapshot all
  fail with 422 instead of computing a status.
- **Policy resolution bypasses effective bounds.** When the
  bound-respecting `active_policy` finds nothing for the evaluation
  time, a fallback scan picks any `status='active'` row matching the
  event class — including future-effective versions — so
  `NO_ACTIVE_POLICY` is suppressed and a not-yet-effective policy is
  reported as current.
- **Same-second ordering is random** in the refreshed list, decision
  iteration, latest-check-run selection and snapshot list
  (`ORDER BY created_at, id` over random ids; probe: list order ≠
  insertion order). "Latest" check run within a second can be an
  older run.

## Decision

1. **Date-aware window bounds in status** (mirroring ADR 21
   semantics): instants parse as instants; date bounds are whole
   days — `from` at 00:00 UTC, `to` exclusive at next midnight. The
   exclusive-end acceptance therefore holds identically for
   date-recorded windows: at 00:00 on the day after `effective_to`
   the detail view and refreshed list show expired.
2. **Bound-respecting policy resolution only.** Remove the fallback
   scan; the single `active_policy(event_class, as_of)` call is the
   resolution. No bound-active policy ⇒ `NO_ACTIVE_POLICY` review
   reason (fail-visible, never silently future).
3. **Insertion ordering everywhere it matters:** refreshed list
   (batches), decision iteration, latest check run
   (`created_at DESC, rowid DESC`), snapshot list — all
   `rowid`-tiebroken, the ADR 19–21 pattern.
4. **`as_of` semantics pinned as window/freshness evaluation time**
   (not knowledge time), as implemented and legacy-pinned: decisions
   verified *now* are evaluated against windows *at* `as_of`
   (hence FUTURE before the window even for a just-verified
   decision). Point-in-time evidence is the snapshot mechanism —
   a snapshot freezes its creation-time answer, is marked
   superseded once the audit head moves, and never updates.

## Alternatives considered

- **Knowledge-time filtering** (exclude decisions/assessments/runs
  created after `as_of`). Rejected: it contradicts the pinned
  semantics the §08 acceptance itself relies on (evaluate the
  verified decision's window at arbitrary `as_of`, including before
  its verification instant in historical what-if queries), and
  snapshots are the designed point-in-time record. Changing it would
  silently rewrite legacy-tested behaviour for no acceptance gain.
- **Reject date-only bounds at decision record time instead.**
  Rejected: ADR 21 deliberately accepts whole-day bounds with
  defined semantics; the consumer must honour them. (PR-16's
  `_bound_instant` is the reference semantics.)
- **Keep the policy fallback scan for robustness.** Rejected: it
  defeats PR-11's bound-respecting activation model — a
  future-effective version must not become current early through a
  side door.

## Consequences and failure modes

- Status computation no longer crashes on date-recorded decisions;
  the PR-16 → PR-17 seam is consistent (same bound semantics on
  both sides).
- With only future-effective policies, status degrades visibly to
  the `NO_ACTIVE_POLICY` review reason instead of borrowing a
  future policy — fail-visible, per house direction.
- No schema or route changes; `http_api.py` untouched except the
  health marker. Holds recording (PR-18) and escalation (PR-19)
  remain out of scope; their existing iteration-6 behaviour is
  unchanged and serves as the inputs this computation consumes.
