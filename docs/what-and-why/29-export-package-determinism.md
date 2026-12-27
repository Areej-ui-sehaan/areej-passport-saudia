# ADR 29 — Export package determinism and scope (PR-24)

**Status:** accepted · implemented (535 tests) · **PR:** PR-24
(`app/export_package.py`, `app/schema_pr24.py`) · **See also:** ADR 30
(verification), ADR 32 (redaction)

## Context and problem

PRD §10 PR-24 asks for a package "as of a committed sequence" containing a
readable chronology, originals, signed manifests, decisions, delegation
evidence, receipts, disputed entries and a machine-readable inventory. The
acceptance criterion is adversarial:

> export the same sequence twice; signed content hashes agree despite
> different packaging dates; a redacted derivative cannot claim original
> completeness.

Two properties pull against each other. A package has to be *reproducible*
(so a recipient can re-derive it and compare hashes) and *self-describing*
(it must say when it was produced, by whom, and under which id). Any field
that changes per build — a UUID, a clock reading, an "exported" audit entry —
destroys reproducibility if it is signed, and destroys accountability if it is
not recorded at all.

A second problem is scope. "As of sequence N" cannot be implemented with
`created_at <= cutoff_time`: recorded timestamps have one-second resolution,
so a record committed in the same second but *after* the cutoff leaks into a
replay, and an export built minutes later contains records the package claims
did not exist.

## Decision

1. **Split signed content from packaging metadata.** The signed content digest
   covers only the record projections, the supplied originals, the proof
   files, the readable renderings and the audit events up to the cutoff. The
   package id, `created_at`, builder identity and the build's own audit entry
   live in `index.json.packaging`, outside the digest. Two builds of the same
   sequence therefore agree on `content_digest` and on the signature value
   while carrying different packaging dates and ids.
2. **Cutoff is the journal sequence, resolved per entity.** An entity is in
   scope when *the sequence of its own audit event* is `<= cutoff`. Rows whose
   entity has an event after the cutoff are excluded even when the recorded
   second matches; only rows that were never journalled fall back to
   `created_at`. Child rows (escalation notices and attempts, hold field
   confirmations, follow-up outcomes, consignment receipts) inherit their
   parent's membership instead of being timestamped independently. This makes
   replay-after-the-fact byte-identical to the original build.
3. **Originals are bytes, not references.** Evidence and native-evidence rows
   persist the uploaded content. A row without bytes is exported as
   `reference_only`, the package completeness becomes `DECLARED_OMISSIONS`,
   and the verifier reports it. Silently shipping a digest and calling the
   result "originals" would be the exact overclaim A08 warns about.
4. **A derivative declares itself.** `profile=REDACTED` requires a source
   package and an authority reference (or an approved disclosure review); it
   records `derivative_of {package_id, content_digest}`, sets
   `claims_original_completeness=false`, and lists every withheld path with
   its omission category. A derivative of a derivative is refused.
5. **Raw bytes never travel as JSON.** The export response carries the signed
   inventory; the bundle endpoint carries base64. Domain responses use
   `_public_row()` and report `original_bytes_retained` instead of a blob.

## Consequences

- Reproducibility is checkable by anyone: build, build again, compare
  `content_digest`. Packaging differences are visible but cannot change the
  signed claim.
- An export is bounded by a fact (a committed sequence) rather than by a
  wall-clock second, so "as of" survives concurrent writes.
- A recipient can tell an original from a derivative from a derivative that
  claims to be an original (the verifier refuses the last).
- Storage cost: originals are duplicated into the archive package. For the
  pilot's file sizes this is acceptable; a production deployment would move
  blobs to content-addressed storage and keep the digest mapping.
- Completeness is a *declared* property with reasons, not an assumption:
  `ORIGINAL_COMPLETE` is only claimed when every required object was supplied.
