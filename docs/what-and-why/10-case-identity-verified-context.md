# ADR 10 — Facility-scoped asset identity and verified-context resolution (PR-05)

**Context.** PR-05 acceptance: "Reuse a tank name on another site. A scan or
typed ID resolves only inside the verified context. Ambiguity blocks
binding." PR 2 implemented a stricter rule — the same (type, external_id)
under a different facility in the same project was refused outright — which
inverts the first sentence: with the facility pinned there is nothing
ambiguous left to resolve. The PR-05 audit (docs/pr-5.md) found that rule
also sat on three defects: `INSERT OR IGNORE` silently dropped bindings
with a missing facility, whitespace/case variants minted distinct assets,
and no resolution operation existed for scan/typed-ID entry at all.

**Considered alternatives.**

1. *Keep the PR-2 block-any-cross-facility-reuse rule.* Rejected: it makes
   the acceptance example ("reuse a tank name on another site") fail
   precisely when the site is known, and pushes preparers to invent labels.
2. *Allow unpinned resolution to guess the first match.* Rejected: a scan
   that silently picks a facility is exactly the mis-binding PR-05 exists
   to prevent.
3. *Facility-scoped identity + pinned resolution (chosen).* Asset identity
   is the tuple (project, facility, type, normalised external_id). Binding
   always pins the facility (the verified context). Resolution without a
   pinned facility succeeds only when every project match sits in one
   facility; spanning facilities is ambiguity and blocks.

**Decision.**

- `set_assets` requires a non-blank `facility_id` (`MISSING_BASIS`
  otherwise) — no verified context, no binding. IDs are trimmed and matched
  case-insensitively; duplicates within one binding are refused
  (`DUPLICATE_ASSET_BINDING`) instead of silently de-duplicated.
- `resolve_asset` is the scan/typed-ID entry point: pinned → candidates
  from that facility only; unpinned + multi-facility → 
  `422 AMBIGUOUS_ASSET_BINDING` with `candidate_facilities`; concealed 404
  outside the project.
- The responsible person named on a case must resolve to an active person
  with an active membership (`RESPONSIBLE_PERSON_UNRESOLVED`) — the
  field-contract rule that client-supplied ownership is insufficient.
- A physical change mints a related batch (`create_related_batch`,
  `batch_lineage_links`) rather than mutating history; a transcription fix
  is a reasoned successor revision inheriting source/boundary. Prior
  lineage (revision parents, splits, related links) is surfaced by
  `batch_lineage` and on `get_batch`.
- Duplicate detection warns with a side-by-side view and logs a
  distinctness basis; there is deliberately no merge operation.

**Consequences / second-order.**

- Supersedes the asset bullet of ADR 02 (docs/pr-2.md's PR-05 highlight and
  `TestCaseIdentity.test_tank_name_reuse_on_another_facility_blocks_binding`
  were updated accordingly). Downstream code consumed only the
  `AMBIGUOUS_ASSET_BINDING` code, which still exists on the unpinned path.
- The same external label at two facilities is now two assets; anything
  joining on bare `external_id` would be wrong — queries must carry the
  facility (duplicate detection does).
- Resolution covers assets bound to batches in the project. Unifying with
  the authority-profile asset registry (`profile_assets`) still needs the
  semantic-equivalence mapping review noted in the PRD field contract.
