# ADR 35 — Export jobs with rechecked entitlement, and a witnessed horizon

Status: accepted (2026-12-27). Applies to PRD §17 (export contract) and §16
(verification reporting, failure mode A08).

## Context

Two PRD sentences were unimplemented, and both concern the same question:
*what exactly does this artefact claim?*

§17 says the export request takes a cutoff, a purpose and a permitted
audience, answers `202` with a job id, and that entitlement is rechecked at
assembly **and** at download. The pilot had a single synchronous
`POST /exports` that built immediately: it recorded no purpose, no audience
and no job, so a grant revoked seconds later still produced a full package,
and a package assembled for one organisation could be downloaded by any
caller with the `export_build` grant.

§16 says the offline verifier must report *the newest externally witnessed
sequence*. It reported a boolean "prefix witnessed" without the number, so a
checkpoint that covered the first half of a journal made the whole journal
read as witnessed — A08's "a valid prefix treated as whole history".

## Decision

1. **A request is a row, not a build.** `export_jobs` persists
   `purpose`, `audience`, `profile`, the frozen `as_of_seq` and
   `cutoff_recorded_at` before anything is built. Assembly reads the frozen
   cutoff from the row, never from the caller, so the package a job later
   produces is the package the requester asked for even if the journal moved.
2. **Entitlement is a precondition checked at each moment of use, not a
   property of the request.** Assembly and download each call
   `_require_entitlement`; a lapse yields `403 ENTITLEMENT_LAPSED` with
   `checked_at`, the underlying `original_code` and
   `next_actions=["REQUEST_NEW_GRANT"]`. The job is left intact and queued so
   that a still-entitled officer can complete it — a lapse blocks a moment,
   it does not delete the request. Audience membership is a second gate at
   the same two moments (`403 AUDIENCE_EXCLUDED`).
3. **Purpose and audience are closed vocabularies with helpful refusals.**
   The purpose list is the one the PRD names; an audience must be the
   requesting organisation or a party on the project. Both refusals list what
   *would* be accepted, because the alternative — a generic 403 — makes a
   typo indistinguishable from probing.
4. **The pilot route stays synchronous but becomes a wrapper.**
   `synchronous_export` requests a job, assembles it, and returns the package
   with `job_id`, `purpose` and `audience` attached. Existing pilot callers
   keep one round trip; every package now has a job and an audit trail.
   Derivatives (PR-27 redaction) bypass jobs: they are authorised by a
   recorded review, not by an audience, and a job with a non-`FULL` profile
   is refused rather than silently downgraded.
5. **The verifier reports a horizon, not a flag.** `newest_witnessed_seq` is
   a sequence number or `null`; `witnessed_horizon` carries the witnessed
   `seq`, its `digest` and `covers_cutoff`. `history_completeness` becomes
   three-way — `verified`, `prefix_witnessed` (intact prefix, unwitnessed
   tail, reason `UNWITNESSED_TAIL`), `behind_witness` (archive stops before a
   witnessed sequence, reason `NEWER_WITNESSED_SEQUENCE`, package
   `HISTORICAL_ONLY`) — plus `unknown` when no checkpoint was supplied.
   `prefix_witnessed` keeps the package `VERIFIED_WITHIN_SCOPE`: the claim
   being made is about the prefix, and the verifier states the bound instead
   of weakening the whole verdict.

## Consequences

- A re-delivery of the same job reproduces the same package digest even if
  the journal advanced between request and assembly; a *new* request after
  the advance legitimately produces a different one. The distinction lives in
  the job row, which is observable and auditable.
- Revocation semantics are now uniform: an audit reader can see
  `EXPORT_JOB_REQUESTED` with a purpose and audience, `_ASSEMBLED`,
  `_DOWNLOADED` (with `download_count`) and `_FAILED` with a code.
- Verifiers can distinguish "witnessed through sequence N" from "witnessed
  through the cutoff" without heuristics, and `readable/verify.md` gives the
  recipient the same rule in prose.
- When no checkpoint is supplied the answer is `null` plus
  `CHECKPOINT_NOT_SUPPLIED`; there is no state in which an absent witness
  reads as a complete history.
