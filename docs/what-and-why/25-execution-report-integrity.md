# ADR 25 — Execution report integrity (PR-20)

**Status:** accepted · implemented (385 tests) · **PR:** PR-20 (audit of
the iteration-6 execution slice, execution half of `app/actuals.py`) ·
**Amends:** ADR 09, ADR 21 ·
**Scope note:** closeout (PR-21) behaviour unchanged except deterministic
list ordering in the shared file; extraction of closeout is deferred to
PR-21, where its semantics are rebuilt.

## Context and problem

PRD §09 PR-20: *"Record reported start, end, actual quantity, unit, basis,
operator, receiving point, source record and deviations. Accept factual
reports even where no matching authorisation exists."* Acceptance:
activity after an expired window is preserved, flagged as an exception,
triggers incident review — never manufactured approval.

The iteration-6 core (legacy-pinned) accepts unauthorised/expired activity
and flags `WITHOUT_AUTHORISATION` / `OUTSIDE_AUTHORISED_WINDOW` /
`AFTER_EXPIRY` / `EXCEEDS_AUTHORISED_QUANTITY` / `DURING_HOLD`, with
idempotent duplicate source refs. A 12-scenario probe found ways reports
could acquire *clean* flags they had not earned, or lose facts:

1. **Unverified relied decision manufactures cover.** Citing a
   still-`pending` decision via `relied_decision_id` produced zero flags:
   the flag engine treated any cited decision as authorisation, verified
   or not, authorising or not. This is the exact "manufactured approval"
   §09 forbids.
2. **Cross-revision auto-pick.** With no citation, the latest verified
   authorisation *on any revision* covered the report — an execution
   bound to rev2 was silently covered by a rev1 decision. Status is
   exact-revision (§08); execution cover must be too.
3. **Duplicate replay drops differing facts.** Sameness compared only
   quantity/bucket/started_at: a replay with a different `ended_at` or
   new `deviations_text` returned the original as a duplicate and the new
   facts vanished.
4. **Ghost operators** (`operator_person_id`/`operator_org_id`) stored
   unresolved (ADR 21/23/24 pattern).
5. **Self-review of incidents.** The reporter could record the incident
   review of their own flagged report; unflagged reports could be
   "reviewed" too, muddying the required→reviewed transition.
6. **Amendment fidelity losses.** Amending overwrote
   `operator_person_id` with the *amender*, and an explicit new
   `source_ref` on an originally source-less report was silently dropped
   (conditional-expression precedence).
7. **Future-dated activity** (`started_at` days ahead) accepted as an
   actual; **date-only bounds refused** (ADR 21 whole-day semantics not
   honoured); **same-second ordering random** in execution lists and
   decision auto-pick.

Confirmed-correct pins: exclusive-end flagging (`ended_at == effective_to`
→ `OUTSIDE_AUTHORISED_WINDOW`, matching PR-17), before-window flagging,
cap fallback to the revision's requested litres when the decision basis
is absent/unparseable, `DURING_HOLD` evaluated at activity start.

## Alternatives considered

1. *Refuse reports citing unverified decisions.* Rejected: §09 — factual
   reports are always admissible. The citation is a fact to store; it
   simply earns no cover. Flags carry the truth (`WITHOUT_AUTHORISATION`
   + incident review).
2. *Keep cross-revision auto-pick as "batch-level cover".* Rejected:
   revisions supersede scope; a rev1 decision covering rev2 activity is
   precisely the stale-basis reliance §08's exact-revision rule exists to
   prevent. Explicit citation across revisions remains possible (the
   reporter's stated reliance, batch-checked) — inference is what ends.
3. *Require a utility role for incident review.* Rejected as overreach:
   no PRD text names the reviewer role; independence (reviewer ≠
   reporter, the ADR 21 verifier pattern) is the enforceable invariant
   the text does support, and seeded roles already gate the action.
4. *Extract closeout now.* Deferred: PR-21 rebuilds closeout semantics
   next; splitting then keeps this PR's diff about execution truth.

## Decision (in `app/actuals.py`, execution half)

- **Cover requires verified authorisation.** `_selected_decision` returns
  the *cover* decision separately from the *cited* one: an explicitly
  cited decision stores `relied_decision_id` as cited, but only a
  verified authorisation (`verification_status='verified'` and
  `is_authorisation`) covers — anything else flags
  `WITHOUT_AUTHORISATION`.
- **Auto-pick is same-revision.** Uncited reports cover only from a
  verified authorisation on the report's own revision; ordering gains a
  `rowid` tiebreak after `verified_at DESC`.
- **Whole-day bounds.** `started_at`/`ended_at` date-only values resolve
  via the ADR 21 helper (`holdsvc._bound_instant`): start at 00:00 UTC,
  end exclusive at next midnight.
- **No future actuals.** `started_at`/`ended_at` more than 60s ahead of
  server time refuse `EXECUTION_IN_FUTURE` (record and amend).
- **Duplicate sameness is factual.** Quantity, bucket, started, ended,
  direction, receiving point and deviations must all match, else
  `EXECUTION_SOURCE_CONFLICT`.
- **Operators resolve** via `auth.resolve_party_refs` when supplied.
- **Incident review is independent and only for flagged reports:**
  reviewer ≠ reporter (`REVIEWER_IS_REPORTER`, 403); reports without
  flags refuse `INCIDENT_REVIEW_NOT_REQUIRED`.
- **Amendments preserve facts:** operator person/org carry from the
  prior report (amendment attribution stays in `reported_by_*` + audit);
  an explicit `source_ref` always wins, else the generated
  `#amendment-<id>` suffix, else empty.
- **Insertion ordering:** `rowid` tiebreaks in execution lists,
  effective-execution selection, duplicate lookup, and the closeout list.

## Consequences and failure modes

- A report can no longer appear clean on the strength of an unverified
  or superseded-revision citation; such reports surface as exceptions
  with incident review — the §09 acceptance path.
- Reporters citing decisions across revisions keep that ability
  explicitly; silent inference is gone, so rev2 activity without a rev2
  decision flags `WITHOUT_AUTHORISATION` even when rev1 was authorised.
- Self-reviewed incidents can no longer clear the exception queue;
  a second authorised person must record the review.
