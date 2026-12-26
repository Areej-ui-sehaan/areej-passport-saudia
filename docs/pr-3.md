# PR 3 — Immutable inputs: policy, submission, signing (third engineering iteration)

**Requirement IDs:** PR-11 – PR-16, PR-38 ·
**Acceptance:** A04 (policy fixtures/replay), A19 (recorder ≠ issuer, re-export),
plus the PR-11…PR-16 per-requirement criteria ·
**Delivery-plan iteration:** §12 Iteration 5 ("immutable inputs") ·
**Planning:** [`docs/what-and-why/05-policy-and-checks.md`](what-and-why/05-policy-and-checks.md),
[`06-submission-and-signing.md`](what-and-why/06-submission-and-signing.md),
[`07-native-signed-evidence.md`](what-and-why/07-native-signed-evidence.md)

> Scope guard: only Iteration-5 work is built here. Current-status computation
> and protective holds (PR-17–19), actuals/closeout (PR-20–23), archive/export
> (PR-24–28) and ops (PR-29–32) remain later iterations. Decisions recorded in
> PR-16 are historical facts; whether they can be *relied on now* is PR-17's
> calculation and is deliberately not claimed here.

## What this PR builds

| Module | Responsibility |
| --- | --- |
| `app/policies.py` | PR-11 policy versions/rules + independent approval; PR-12 deterministic check runs (contractor/utility, SUBMISSION/COVERAGE/CLOSEOUT), authorised exceptions |
| `app/submissions.py` | PR-13 packet preview, canonical manifest + digest, idempotent sealing, dispatch / reviewer-receipt / official-receipt tracking, revision comparison |
| `app/reviews.py` | PR-14 assigned reviews, item questions (missing evidence vs substantive), resolutions with actor/time |
| `app/signing.py` | PR-15 single-use challenges bound to manifest digest, presented scope/statement, MFA + mandate recheck, stale-tab 412, explicit refusal; PR-16 typed decisions + verification + reliance flags |
| `app/native_evidence.py` | PR-38 native signed documents / provider proofs / regulator documents / party attestations as distinct kinds; section-63 support inventory |
| `app/db.py`, `app/auth.py`, `app/cases.py`, `app/custody.py`, `app/evidence.py` | New relations; PR-3 role actions + MFA-sensitive actions; sealed-revision immutability guards |
| `app/http_api.py`, `app/seed.py` | `/v1` routes for all of the above; seeded fictional active policy + contractor-imported external order (recorder ≠ issuer) |

### Behaviour highlights

- **Policy (PR-11):** versions carry owner, jurisdiction, instrument, event
  class, effective interval, units/time basis; rules carry clause, required
  evidence, severity, reason ages, resolver and test cases. The creator cannot
  approve their own policy (`INDEPENDENT_APPROVAL_REQUIRED`). Activating v2
  supersedes v1, retains earlier check runs and inputs, and makes them
  non-current — a fresh evaluation is required before reliance.
- **Checks (PR-12):** independent contractor/utility checklists per stage;
  every result is `satisfied|failed|unknown|inapplicable` with source, actual
  input, rationale and resolver. Unknown mandatory inputs block their stage
  (a sender-only custody sample blocks SUBMISSION; the seeded A15
  `REVIEW_REQUIRED` route blocks COVERAGE). Prohibitions outrank exceptions;
  other failures can carry an explicit authorised, time-boxed exception.
  Missing policy returns the PRD wording as an `unknown` blocker, never a pass.
- **Submission (PR-13):** packet shows included files, declared omissions,
  unresolved advisories, exact attestation (“I attest to the submission
  identified below.”) and destination. Sealing freezes one manifest digest
  and is idempotent — submitting twice after a lost response yields one sealed
  revision. Dispatch, reviewer receipt and official filing are separate
  statuses; a reviewer receipt never implies official filing. Sealed revisions
  reject mutation; corrections are comparable successor revisions.
- **Review (PR-14):** questions distinguish `missing_evidence` from
  `substantive_objection`, keep field/clause/next-owner, and resolutions
  preserve actor, time and evidence ref. The preparer view is one field at a
  time (`SUPPLY_EVIDENCE` / `RESPOND_TO_OBJECTION`).
