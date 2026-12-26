# ADR 15 — Evidence quarantine, human review gate and decision flagging on correction (PR-10 audit)

**Context.** PR-10 (PRD §05) requires immutable source files carrying
issuer, report ID, issue time, amendment link, method as reported, result
text, qualifier, unit, reporting limit, analyst/organisation, review status
and provenance, with the original byte digest, media type, file length,
scan status and immutable version stored. Acceptance: *import a corrected
report, preserve both byte streams, show the differences, and flag a
previously signed decision for review before current reliance.* The §05
import-review rules add: quarantine uploads until scanned; a human verifies
extracted fields against the original before a rule uses them; a restricted
or quarantined original cannot silently disappear from the manifest. Every
evidence row must answer who supplied it, what it refers to, when it became
known, which version was used and whether it remains disputed.

ADR 03 built the slice (PR-2): versioned `evidence_files` with
digest-deduped re-import, `supersedes_id` correction links, a diff view,
scan-status handling, and PR-37 certificate attestation gating the mandatory
evidence test. A PR-10 probe verified these defects against the PRD:

1. **Quarantine/review bypass at import.** `scan_status="cleared"` and
   `review_status="accepted"` supplied by the importer were stored verbatim
   — the uploader self-certified scan and review.
2. **Digest forgery.** Supplying both `raw_content` and a bogus `raw_digest`
   stored the *supplied* digest (the computed one was discarded), so the
   registry's integrity anchor could assert bytes that were never received.
3. **Broken correction chain.** `supersedes_id` accepted a target from a
   different report (marking it `superseded`), forked corrections (two
   files superseding one version), and an explicit `immutable_version=0`.
4. **No usable-evidence gate.** `mandatory_evidence_test` ignored
   `review_status`: a *rejected* report — and even a *superseded* one —
   satisfied the mandatory test once cleared and attested. The corrected
   report therefore never displaced the old version's evidentiary force.
5. **Scan status reversible and post-seal mutable.** `cleared →
   quarantined` was allowed, and scan status could change on a sealed
   revision, retroactively flipping mandatory-test outcomes for a sealed
   packet. Attestations had the same post-seal hole.
6. **Future issue times** were accepted (2099).
7. **Decisions never actually flagged.** The acceptance behaviour existed
   only as `flagged_for_review`/`requires_decision_review` echoes on the
   import response and in the audit event. A decision verified against the
   superseded version kept `reliance_status='verified_external_authorisation'`
   after the correction landed — its row did not even carry a flag field.

**Considered alternatives.**

1. *Refuse imports that claim `cleared`/`accepted`.* Rejected in favour of
   the PR-07/PR-09 pattern: server-derived state wins and the stored value
   is visible in the response (`quarantined`/`pending`). Refusals would
   break clients that echo a scanner's verdict in the same call; forcing
   the start state makes the bypass impossible while keeping the contract
   forgiving. (Enum validation of supplied values is kept.)
