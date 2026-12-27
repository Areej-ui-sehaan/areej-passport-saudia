# ADR 23 — Protective hold integrity (PR-18)

**Status:** accepted · implemented (352 tests) · **PR:** PR-18 (audit of
the iteration-6 holds slice,
`app/holds.py`) · **Amends:** ADR 08, ADR 21 · **Scope note:** escalation
(PR-19) semantics unchanged; only shared ordering tiebreaks move.

## Context and problem

PRD §08 PR-18: *"Let scoped users record a verbal or written concern quickly.
Impose a protective hold immediately in the application. Separately record
confirmation, issuer, scope, effective time, contact route and
acknowledgement."* Acceptance: a verbal direction arriving during
countersignature wins for current reliance; the attempted action and the
original decision history remain auditable (§18).

The iteration-6 implementation gets the race right (probe-verified legacy
tests: hold-during-countersignature blocks with an audited
`SIGNING_BLOCKED_BY_HOLD`; signature-first persists and status turns HELD).
A PR-18 probe (`tmp_probe_pr18.py`, 12 scenarios) found lifecycle and
reference-integrity defects around that sound core:

1. **Released holds resurrect.** `confirm_hold` unconditionally sets
   `status='confirmed'` — confirming a released/cleared hold flips it back
   to covering and the batch returns to HELD. `acknowledge_hold` and
   `correct_hold_scope` likewise mutate terminal holds.
2. **Release linkage unscoped.** `release_hold(revocation)` accepts any
   verified decision, including one recorded against a *different batch* —
   a confirmed revocation must be discharged by a decision for the scope
   actually held (§08 Scope and recovery).
3. **Named parties never resolve.** Ghost `issuer_person_id` /
   `issuer_org_id` / `acknowledged_by_*` values are stored verbatim
   (ADR 21 established resolve-or-refuse for decisions). Worse, any
   `hold_report` actor can assert acknowledgement *for another person* —
   the PRD persona table forbids exactly that for field reporters (§03:
   may not "assert receipt for a different person").
4. **Scope defaults guess.** Omitting `scope_id` for POINT / EVENT_CLASS /
   AUTHORITY silently picks a sorted-first candidate; for AUTHORITY that
   picked `ORG-EPC-DEMO` out of three candidates. A protective order must
   never land on an arbitrary scope by default.
5. **Uncertainty is one-way.** Once `scope_uncertain` is set, no
   correction can clear it (`False` means "keep" in the current code), so
   the parent programme is flagged and sibling batches blocked forever —
   §08 requires the duty owner to be able to *resolve* the ambiguity.
6. **Date-only bounds refused.** `occurred_at` / `effective_from` /
   `effective_to` demand instants; ADR 21's whole-day producer semantics
   should be honoured by this consumer too (date `to` exclusive at next
   midnight), as PR-17 fixed for status.
7. **Same-second ordering random** in hold/notice lists (the ADR 22
   pattern): `ORDER BY created_at, id` shuffles string IDs.

Confirmed-correct pins: default imposition is immediate (occurred/now);
an explicitly future `effective_from` schedules rather than imposes;
duplicate `source_event_ref` returns the existing hold with exactly one
escalation notice; field confirmations never lift a hold.

## Alternatives considered

1. *Reject date-only bounds at the HTTP layer only.* Rejected: ADR 21
   whole-day semantics are the system-wide producer contract; every
   consumer resolves them the same way (PR-17 precedent).
2. *Forbid scope defaults entirely.* Rejected: BATCH/PROJECT defaults are
   the case itself, and a single-candidate POINT/EVENT_CLASS default is
   unambiguous; forcing clients to echo back the only candidate adds
   friction to the "record quickly" path for zero safety.
3. *Allow acknowledgement-for-other with an audit note.* Rejected: §03
   persona table is explicit; recording someone else's receipt is a
   `hold_confirm`-grade act (duty officer), not a reporter act.
4. *Guard only `confirm_hold`.* Rejected: scope correction of a terminal
   hold followed by any future transition is the same resurrection class;
   all three lifecycle transitions refuse on terminal holds. Field
   confirmations stay allowed: they are additive factual reports (§08
   "preserve factual reports"), never lifecycle changes.

## Decision

In `app/holds.py`:

- **Terminal guard.** `released` / `cleared_mistaken` holds refuse
  `confirm_hold`, `correct_hold_scope` and `acknowledge_hold` with
  `HOLD_ALREADY_RELEASED` (422, the code `release_hold` already uses).
  History remains readable; field confirmations remain recordable.
- **Scoped release linkage.** A linked decision's revision must belong to
  the held batch (or, for project-scoped holds, to a batch in the held
  project), else `LINKED_DECISION_SCOPE_MISMATCH`. Verified-status
  requirement unchanged.
- **Resolve named parties.** Supplied person/org references must resolve
  (active person; existing org; active membership when both are given),
  mirroring ADR 21's decision rules, in `record_hold`, `confirm_hold`
  and `acknowledge_hold`. Acknowledgement asserted for a *different*
  person than the actor additionally requires `hold_confirm`.
- **Unambiguous scope defaults.** `scope_id` may be omitted only when the
  candidate set has exactly one member (BATCH/PROJECT/PROGRAMME are
  singletons by construction; POINT/EVENT_CLASS/AUTHORITY must be unique
  in context), else `MISSING_BASIS scope_id`.
- **Resolvable uncertainty.** `correct_hold_scope(scope_uncertain=...)`
  becomes tri-state: `None` keeps, `True` sets (flagging the parent
  programme), `False` clears the column and the `SCOPE_UNCERTAIN` /
  `PARENT_PROGRAMME_FLAGGED` flags; `programme_flagged` is recomputed
  from remaining flags. Epochs bump for the programme scope whenever
  uncertainty changes, so sibling views refresh. The HTTP handler passes
  `None` when the field is absent.
- **Whole-day bounds.** `occurred_at` / `effective_from` dates resolve to
  00:00 UTC; `effective_to` dates to exclusive next-midnight — one local
  `_bound_instant` helper (holds cannot import `signing`, which imports
  holds).
- **Insertion ordering.** `rowid` tiebreaks in `list_holds`,
  `_public_hold` subqueries, `covering_holds` and
  `list_escalation_notices`.

## Consequences and failure modes

- A mistaken release can no longer be silently undone by re-confirming;
  lifting reliance again requires recording a *new* hold — which is the
  auditable act §08 wants.
- Clients that relied on guessed AUTHORITY/POINT defaults now get a
  precise `MISSING_BASIS`; the single-candidate paths are unchanged.
- Clearing uncertainty is a `hold_confirm`-grade correction (any scope
  correction already requires `hold_confirm`/`hold_broaden`), so a
  reporter cannot unilaterally unblock a programme.
- Escalation (PR-19) untouched except deterministic listing order.