- **Signing (PR-15):** signer is derived from the session; MFA is required;
  the challenge binds intent, role, delegation evidence and the exact digest
  for 10 minutes, single-use. Editing in a second tab (successor revision or
  changed bytes) fails completion with `412 REVISION_SUPERSEDED` +
  `current_revision`. Refusal is recorded beside signatures, not discarded.
- **Decisions (PR-16):** `RECEIPT` is stored with `is_authorisation=false`
  (`recorded_receipt_only`); request-changes, refusal, treatment-retest,
  diversion and external authorisation are distinct intents with issuer,
  recorder (always separate), external ref, point, quantity basis, effective
  window and typed conditions. An external authorisation with an unmet
  condition stays `blocked_conditions` even after independent verification.
- **Native evidence (PR-38/A19):** the four artefact kinds never merge.
  A contractor importing a regulator order is recorder, never issuer
  (`RECORDER_CANNOT_BE_ISSUER`); verification needs a different authorised
  person; unknown device facts stay `unknown`. The section-63 support
  inventory is read-only, disclaimed, and re-export-stable (identical ids and
  digests after rotation — no replacement proofs).

## Traceability

| Requirement | Implementation | Automated evidence |
| --- | --- | --- |
| PR-11 Policy | `policies.create/submit/approve`, supersession, run currency | `test_policies.TestPolicyLifecycle` |
| PR-12 Checks | `policies.run_checks` evaluators, exceptions | `TestChecks` (unknown blocks, sender-only custody, missing policy, prohibition vs exception, inapplicable) |
| PR-13 Submission | `submissions.build_packet/seal_revision/record_*` | `test_submissions_signing.TestSubmission`, HTTP seal-duplicate test |
| PR-14 Review | `reviews.assign/add_question/resolve` | `TestReview`, preparer next-owner view |
| PR-15 Signature | `signing.create_challenge/complete/refuse` | `TestSigning` (stale tab both paths, reuse, MFA, refusal retained) |
| PR-16 Decision | `signing.record_decision/verify_decision` | `TestDecisions` (receipt≠authorisation, conditions block) |
| PR-38 Native evidence | `native_evidence.register/verify/section63_inventory` | `test_native_evidence` (A19 recorder/issuer, kinds distinct, stable re-export) |
| §17 stale contract | `412 REVISION_SUPERSEDED` with current revision | service + HTTP stale tests |

Run the suite (94 tests, no dependencies):

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile app/*.py tests/*.py
BATCH_PASSPORT_DEV_MODE=1 python3 -m app
```

## Deliberately out of scope (later iterations)

PR-17 current-status/holds and PR-18/19 stops/escalation (Iteration 6) — a
recorded decision here is a historical fact, not a current-reliance verdict.
PR-20–23 actuals/closeout/dispute, PR-24–28 export bundle/verifier, PR-29–32
ops/localisation. Real DSC/eSign provider integration replaces the pilot
provider-proof reference behind the same challenge contract (ADR 06); no
certification is claimed for the section-63 inventory.

## Known limitations of this slice (honest list)

- **Pilot signing proof** is a provider-proof reference + digest computed
  against the challenge (the managed JWS/DSC/eSign provider is bought, per
  Delivery Plan §10). The observable contract — presented scope, one-use
  challenge, MFA, mandate recheck, stale rejection, refusal — is fully
  enforced; cryptographic provider verification is not claimed.
- **Evaluator kinds are a closed set** by design; policy owners version rule
  content, but new evaluator kinds need code + tests (ADR 05).
- **`check_action` fallback** (PR-1 semantics) lets a utility role with the
  action in its role map act on the seeded EPC project; per-case grant
  scoping for cross-party review is tightened with Iteration 6 status work.
- **Single-node SQLite** still serialises writers through `store.tx()`; the
  UNIQUE constraints (one submission per revision, one challenge use) are the
  durable invariants if the store is later horizontalised.
- The HTTP router is at ~910 lines (under the 1,000 ceiling): it is a thin
  transport layer; if it grows, handlers move to per-resource routers first.
