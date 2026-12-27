# ADR 38 — The exit plan, the verifier's support window and the custodian's
independence

Status: accepted (2026-12-27). Applies to PRD §23 (Retention, rights and
deletion — the exit and disclosure lifecycle) and to PRD §10's PR-28 row
(read with §16, verifier availability).

## Context

ADR 33 pinned the exit delivery itself: two approved destinations, a copy plus
a verifier reference, acceptance per destination, snapshotted residual
obligations, deactivation that keeps the record, and custodian verification
after the billed account closes. That answered acceptance test A09.

It left the *before* and the *after* of the exit unrecorded, and PRD §23 asks
for both:

> "Define transfer, cost and successor responsibility before accepting the
> first live case."

> "The pilot contract must fund verification and retrieval after project
> closure."

> "Keep the verifier available through the longest binding retention period."

> "Do not erase proof covered by a valid preservation obligation solely because
> a contact changes employer."

An exit delivery can satisfy A09 in the moment of departure and still fail
those clauses: the hand-over duties were never written down (so nobody is
responsible for the copy), the verifier is whatever the vendor shipped (so it
goes out of support while the records are still binding), the "successor" is
filled in on the day (so it may not be the party the plan names), and the
custodian's claim to independence rests on a role name. Each of those is a
record problem, and each is cheap to record at the moment the fact is true.

## Decision

1. **The plan is recorded before the first live case, not at departure.** A
   project carries an `exit_plans` row: successor organisation, who hands over
   what (`transfer_responsibility`), who bears the exit cost
   (`cost_responsibility`), the commitment that funds post-closure verification
   and retrieval (`funding_ref`), and an optional `retrieval_ref` (defaulting
   to the funding commitment). Spraying free text is refused: every field is
   required (`MISSING_BASIS`). The plan is the governing artefact, so a
   delivery cannot be created without one (`EXIT_PLAN_REQUIRED`, next action
   `DEFINE_EXIT_PLAN`).
2. **Changing the plan supersedes it; it never rewrites it.** A revised plan
   marks the previous row `superseded` and links it with `supersedes_id`.
   `GET /v1/projects/{id}/exit-plan` returns the active plan; the old one is
   still there to explain what was true at the time. A delivery records the
   `plan_id` it was made under, so the responsibilities in force at exit stay
   attached to the exit.
3. **The successor is a party, and the delivery cannot rename it.** A plan's
   successor must resolve to an organisation (`ORG_UNKNOWN`) and be an approved
   party of the project (`SUCCESSOR_NOT_APPROVED`) — the same test the
   destinations pass. A delivery naming a successor other than the plan's is
   refused (`SUCCESSOR_MISMATCH`, with `planned_successor_org_id`) rather than
   silently overriding the plan.
4. **The verifier's support window is a recorded date, not a promise.** Each
   delivery carries `verifier_support_until` (`MISSING_BASIS` without it). The
   longest dated binding obligation across the project's batches is computed
   from the retention schedules; a window that ends earlier is refused
   (`VERIFIER_OUTLIVED_BY_RETENTION`, carrying `retention_horizon_at` and the
   next action `PIN_VERIFIER_RELEASE_FOR_RETENTION_WINDOW`). The horizon is
   readable before the delivery (`GET /v1/projects/{id}/retention-horizon`)
   with its `basis` (`LONGEST_DATED_OBLIGATION` when dates exist,
   `NO_DATED_OBLIGATION` when none do — in which case the window is recorded
   but no comparison is pretended).
5. **Every reader sees whether support has lapsed.** Deliveries and
   verification results report `verifier_support` as `VALID`, `LAPSED` or
   `UNRECORDED`. A lapsed window is stated, never assumed away, and the
   verification still runs — the point is that the record says what the
   verifier's status was.
6. **The verifier is pinned to a published release when one is named.** An
   optional `verifier_release_id` must resolve (`VERIFIER_RELEASE_UNKNOWN`) and
   must still be `supported` (`VERIFIER_RELEASE_RETIRED`, carrying
   `retired_at`). The release's `release_ref` becomes the delivery's verifier
   reference, so the copy and the verifier it was checked with are named
   together (ADR 34).
7. **Closure checks the copy that survives.** Before deactivation, the utility
   custodian's destination row must exist (`CUSTODIAN_COPY_REQUIRED`) and its
   recorded digest must still equal the retained package's digest
   (`CUSTODIAN_COPY_MISMATCH`). A closure that would leave a copy nobody can
   verify is refused rather than completed.
8. **Closure snapshots the live holds.** `holds_at_closure` freezes the active
   preservation holds and the protective holds in force, and the
   `BILLED_ACCOUNT_CLOSED` event records `proof_under_holds` and
   `records_retained: true`. That is the answer to "do not erase proof because
   a contact changes employer": the closure record itself names what was still
   covered at the moment the doors shut.
9. **Independence is an assertion with named parts.** After closure only the
   designated custodian may verify (`403 NOT_A_CUSTODIAN`, carrying
   `custodian_org_id`). The result carries an `independence` block —
   `vendor_account_closed`, `trust_policy_source:
   external_administrative_channel`, `designated_custodian`,
   `verified_from_org`, and the plan's `post_closure_funding_ref` /
   `post_closure_retrieval_ref`. Without externally supplied trust material the
   outcome stays `INDETERMINATE_TRUST`; independence never makes an untrusted
   root trusted.

## Consequences

- The exit is now defensible three ways: *before* (a plan naming who is
  responsible and who pays), *at* (a delivery naming the plan, the pinned
  verifier, the support window and both copies' digests), and *after* (a
  closure snapshot of live holds and a custodian verification that states its
  own independence).
- Two readings that were previously prose are now refusals: a delivery without
  a plan, and a verifier that stops being supported while the records still
  bind.
- The horizon is the longest *dated* obligation the schedules produce. An
  obligation with no due date (`INDEFINITE`, or a class with no schedule) does
  not extend the date; it is visible in the residual-obligation snapshot at
  delivery instead. That is a deliberate choice: inventing a date would be
  worse than stating the basis.
- The pilot does not model contractual remedies, escrow of a verifier binary,
  or an automatic renewal of support when a hold lands after delivery. Those
  are recorded here rather than implied by silence.
