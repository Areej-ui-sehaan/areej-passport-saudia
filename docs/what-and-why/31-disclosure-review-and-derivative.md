# ADR 31 — Disclosure review and limited derivatives (PR-27)

**Status:** accepted · implemented (482 tests) · **PR:** PR-27
(`app/disclosure.py`, redaction path in `app/export_package.py`) ·
**See also:** ADR 28 (derivative determinism), ADR 29 (limited-scope verdict)

## Context and problem

PRD §10 PR-27 asks to separate restricted, shared and releasable fields, and
to record authority, review decision, omissions and derivative identity. The
acceptance test is:

> a limited export removes restricted contact details and hidden metadata;
> public-authority disclosures go to the designated reviewer.

Disclosure is the one feature where "convenience" produces unlawful outcomes:
a single administrator who can both request and approve a release will
eventually do exactly that, and a redaction implemented as "drop the bytes"
leaves the metadata that identifies the person you meant to protect.

## Decision

1. **Three-way field register.** Every exported field is `restricted`,
   `shared` or `releasable`, with a project baseline materialised on first use
   (`person.email`, `hold.contact_ref`, `artefact.device_facts`,
   `artefact.provenance` restricted; quantities and event purposes shared;
   decision external refs and destinations releasable). A project may *add* a
   classification with its own reason and authority reference but may not
   re-classify an existing field in place (`CLASSIFICATION_CONFLICT`) — the
   register is an argument that can be read, not a setting that can be
   flipped.
2. **The review is separate from the request.** A request names its purpose,
   authority reference and approved categories, plus a designated reviewer who
   must be the project's `designated_reviewer` party, belong to the receiving
   organisation, differ from the requester and hold restricted-disclosure
   access. Anyone else deciding is `403 NOT_THE_DESIGNATED_REVIEWER`.
3. **Public-authority releases need an independent second check.** Approving a
   public-authority disclosure requires a second person distinct from both the
   requester and the reviewer (`SECOND_CHECK_REQUIRED`,
   `SECOND_CHECK_NOT_INDEPENDENT`). A vendor cannot be the only human between
   a request and a disclosure.
4. **Omissions are bounded by the approval.** A derivative may only withhold
   the categories the review approved (`OMISSION_NOT_AUTHORISED`), and every
   withheld path carries its category in the inventory. Restricted fields in
   the case projection are replaced with `[WITHHELD]`; restricted originals
   are listed as withheld rather than silently absent.
5. **Hidden metadata is exported so it can be redacted.** Device facts and
   provenance are part of the signed content (not merely a database column),
   so a derivative that removes them can be *shown* to have removed them, and
   the verifier checks the declared omissions against the index.
6. **The derivative is a first-class package.** It is built by the PR-24
   builder, signed and timestamped, carries `derivative_of` and
   `claims_original_completeness=false`, and verifies as
   `LIMITED_BY_SCOPE`. A derivative that tampers itself into claiming
   completeness is refused (`REDACTED_CLAIMS_COMPLETENESS`).

## Consequences

- The acceptance probe fails closed: without an authority reference the
  request is `MISSING_BASIS`; without the designated reviewer the decision is
  `403`; without approval the derivative is `DISCLOSURE_NOT_APPROVED`; with an
  unapproved category it is `OMISSION_NOT_AUTHORISED`.
- A recipient of a limited export can see *what* was withheld and *under which
  authority*, instead of receiving an incomplete file that looks complete.
- Two-person discipline is enforced by data, not by policy prose, and each
  step is journalled (`FIELD_CLASSIFIED`, `DISCLOSURE_REVIEW_REQUESTED`,
  `DISCLOSURE_REVIEW_DECIDED`).
- The register is deliberately coarse (field-level, not value-level). Finer
  granularity would need per-row classification; the pilot keeps the auditable
  property — every omission is declared and attributable.
