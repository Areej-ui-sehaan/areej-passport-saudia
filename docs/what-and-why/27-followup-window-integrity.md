# ADR 27 — Follow-up window integrity (PR-22)

**Status:** accepted · implemented (414 tests) · **PR:** PR-22 (audit of
the iteration-6 follow-up slice, `app/followups.py`) · **Amends:** ADR 09

## Context and problem

PRD §09 PR-22: *"Assign observation windows using utility-approved
definitions. Record coverage, source, reported outcome, uncertainty,
competing events, reviewer and correction history."* Acceptance: a
declined case with no execution receives "No exposure under proposed
route."; a missing report becomes "Unknown", never "No impact".

The derivation core is right (legacy-pinned both acceptance cases). A
13-scenario probe found the surrounding integrity missing:

1. **Assignments escape their definitions.** An explicit `window_end`
   30 days out was accepted against a 7-day definition; fixed-window
   definitions were silently anchored at assignment time instead of
   their approved start (and then refused with a misleading message).
2. **Silent supersession.** A second outcome recorded without
   `correction_of_id` became current with no link to its predecessor —
   the correction history the PRD requires simply doesn't exist.
3. **Derived NO_EXPOSURE overrides reports.** With a verified refusal
   and zero executions, a recorded IMPACT_OBSERVED outcome was ignored:
   derivation trumped testimony.
4. **Bare positive claims.** `NO_IMPACT` with no coverage text and no
   source was accepted — the exact "No impact" §09 says absence must
   never manufacture, here manufactured by omission of basis fields.
5. **Ghost parties** for approver, assignee and reviewer (ADR 21/23/24
   pattern), and a **ghost `revision_id`** stored on assignments.
6. **Sloppy window_days:** `True` became 1, `2.5` truncated to 2.
7. **Conflicting definition replay:** re-creating a code with a
   different window silently returned the first definition.
8. **Future-dated reports** accepted; **date-only bounds refused**
   (ADR 21 whole-day semantics missing).

Confirmed-correct pins: missing report → `UNKNOWN` (never `NO_IMPACT`
by derivation); declined + zero executions → `NO_EXPOSURE`; correction
chains preserve history with `is_current` on the latest.

## Alternatives considered

1. *Clamp assignment windows to definition bounds.* Rejected: an
   explicit out-of-bound request is a client error to surface, not
   silently rewrite (the same reasoning as PR-18's scoped-down flags,
   but here the caller is authorised and can be told precisely).
2. *Allow unlinked interim outcomes.* Rejected: the window's outcome is
   one observation record with a correction history (§09); interim
   updates are corrections. Multiple windows are expressed by multiple
   assignments under a definition.
3. *Require coverage/source for every outcome code.* Rejected: `UNKNOWN`
   is precisely the honest absence-of-report outcome; demanding a
   source for it forces fabrication. Positive claims (`NO_IMPACT`,
   `IMPACT_OBSERVED`) carry the basis requirement.
4. *Keep NO_EXPOSURE derivation above reported outcomes.* Rejected:
   derivation fills absence; a recorded outcome is testimony that must
   win, with the declined-no-execution derivation applying only when
   nothing was reported.

## Decision (in `app/followups.py`)

- **Definitions bind assignments.** `window_days` definitions cap the
  assignment span (`WINDOW_EXCEEDS_DEFINITION`); fixed `window_start`/
  `window_end` definitions bound the assignment inside them
  (`WINDOW_OUTSIDE_DEFINITION`) and supply the default start.
- **Corrections are explicit.** Recording an outcome when one already
  exists requires `correction_of_id` pointing at an outcome of the same
  assignment (`CORRECTION_REQUIRED`); the chain is the history.
- **Derivation order:** latest reported outcome → declined +
  zero-executions `NO_EXPOSURE` → `UNKNOWN`. Derivation never overrides
  a report and never manufactures `NO_IMPACT`.
- **Positive claims need basis:** `NO_IMPACT` / `IMPACT_OBSERVED`
  require `coverage_text` and `source_ref` (`MISSING_BASIS`).
- **Parties and revisions resolve:** approver, assignee, reviewer via
  `auth.resolve_party_refs`; assignment `revision_id` must belong to
  the batch (concealed 404), as in PR-20/21.
- **`window_days` strict:** booleans and fractional values refuse;
  integer strings accepted.
- **Definition replay is honest:** same code + same window returns the
  existing definition; same code + different window refuses
  `DEFINITION_CODE_CONFLICT`.
- **Whole-day bounds + no future reports:** `reported_at` and window
  bounds resolve date-only values via the ADR 21 helper; `reported_at`
  more than 60s ahead refuses `OUTCOME_IN_FUTURE`.
- Declined-decision selection gains a `rowid` tiebreak.

## Consequences and failure modes

- A follow-up window on screen is always one the approved definition
  actually sanctions; overdue-missing still surfaces as `UNKNOWN`.
- Correction history is complete by construction — every supersession
  is linked, so "what was believed when" is reconstructible.
- Reporters must attach coverage/source to positive claims; bare
  assertions can no longer state "No impact".
