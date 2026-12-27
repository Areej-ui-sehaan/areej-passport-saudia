# ADR 30 — Offline verification and explicit unknowns (PR-25)

**Status:** accepted · implemented (482 tests) · **PR:** PR-25
(`app/verify.py`, `bp-verify/1.0`) · **See also:** ADR 29 (package),
ADR 33 (post-exit verification)

## Context and problem

PRD §10 PR-25 asks for a documented offline verification path, independently
trusted signer roots, archived trust evidence, per-file checks and *explicit
unknown outcomes*. Its acceptance test is deliberately destructive:

> modify one byte / remove an attachment / omit a timestamp trust chain in
> separate tests → verifier reports *different* failure reasons.

A verifier that answers "bad" for all three is useless: the recipient cannot
tell a corrupted download from a missing attachment from a package whose
timestamping was never completed. Equally, a verifier that answers "ok"
because it found the roots inside the package it is checking has proved
nothing at all.

## Decision

1. **Seven outcomes, ordered by severity.** `INVALID` (malformed or hostile
   archive), `FAILED_INTEGRITY` (content does not match its digest,
   signature or journal chain), `INCOMPLETE` (an expected file is absent),
   `INDETERMINATE_TRUST` (everything present and self-consistent, but roots or
   time evidence cannot be established), `HISTORICAL_ONLY` (intact, but a
   newer sequence exists), `LIMITED_BY_SCOPE` (a derivative), and only then
   `VERIFIED_WITHIN_SCOPE`. The reported outcome is the most severe finding,
   and every finding keeps its own reason code.
2. **Distinct reason codes per failure class.** `DIGEST_MISMATCH`,
   `SIGNATURE_INVALID`, `EVENT_DIGEST_MISMATCH`, `JOURNAL_HEAD_MISMATCH`,
   `MISSING_REQUIRED_FILE`, `TIMESTAMP_PROOF_MISSING`,
   `TIMESTAMP_TRUST_CHAIN_MISSING`, `SIGNER_ROOT_NOT_TRUSTED`,
   `TSA_ROOT_NOT_TRUSTED`, `TRUST_POLICY_KEY_MISMATCH`,
   `CHECKPOINT_NOT_SUPPLIED`, `NEWER_SEQUENCE_EXISTS`,
   `NEWER_WITNESSED_SEQUENCE`, `REDACTED_CLAIMS_COMPLETENESS`,
   `DUPLICATE_PATH`, `UNSAFE_ARCHIVE_PATH`, `UNEXPECTED_FILE`.
3. **Trust comes from outside the package.** The package carries key
   *identifiers and digests* (`proof/signer-evidence.json`,
   `proof/timestamps.json`, `proof/index-signature.json`) so a holder can
   archive the evidence, but the roots used for checking are supplied by the
   caller (`trust_policy`) from an independent channel. No policy ->
   `INDETERMINATE_TRUST`, never "verified". A policy that disagrees with the
   archived key material -> `TRUST_POLICY_KEY_MISMATCH`.
4. **Unknown is a first-class answer.** `history_completeness` and `freshness`
   are `unknown` without a witnessed checkpoint. A witnessed head that
   disagrees with the package's journal is `JOURNAL_HEAD_MISMATCH`
   (`FAILED_INTEGRITY`), not a warning. `HISTORICAL_ONLY` explicitly means
   "intact, but this is not the current state".
5. **Per-file verdicts.** `files[]` reports `verified`, `digest_mismatch`,
   `missing`, `unexpected` or `withheld` per expected path. A recipient can
   attach the failing path to a support request instead of "the package
   failed".
6. **Nothing executes.** Executable magic bytes, absolute or parent-relative
   paths, duplicate entries and unknown files are refused; verification reads
   bytes, never unpacks or runs them.

## Consequences

- The three acceptance probes produce three different outcomes and disjoint
  reason codes; the tests pin that difference rather than a single failure.
- Verification runs with the vendor gone: a directory, a file mapping and a
  trust policy are sufficient. This is what makes PR-28's post-exit custodian
  check possible.
- The verifier cannot promise admissibility or freshness on its own, and the
  package's `readable/verify.md` says so: it establishes that the bytes are
  the bytes that were signed, at the time the timestamp claims, within the
  scope declared.
- Verdicts start `verified` and can only be degraded by evidence. Starting
  from `unknown` turned correct packages into `INDETERMINATE_TRUST` and made
  the outcome meaningless.
