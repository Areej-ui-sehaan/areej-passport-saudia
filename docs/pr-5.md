# PR 5 — Case identity audit (PR-05 verified-context binding)

**Requirement IDs:** PR-05 · **Acceptance:** PRD §04 PR-05 row ("reuse a tank
name on another site; a scan or typed ID resolves only inside the verified
context; ambiguity blocks binding"), §04 material-change rule, §04 duplicate
detection, §04 field-level contract (`draft.case_id`/`batch_id`/`revision`,
assets) ·
**Delivery-plan iteration:** §12 Iteration 4 ("case identity") — audit pass
over the PR-05 slice first delivered in PR 2 ·
**Planning:** [`docs/what-and-why/02-batch-model.md`](what-and-why/02-batch-model.md)
(as amended), [`10-case-identity-verified-context.md`](what-and-why/10-case-identity-verified-context.md)

> Scope guard: PR-05 was nominally implemented in PR 2 (`app/cases.py`). This
> iteration is an audit and gap-closure pass against the PRD wording, not a
> rebuild: PR-06 (quantities), PR-07 (declarations) and PR-08 (splits) are
> touched only where PR-05 identity/lineage surfacing required it. No new
> signing, policy, custody or transport behaviour is added.

## What this PR builds

| Module | Responsibility |
| --- | --- |
| `app/cases.py` (extended) | `resolve_asset` (scan/typed ID resolution inside a pinned facility context; unpinned multi-facility matches raise `AMBIGUOUS_ASSET_BINDING`); normalised, facility-mandatory `set_assets`; responsible-person resolution against verified membership (`RESPONSIBLE_PERSON_UNRESOLVED`); reason-required, source/boundary-inheriting `add_revision`; `create_related_batch` + `batch_lineage` (material change → linked new batch, predecessor retained); `duplicate_candidates` / `record_distinctness` / `list_distinctness_reviews` (warn + side-by-side, never merge) |
| `app/schema_pr05.py` + `app/db.py` | `batch_lineage_links`, `batch_distinctness_reviews` (CREATE TABLE IF NOT EXISTS, consistent with `schema_iter6.py`) |
| `app/http_api.py` + `app/http_pr05.py` | `POST /v1/projects/{project_id}/asset-resolution`, `POST /v1/batches/{batch_id}/related`, `GET /v1/batches/{batch_id}/lineage`, `GET|POST /v1/batches/{batch_id}/duplicates|distinctness`; `/health` release → `pr-5` |
| `tests/test_pr05_case_identity.py`, `tests/test_http_pr5.py` | 20 new tests (142 total); the legacy tank-reuse test in `test_cases.py` updated to the corrected semantics |

### Defects found by the audit (each now covered by a failing-first test)

1. **Missing facility silently dropped assets.** `set_assets` used
   `INSERT OR IGNORE`, so a `None` facility violated NOT NULL and the row
   vanished with a 200 response; a blank facility (`"  "`) was stored
   verbatim. Binding now requires a non-blank verified facility context
   (`MISSING_BASIS`) and inserts plainly inside the transaction.
2. **Whitespace/case variants bypassed ambiguity.** `" t-77 "` at another
   facility stored as a distinct asset. External IDs are now trimmed and
   matched case-insensitively; types are upper-cased; a duplicate inside
   one binding is refused (`DUPLICATE_ASSET_BINDING`).
3. **Reuse semantics were inverted.** The old rule blocked the same tank
   label at a second facility even with the facility pinned, while offering
   no resolution operation at all. Identity is facility-scoped
   (`facility, type, external_id`): reuse on another site binds inside its
   verified context, and ambiguity blocks only when resolution is attempted
   without pinning the facility (see ADR 10).
4. **Bogus responsible person accepted.** Any string was stored
   (`PER-NOBODY-404`, or a person with no membership). The named person must
   resolve to an active person with an active membership — client-supplied
   ownership is insufficient (field contract, `draft.case_id`).
5. **Successor revisions blanked source/boundary.** `add_revision`
   defaulted both to `""`. They now carry forward from the predecessor
   unless explicitly corrected, and every new revision requires a
   `change_reason` (material-change rule).
6. **"Prior lineage" was stored but not observable as such.** `get_batch`
   now returns `lineage` (revision parent chain, split parents/children,
   related-batch links), and a physical change mints a real related batch
   via `create_related_batch` instead of only being described in prose.
7. **Duplicate detection did not exist.** §04 requires a warning on reused
   external references / overlapping facility-asset-time, a side-by-side
   review, no automatic merging, and a logged distinctness basis — now
   implemented as above.

### Behaviour highlights

- **Verified context (PR-05):** `resolve_asset` with `facility_id` pinned
  returns candidates from that facility only; pinned elsewhere it resolves
  to nothing even if the label exists in the project. Unpinned resolution
  spanning multiple facilities raises `422 AMBIGUOUS_ASSET_BINDING` with
  `candidate_facilities`. Resolution is concealed (404) outside the project,
  like every other case read.
- **Stored fields:** project (batch), system/tank/valve/point/source asset
  IDs with alias (per revision, facility-scoped), source and physical
  boundary (per revision, carried forward), event purpose and responsible
  person (batch), prior lineage (revision `parent_revision_id` + splits +
  lineage links) — all read back in `TestStoredCaseFields`.
- **Material change:** transcription fix → reasoned new revision (kind
  `administrative`); physical change → `create_related_batch` with a
  required `reason`, new server IDs, a `batch_lineage_links` row and a
  `BATCH_RELATED_CREATED` journal event in the same transaction. The prior
  batch/revisions are untouched in either case.
- **Duplicates:** shared facility-scoped assets raise a warning
  (`POSSIBLE_DUPLICATE_SHARED_ASSET`, or `POSSIBLE_DUPLICATE_OVERLAP` when
  proposed quantity windows overlap; the same external reference reused at
  another facility raises `POSSIBLE_DUPLICATE_REUSED_REFERENCE`) carrying both summaries side by side;
  `auto_merge` is always `False` and no merge code path exists.
  `record_distinctness` requires a non-empty basis and logs person + org +
  basis durably.

## Traceability

| Requirement | Implementation | Automated evidence |
| --- | --- | --- |
| PR-05 server IDs + stored fields | `cases.create_batch` (+ `_mint_batch`) | `test_cases.TestCaseIdentity`, `TestStoredCaseFields` |
| Reuse tank name on another site | facility-scoped `set_assets` | `test_tank_name_reused_on_another_site_inside_verified_context` |
| Scan/typed ID resolves only in verified context | `cases.resolve_asset` | `test_typed_id_resolves_only_inside_the_verified_context`, HTTP resolution test |
| Ambiguity blocks binding/resolution | unpinned `resolve_asset`, mandatory facility in `set_assets` | `test_scan_without_verified_context_is_ambiguous_and_blocks`, `test_binding_requires_a_verified_facility_context` |
| Material change rule (§04) | `add_revision` (reason + inheritance), `create_related_batch` | `TestRevisionAndRelatedBatchLineage` |
| Duplicate detection (§04) | `duplicate_candidates`, `record_distinctness` | `TestDuplicateDetection`, HTTP distinctness test |
| Prior lineage | `batch_lineage`, `get_batch["lineage"]` | lineage tests incl. split parents/children |

Run the suite (142 tests, no dependencies):

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile app/*.py tests/*.py    # syntax gate (no linter is vendored)
```

Release marker: `/health` → `pr-5`.

## Known limitations of this slice (honest list)

- **Resolution registry is the project's own batch bindings.** Authority
  profile assets (`profile_assets`, PR-04) use their own type vocabulary
  (`SOURCE_TANK`, `RECEIVING_POINT`); unifying the two registries needs the
  semantic-equivalence mapping review the PRD field contract calls for, so
  resolution here covers assets actually bound to batches in the project.
- **Distinctness recording reuses the `batch_save` action** (preparer-side
  roles). A dedicated reviewer action belongs with a later role-matrix pass.
- **A related batch starts as a fresh draft** (opening/purpose/source/
  boundary carried or supplied; quantity, declarations and custody are not
  copied) — physical evidence must be re-declared for the new description,
  which is the point of the material-change rule.
- **Duplicate windows compare proposed quantity intervals only** where both
  batches recorded them; shared-asset warnings fire regardless.
