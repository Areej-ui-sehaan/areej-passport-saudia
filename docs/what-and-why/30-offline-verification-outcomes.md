# ADR 30 — Offline verification and explicit unknowns (PR-25)

**Status:** accepted · implemented (535 tests) · **PR:** PR-25
(`app/verify.py`, `bp-verify/1.0`) · **Amended by:** ADR 34 (handover,
pinning, retirement and signing-time trust resolution) · **See also:** ADR 29
(package), ADR 33 (post-exit verification)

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

## Amendment — published and pinned (ADR 34)

Two limits of the original decision surfaced when PRD §16's handover clause
was implemented:

1. **"Deliverable" was not modelled.** A verifier that decides correctly is
   still worthless to a custodian who cannot obtain it, cannot check that the
   bytes are the ones that were published, or cannot tell whether a failure
   is documented. Verification is now published as a checksum-pinned release
   plus a kit whose self-check reproduces the example and every deliberately
   failed fixture (ADR 34, decisions 1–3).
2. **"Independently trusted" was resolved against the present.** Resolving
   the policy at verification time meant a rotation made old packages
   untrusted and a revocation made compromised keys trusted. Trust is now
   resolved at the stated signing instant, with explicit unknowns when the
   archive states no signing time and an integrity failure when the timestamp
   precedes the signature (ADR 34, decision 5).

The outcome vocabulary and the per-file verdicts are unchanged; the new
reason codes (`SIGNER_KEY_NOT_VALID_AT_SIGNING_TIME`,
`SIGNER_KEY_REVOKED_BEFORE_SIGNING`, `SIGNING_TIME_UNKNOWN`,
`TSA_NOT_VALID_AT_TIMESTAMP_TIME`, `TIMESTAMP_BEFORE_SIGNING`) extend it
without collapsing any existing distinction.