2. *Gate the mandatory test on scan only (status quo), treat review as
   advisory.* Rejected: §05 import review is normative ("before a rule
   uses them"), and without the gate the correction acceptance fails —
   the old version remains rule-usable. The gate costs one existing
   fixture step (accept the review), the same trade PR-07 made.
3. *Computed flag only (derive `flagged` at read time by comparing decision
   timestamps with supersession events).* Rejected: a derived flag cannot
   downgrade a stored `reliance_status`, cannot be acknowledged through an
   explicit review step, and would silently un-flag if rows were edited.
   A stored two-state flag (`0` clear, `1` flagged-unacknowledged,
   `2` flagged-acknowledged) gives the reliance flow a definite protocol.
4. *Refuse `verify_decision` outright while flagged.* Rejected: verification
   by an independent officer *is* the review act the PRD wants ("flagged
   for review before current reliance"). Refusal with no clearing path
   deadlocks the decision; the two-step protocol (first verify surfaces
   the flag and withholds reliance, second verify — after reviewing the
   correction — clears it and restores reliance) makes the pause explicit
   in the audit trail.
5. *Flag by submission manifest linkage instead of revision.* The manifest
   inventory is built per-revision (`batch_revision_id`), so revision
   linkage and manifest linkage coincide; revision matching is the simpler
   correct rule. (A correction imported into a successor revision still
   flags decisions on the superseded file's revision, which is where the
   reliance was placed.)

**Decision.**

- **Import start state is server-forced.** Every new evidence file lands
  `scan_status='quarantined'`, `review_status='pending'` regardless of
  client-supplied values (still enum-validated). `recorded_by` already
  identifies the supplier; `created_at` is when it became known.
- **Human review is a transition.** New `set_review_status` (requires
  `evidence_verify`, sealed revisions refuse): `pending → in_review |
  accepted | rejected`, `in_review → accepted | rejected`,
  `rejected → in_review`, same-status idempotent; `accepted` is manually
  terminal and `superseded` is system-only (set exclusively by a correction
  import). Route `POST /v1/evidence-files/{id}/review-status`.
- **Usable-evidence gate.** `mandatory_evidence_test` now requires, in
  addition to the existing scan + official-reference checks:
  `review_status='accepted'` (blocker `EVIDENCE_NOT_REVIEWED`), with
  `superseded` reported distinctly (`EVIDENCE_SUPERSEDED`). A withdrawn or
  corrected-away report is preserved (`report_preserved` stays true) but
  can satisfy nothing.
- **Scan transitions are monotonic.** `quarantined ≤ scanned ≤ cleared`
  by rank; backward moves are `SCAN_STATUS_BACKWARD`, same-status is an
  idempotent no-op. Forward skips remain allowed (the verifier asserts the
  scan happened by clearing). Scan, review and attestation changes refuse
  sealed revisions (`REVISION_SEALED`); attesting a superseded file is
  refused (`EVIDENCE_SUPERSEDED`).
- **Bytes are authoritative.** The computed digest always wins; a supplied
  `raw_digest` that disagrees with received `raw_content` is
  `DIGEST_MISMATCH`. Digest-only imports (object-store pointers, ADR 03)
  accept an optional non-negative `file_length`. Explicit
  `immutable_version` must be ≥ 1; future `issue_time` is
  `TIME_INCONSISTENT` (the PR-09 rule).
- **Correction-chain integrity.** The superseded target must belong to the
  same issuer + report, must be visible to the importer (concealed 404
  otherwise), and may be superseded only once (`SUPERSEDES_MISMATCH`,
  `EVIDENCE_ALREADY_SUPERSEDED`); a byte-identical re-import carrying
  supersede intent is a version conflict, not a silent no-op.
- **Decisions are flagged on correction.** Additive columns
  `decisions.flagged_for_review` (0/1/2) and `flagged_evidence_json`
  (ADR 11 migration, `schema_pr10.py`). A superseding import, inside the
  same transaction, flags every decision recorded on the superseded
  file's revision: flag → 1, evidence ID appended, and a
  `verified_external_authorisation` reliance is downgraded to
  `flagged_for_review` immediately (current reliance stops before any new
  verification). Per-decision `DECISION_FLAGGED_FOR_REVIEW` audit events
  are appended; the import response gains `flagged_decision_ids` alongside
  the legacy `flagged_for_review` evidence list.
  `verify_decision` protocol: state 1 → verification recorded, flag →
  2, authorisation reliance withheld as `flagged_for_review`; state 2 →
  flag cleared, normal reliance computed. The recorder≠verifier rule is
  unchanged, so the confirming verify is always a second pair of eyes.
  `get_decision`/`list_decisions` expose `flagged_for_review` (bool) and
  `flagged_evidence_ids`.

**Consequences / second-order impacts.**

- The PR-10 acceptance flow is now end-to-end real: import v1 → seal/
  decide/verify → import corrected v2 superseding v1 → both versions and
  their diff preserved, v1 `superseded` and rule-unusable, the decision
  flagged and its reliance downgraded until an independent re-verify.
- Sealed packets stay internally consistent: post-seal scan/review/
  attestation changes were the remaining mutable inputs to a sealed
  revision's evidence posture (manifest snapshots were already immutable
  JSON); they now refuse like custody (PR-09) and declarations (PR-07).
- Importers that previously pre-cleared files now receive quarantined
  files; the demo/HTTP flows need the explicit scan + review calls — the
  honest sequence the PRD describes. One PR-2 domain fixture and one
  PR-2 HTTP test gain those steps; no assertions were weakened.
- `http_api.py` reaches ~997 lines with the one new route; the next router
  addition must extract a handler block (mixin seam already exists).
- Qualifier semantics (non-detect etc.) remain as-reported text: nothing
  converts an unreported value into a measured zero, and the mandatory
  test still judges provenance/scope, not results — by design (PR-37 owns
  scope; result interpretation is the reviewer's).

**Failure modes.** Cross-case supersede probes get the concealed 404 for
the target (access checked before linkage answers). All new refusals are
422s with stable codes; the decision-flag protocol never blocks recording
a decision, only its reliance claim.
