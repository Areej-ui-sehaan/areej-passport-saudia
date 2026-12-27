# PR-2 system map — Iteration 4 (cases, evidence, transport)

> PR-3 additions (Iteration 5, immutable inputs) are recorded in ADR 05–07:
> `policies.py` (PR-11/12) gates `submissions.py` (PR-13 sealing/tracking),
> which freezes the manifest `signing.py` binds challenges to (PR-15), with
> `reviews.py` (PR-14) and typed `decisions` (PR-16) beside it, and
> `native_evidence.py` (PR-38) keeping external artefact kinds distinct.
> Sealed revisions are immutable in `cases.py`/`custody.py`/`evidence.py`.
>
> PR-4 additions (Iteration 6, signed decision) are recorded in ADR 08–09:
> `status.py` (PR-17) derives current reliance from `signing.py` decisions,
> `holds.py` (PR-18/19) imposes protective holds that win the §18 signing
> race, `actuals.py` (PR-20/21) records executions and immutable closeouts
> over the transport ledger, and `followups.py`/`disputes.py` (PR-22/23)
> keep missing reports "Unknown" and closed records disputable.
>
> PR-5 is the PR-05 audit (ADR 10): facility-scoped asset identity with
> verified-context resolution (`cases.resolve_asset`), reasoned revisions
> and related batches for material changes, observable prior lineage, and
> duplicate-detection warnings with a logged distinctness basis.
>
> PR-6 is the PR-06 audit (ADR 11): the pure `quantities.py` parser gains
> per-unit rate factors (MLD ≠ KLD), exact Decimal derivation and canonical
> Indian grouping, while `cases.set_quantity` enforces unit retention,
> state/value coherence, ordered windows with originals retained, validated
> precision/time-zone, and a recorded rate basis for rate derivation.
>
> PR-7 is the PR-07 audit (ADR 12): declaration capture enforces status
> coherence and duplicate refusal, an explicit `none`/`complete` assertion
> makes empty lists honest, and restricted-disclosure access is derived
> from actor grants server-side (new `restricted_disclosure_access`
> action) instead of client-supplied flags, with the contractor seal view
> recording restricted entries pending reviewer evaluation.
>
> PR-8 is the PR-08 audit (ADR 13): splits enforce allocation⇔opening
> coherence, single-parent and acyclic lineage (checked inside the write
> transaction), merges become explicit reasoned links that close the
> merged batch without rewriting history, and revision comparison flags
> physical changes hiding under an administrative kind.
>
> PR-9 is the PR-09 audit (ADR 14): custody receipts bind to the offer's
> named recipient with server-derived sender/recorder identities and no
> self-acceptance, receipts are terminal (denied/broken carry a reason and
> dispute the sample), completeness follows the latest handoff, and sealed
> revisions refuse custody mutations.
>
> PR-10 is the PR-10 audit (ADR 15): evidence imports always land
> quarantined/pending, a human review acceptance (with scan clearance and
> an in-scope official reference) gates rule use, superseded versions
> satisfy nothing, and a superseding correction flags decisions taken on
> the old version — downgrading their reliance until re-verification.
>
> PR-11 is the PR-11 audit (ADR 16): policy versioning fields (jurisdiction,
> instrument, clause, required evidence, resolver) are required at draft
> creation with typed evaluator params, future-effective activations keep
> the incumbent active until the new interval starts, check runs retain
> their full input snapshot, and approval explicitly requires MFA plus an
> independent approver.
>
> PR-12 is the PR-12 audit (ADR 17): check results and blockers follow the
> §06 precedence (prohibition → mandatory information → deterministic →
> advisory, all reasons kept), inapplicable results state their scoped
> basis, exceptions require a basis/live window/real rule, corrupt legacy
> params block instead of crashing, and empty stage/checklist rule sets
> fail closed.
>
> PR-13 is the PR-13 audit (ADR 18): a sealed revision's packet is the
> stored manifest/check run (never recomputed from live data), seal
> retries must carry identical destination/omissions or refuse,
> destination and shaped omissions are required at seal, the manifest
> binds the declaration assertion, receipts are terminal and idempotent
> with recorder identity and registry-unique references, official
> receipt requires prior dispatch, and tracking times are validated
> instants.
>
> PR-14 is the PR-14 audit (ADR 19): review assignees resolve to real,
> preparer-independent people (one active review per revision, retry-
> idempotent), only the assignee raises item-level questions, every
> question carries its single field, source clause and named next
> owner, completed reviews are terminal, and resolution is identity-
> bound (asker never resolves; named next owner only).
>
> PR-15 is the PR-15 audit (ADR 20): signing challenges bind sealed
> packets only, TTLs are server-bounded, delegation evidence is
> server-derived, superseded revisions refuse new challenges, and
> signature history is insertion-ordered; the second-tab race still
> fails completion with 412 `REVISION_SUPERSEDED`.
>
> PR-16 is the PR-16 audit (ADR 21): decision reliance is window-aware
> (expired ⇒ `blocked_expired`, future ⇒ withheld until a post-opening
> verify), issuers and submission linkage resolve at record time, the
> independent verifier re-attests condition fulfilment, the issuer
> cannot verify their own issuance, and receipts can never appear as
> authorisations.

