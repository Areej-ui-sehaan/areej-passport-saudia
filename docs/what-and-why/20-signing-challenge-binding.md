# ADR 20 — Signing challenge binding (PR-15)

**Status:** accepted · **PR:** PR-15 (audit of the PR-3 signing slice,
`app/signing.py` challenge lifecycle) · **Amends:** ADR 06

## Context and problem

PRD §07 PR-15: *"Reauthenticate each person, present the signed scope,
bind a single-use challenge to the exact bytes, record delegation
evidence and support explicit refusal to sign."* Acceptance: a second
tab edits after the preview; finalization fails stale and the signer
must inspect the new version.

The PR-3 slice already enforces much of this (session-derived signer,
hashed single-use token, MFA at create and complete, expiry,
412-on-superseded, tx-level single-use recheck, refusal as a retained
outcome). A 15-scenario probe found the remaining binding gaps:

- **Challenges can bind unsealed drafts.** `create_challenge` on an
  unsealed revision builds a manifest from live data (empty
  destination unless the caller supplies context) and binds that
  digest. Seal later recomputes a different packet, so a signature can
  attest bytes that are not the sealed submission — breaking the
  "exact bytes" chain PR-13 established. Caller-supplied
  destination/omissions context makes the bound digest arbitrary.
- **TTL is client-controlled and unvalidated.** `ttl_minutes="abc"`
  crashes `int()` with an uncaught `ValueError` (500-class);
  `999999` mints a challenge expiring in 2028; `-5` mints a
  born-expired challenge (the legacy expiry test relied on this).
- **Delegation evidence is client-asserted.** A caller-supplied
  `delegation_ref` string is stored verbatim, so the record can claim
  delegation that was never derived from a grant, party roster or
  membership.
- **Challenges can be created on superseded revisions**, where
  completion is guaranteed to fail 412 — noise challenges against stale
  versions.
- **Signature history ordering is random within a second**
  (`ORDER BY created_at, id` over random ids; probe: insertion
  `[signed, refused]`, listed `[refused, signed]`).

## Decision

1. **Sealed-only challenges.** `create_challenge` requires a sealed
   submission for the revision (`422 REVISION_NOT_SEALED`). The
   preview endpoint stays available pre-seal for inspection — preview
   presents scope, but only a challenge *binds*. The pre-seal
   context-override and digest-rebuild paths become unreachable and
   are removed; completion still compares the submission's stored
   digest to the challenged digest.
2. **Server-bounded TTL.** `ttl_minutes` must be a whole number
   (int or digit string) in **1..30** (default 10), else
   `VALIDATION_FAILED`. No crash, no born-expired, no decades-long
   challenges.
3. **Delegation is derived, never client-supplied.**
   `delegation_ref` at create is ignored; the stored value always
   comes from `_delegation_ref` (live grant → party delegation →
   `membership:<org>:<role>` fallback).
4. **No challenges on superseded revisions** (`409
   REVISION_SUPERSEDED` with `current_revision` extras, mirroring
   completion). The preview-then-supersede race still resolves at
   completion with 412 — the PRD acceptance scenario is preserved.
5. **Signature history in insertion order** (`created_at, rowid`),
   matching the PR-14 fix.

Retained controls (verified by probe, pinned by tests): MFA at create
and complete, signer (person+org) binding, hashed-token comparison,
single-use incl. refusal terminality, expiry enforcement with status
transition, role_ref must be held, refusal requires a reason and is
retained beside signatures, holds race guard (iteration 6).

## Alternatives considered

- **Allow unsealed challenges but bind destination/omissions
  strictly.** Rejected: a draft manifest can still drift in parties,
  evidence and quantity between challenge and seal; the sealed packet
  must be the only signable byte scope (PR-13's whole point).
- **Clamp TTL silently.** Rejected: silent mutation of a security
  parameter hides client bugs; refuse with validation (house pattern).
- **Refuse client-supplied `delegation_ref`.** Rejected in favour of
  derive-always/ignore-supplied: older clients (demo UI) may send the
  field; ignoring it can never pollute the record, refusing could
  break flows for no integrity gain.
- **Permit superseded-revision challenges for historical
  countersignature.** Rejected: re-signing a stale version after a
  successor exists is exactly the confusion the 412 guard exists to
  prevent; history remains readable via `list_signatures`.

## Consequences and failure modes

- Two legacy tests are superseded: the pre-seal same-revision-edit
  half of `test_stale_tab_rejected_after_successor_and_after_edit`
  (unsealed challenges no longer exist to go stale) and the
  `ttl_minutes=-1` expiry mechanism in
  `test_expired_and_non_mfa_challenges` (expiry now induced via the
  stored row, as a clock would). The PRD acceptance half (sealed →
  successor → 412) is retained and pinned.
- Callers passing `destination`/`declared_omissions`/`delegation_ref`
  to create keep working; the values no longer influence the bound
  challenge.
- `signing_preview` on an unsealed revision still returns a draft
  digest with `submission_id: null`; clients must not treat preview
  as signable state (documented in the test).
