# ADR 03 — Custody registry and immutable lab evidence (PR-09 / PR-10 / PR-37)

**Context.** PR-09 records sample custody (parent/split relationship, batch
revision, collection actor, location, source time, custodian, seal, handoff
parties, receipt, storage, final disposition). Acceptance: two split IDs — one
sender-assertion only, one fully acknowledged — the unresolved one keeps any
completeness check in the `unknown`/`fail` state. PR-10 attaches immutable source
files (issuer, report id, issue time, amendment link, method, result, qualifier,
unit, reporting limit, analyst/org, review status, provenance); importing a
corrected report preserves both byte streams and shows the difference, and flags a
previously signed decision for review. PR-37 verifies lab scope, dates and
recognition independently; an out-of-scope certificate cannot satisfy a disputed
mandatory requirement, and an ordinary split record cannot stand in for a required
official reference.

**Considered alternatives.**
1. *Store uploaded bytes in the DB BLOB.* Rejected for the pilot: the PRD asks for
   an *immutable version*, digest, media type, length and scan state. We store
   metadata + `raw_digest` + `immutable_version`; the bytes live in an object
   store in production. The digest is the integrity boundary we can actually test
   here.
2. *Trust the issuer's stated scope.* Rejected: PR-37 requires *independent*
   verification — matrix/parameter/method scope rows linked to the certificate,
   checked against the reported matrix.

**Decision.**
- `samples` + `custody_handoffs`: a handoff is `pending` (sender assertion only)
  until an `acceptance_ref` is recorded, at which point `receipt_status` becomes
  `accepted`. `custody_completeness(batch_revision_id)` returns a blocker for any
  `pending` handoff — the unresolved split ID keeps the check failed.
- `evidence_files`: one row per immutable version; `UNIQUE(issuer, report_id,
  immutable_version)` deduplicates byte-identical re-imports. A corrected report is
  a *new* version (`supersedes_id` link) — both streams retained. `scan_status`
  starts `quarantined`; a rule may not use a quarantined file until `cleared`.
- `lab_certificates` + `lab_certificate_scopes` (matrix/parameter/method) +
  `evidence_attestations`: `verify_lab_scope` is `in_scope` only when the
  certificate is date-valid **and** the reported matrix is in scope; otherwise
  `out_of_scope` (report preserved, mandatory evidence test fails). The mandatory
  evidence gate requires an *official reference* (a verified certificate), so a
  mere custody `split` record cannot satisfy it (`MISSING_OFFICIAL_REFERENCE`).

**Consequences / second-order.**
- Immutable versions mean a corrected report never overwrites the prior byte
  stream, so any decision signed against the old version stays reviewable — this
  is exactly the PR-10 "flag for review before current reliance" behaviour.
- Dedupe-by-digest prevents the PR-18 "duplicate import" failure (no silent
  mutation / duplicate quantity).
- Scope verification failing closed (out_of_scope still keeps the file) matches the
  PRD "an out-of-scope report remains evidence of what was submitted".

> **PR-09 audit amendment (ADR 14).** The PR-09 slice is hardened: sender
> and acceptor identities are server-derived and acceptance binds to the
> offer's named recipient; receipts are terminal (denied/broken need a ref
> and enumerated reason and mark the sample disputed); completeness follows
> the *latest* handoff in insertion order; receipt references are unique
> registry-wide; sealed revisions refuse custody mutations; and the missing
> PR-09 fields land (`storage_ref`, custodian transfer on receipt, a
> post-receipt final-disposition transition). See
> [`14-custody-receipt-binding.md`](14-custody-receipt-binding.md).
>
> **PR-10 audit amendment (ADR 15).** The PR-10 slice is hardened: imports
> always land quarantined/pending (no self-clearing), a human review
> transition gates rule use together with scan-clearance and the official
> reference, superseded versions satisfy nothing, scan transitions are
> monotonic, digests are computed-authoritative, correction chains are
> single-superseder and same-report, and a superseding import flags
> decisions taken on the old version — downgrading their reliance until an
> independent re-verification. See
> [`15-evidence-quarantine-review-and-decision-flagging.md`](15-evidence-quarantine-review-and-decision-flagging.md).