This document is the architecture baseline for the second engineering iteration
(`pr 02`), defined by the Delivery Plan §12 Iteration 4: **PR-05 → PR-10 with
PR-35 → PR-37**. It builds directly on the PR-1 identity/authority slice
(`docs/pr-1.md`) and extends the same dependency-free Python 3.11
(`http.server` + SQLite) modular monolith.

> Scope guard: this iteration covers ONLY the work prescribed for PR 2
> (Iteration 4). Signing/countersignature (PR-14–19, Iteration 5–6),
> stops/scope-holds (PR-17–23), archive/verifier (PR-24–28) and
> load/ops (PR-29–32) remain deliberately OUT of scope and are not built here.

## System boundaries (as-is + this iteration)

| Boundary | PR-1 state | PR-2 change |
| --- | --- | --- |
| Identity / access | `auth.py`, `projects.py` | unchanged (PR-01/02/03) |
| Authority scope | `authority.py` | unchanged (PR-04/33/34) |
| Batch passport / case | — | **new `cases.py`** (PR-05/06/07/08) |
| Quantities & units | — | **new `quantities.py`** (PR-06/35) |
| Custody | — | **new `custody.py`** (PR-09) |
| Lab evidence | — | **new `evidence.py`** (PR-10/37) |
| Transport | — | **new `transport.py`** (PR-36) |
| Store / audit | `db.py` | extended schema + reuse journal |
| HTTP contract | `http_api.py` | new `/v1` routes for the above |
| Demo fixture | `seed.py` | B-047-style batch + trip |

## Component interactions (data flow)

```
                 HTTP /v1 (http_api.Router)
                          │  auth.actor_from_token (recheck every request)
                          �落差
   cases ──(open/lineage)──▶ quantities  (canonical litres, IST/UTC)
      │  batch_id / revision_id
      ├──▶ custody  (sample + handoff registry)
      ├──▶ evidence (immutable files + NABL scope)
      └──▶ transport (consignment + reconciliation)
                          │
                          ▼
              db.Store (SQLite, single conn, RLock tx)
                          │  append_event → hash-chained audit_events
                          ▼
                    hash-chained journal (verify_chain)
```

Every mutation routes through `store.tx()` (already holds an `RLock`), so the
case/lineage/transport reservation invariants are serialised under true
concurrency without a new lock. The audit journal shape is reused unchanged;
each new table emits its own event rows.

## Stocks, flows, feedback loops considered

- **Stocks:** opening inventory (litres) on a batch; remaining parent volume
  for splits; in-transit vs at-site for transport.
- **Reinforcing risk — retry storms / double counting:** duplicate imports and
  duplicate receipts are dampened by unique (issuer, report_id, version) and
  (consignment_id, receipt_ref) keys; idempotency header already covers POSTs.
- **Balancing loops — backpressure / bounded precision:** quantities use
  `Decimal` with explicit precision; a rate (KLD/CMD) can never silently
  become a batch volume without an explicit interval.
- **Second-order:** revoking a delegate still hides the batch (existing
  `can_access_project`); a split that exceeds parent remainder is rejected
  before any volume is reserved, so downstream reconciliation can never
  over-allocate.

## Build / test / lint commands

```
python3 -m unittest discover -s tests -v
BATCH_PASSPORT_DEV_MODE=1 python3 -m app
```
No third-party dependencies (stdlib only) — the same constraint the PR-1 slice
established. Each new module ships unit + contract tests; failure-injection
tests cover invalid payloads, capacity overflow and duplicate imports.

## Coding conventions (inherited from PR-1)

- One module per concern; SRP; transport/UI separated from domain logic.
- Every public function takes `store: Store` and (where relevant) an
  `actor: Actor`; authorisation is re-checked at commit (`auth.check_action`).
- All failures raise `ApiError` with a stable `{code, message, correlation_id,
  retryable, next_actions}` body; never leak internals over the wire.
- Files stay ≤ 1000 lines (target 200–500); `quantities.py` is pure and the
  most-tested unit.
