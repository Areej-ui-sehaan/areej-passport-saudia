# ADR 18 — Sealed-packet fidelity, seal-retry coherence and tracking integrity (PR-13 audit)

**Context.** PR-13 (PRD §06) requires showing the final packet — all
included files, declared omissions, unresolved advisory items, exact
attestation and destination — then sealing **one** revision, recording
dispatch, and tracking reviewer receipt and official filing as separate
facts. Acceptance: *submit twice after a lost response; one sealed
revision exists; delivery is visible independently of reviewer receipt and
official filing.*

ADR 06 built the slice (PR-3): canonical manifest + SHA-256 digest,
idempotent seal (existing row returned on retry), separate dispatch /
reviewer-receipt / official-receipt columns. A PR-13 probe verified:

1. **Sealed packet not faithful.** `build_packet` on a sealed revision
   recomputed the manifest from *live* data (project parties had changed
   → packet digest ≠ sealed digest) while still reporting `sealed: true`
   alongside both digests. The "final packet" shown was not the sealed one.
2. **Seal retry incoherent.** Re-sealing with a *different* destination
   silently returned the first submission as `duplicate` — a lost-response
   retry with altered parameters is indistinguishable from a true retry.
3. **Receipts rewritable.** Reviewer/official receipts could be overwritten
   by a second call with a different reference (no idempotency, no
   conflict refusal), destroying the original receipt evidence. The same
   official reference could also acknowledge two different submissions.
4. **Ordering hole.** An official receipt could be recorded *before
   dispatch* — delivery visible without anything having been sent.
5. **Unvalidated times.** `dispatched_at="2026-10-09"` (date-only) was
   stored raw, future timestamps accepted, and a garbage
   `received_at="not-a-date"` persisted verbatim.
6. **Dispatch destination drift.** Dispatching to a different destination
   than the sealed packet silently rewrote the submission's destination,
   diverging from the sealed manifest.
7. **Seal inputs unvalidated.** Sealing with no destination, and junk
   declared omissions (`["junk", {"item": "x"}]`), were accepted into the
   sealed manifest.
8. **Manifest missed an evaluated input.** The revision-level declaration
   assertion (PR-07) feeds check evaluation but was absent from the
   manifest, so the sealed digest did not bind it.

**Considered alternatives.**

1. *Keep recomputing the packet and label both digests.* Rejected: two
   digests for one "final packet" is precisely the ambiguity sealing
   exists to remove. For a sealed revision the packet *is* the stored
   manifest and stored check run; preview/recomputation belongs to
   unsealed revisions only. (Bonus: the sealed path stops writing a fresh
   check run on every preview.)
2. *Allow re-seal with new parameters as an update.* Rejected: sealed
   means immutable (successors carry corrections). A parameter-changing
   retry is a conflicting request, refused as
   `SUBMISSION_ALREADY_SEALED`; the identical retry stays the idempotent
   lost-response no-op the acceptance test needs.
3. *Track receipts as overwritable fields (status quo).* Rejected: a
   receipt reference is external evidence; overwriting it rewrites
   history exactly as custody receipts did (ADR 14). Terminal-with-replay
   mirrors that settlement.
4. *Require reviewer receipt before official receipt.* Rejected: the
   acceptance requires delivery visible *independently* of both receipts;
   sequencing the two receipts against each other would couple facts the
   PRD keeps separate. Only dispatch precedes both.
5. *Accept date-only dispatch/receipt times as dates.* Rejected: the
   tracking columns are instants (`*_at`); guessing midnight manufactures
   a time of day (PRD §04 types-and-time rule). Instants with offsets are
   required and normalised, as in PR-09/PR-10.

**Decision.**

- **Sealed-packet fidelity.** `build_packet` on a sealed revision returns
  the stored manifest, stored digest, stored omissions/advisory and the
  stored check run (`policy_current` recomputed at read). No fresh check
  run is created for a sealed preview.
- **Seal coherence.** Sealing requires a non-empty `destination` and
  validated declared omissions (list of `{item, reason}` non-empty
  strings, normalised). A retry whose destination/omissions differ from
  the sealed packet is refused (`SUBMISSION_ALREADY_SEALED`); an identical
  retry returns the one sealed submission with `duplicate: true`.
  Concurrency already collapses onto the `UNIQUE(revision_id)` backstop.
- **Manifest binds the declaration assertion.** `declaration_assertion`
  (from `cases.get_declaration_assertion`) joins the manifest so the
  sealed digest covers every evaluated input class. Stored manifests are
  untouched (read back as-is).
- **Terminal, idempotent receipts.** Reviewer and official receipts: a
  same-reference replay is a no-op returning `duplicate: true`; a
  different reference is `RECEIPT_ALREADY_RECORDED`. Receipt references
  are unique per kind across submissions (`DUPLICATE_RECEIPT_REF`), and
  recorder identity is stored (`reviewer_received_by_person`,
  `official_received_by_person` — additive migration, `schema_pr13.py`),
  answering "who supplied it" on the row itself.
- **Ordering and times.** Official receipt requires prior dispatch
  (`NOT_DISPATCHED`, as reviewer receipt already did); reviewer and
  official receipts remain mutually independent. `dispatched_at` /
  `received_at` when supplied must be offset-bearing instants, normalised
  to UTC and not in the future (`TIME_INCONSISTENT`). Dispatch destination,
  when supplied, must match the sealed destination
  (`DISPATCH_DESTINATION_MISMATCH`).

**Consequences / second-order impacts.**

- The lost-response acceptance is now exact: same-request retry → the one
  sealed submission; altered-request retry → a loud refusal instead of a
  silent no-op under a different destination. Concurrent seals still
  collapse to one row via the unique constraint.
- Reviewers and signers reading a sealed packet (build_packet, signing
  over stored manifest digest) always see the artefact that was sealed,
  even as project parties or reference data evolve afterwards.
- Receipt evidence becomes append-only in effect: the first recorded
  reference *is* the receipt, replays are free, and corrections would
  need a successor process rather than an overwrite.
- New seal inputs are stricter (destination + shaped omissions); every
  existing caller already supplies both, so the blast radius is nil in
  the suite and honest at the API boundary.

**Failure modes.** All new refusals are 422s with stable codes; the
sealed-packet read path performs no writes. Existing sealed submissions
read back byte-identical manifests (no migration of stored JSON).
