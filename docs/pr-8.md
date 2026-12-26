# PR 8 — Lineage audit (PR-08)

**Requirement IDs:** PR-08 · **Acceptance:** PRD §04 PR-08 row ("link
transfers, splits, merges, changed contents and remaining inventory; track
administrative revisions separately from changed physical material" —
"split the fictional batch; reserve the child volumes once; reject a
second child allocation exceeding the parent remainder") ·
**Delivery-plan iteration:** §12 Iteration 4 ("case identity") — audit pass
over the lineage slice first delivered in PR 2 ·
**Planning:** [`docs/what-and-why/02-batch-model.md`](what-and-why/02-batch-model.md)
(as amended), [`13-lineage-split-merge-integrity.md`](what-and-why/13-lineage-split-merge-integrity.md)

> Scope guard: PR-08 was nominally implemented in PR 2 (`split_batch`,
> `remaining_parent_volume`). This iteration audits that slice and adds the
> missing merge link. Transfers already link via transport consignments
> (PR-36) and changed contents via material revisions/related batches
> (PR-05); both are verified here, not rebuilt.

## What this PR builds

| Module | Responsibility |
| --- | --- |
| `app/cases.py` (extended) | Split graph-integrity inside the write transaction (self-split, closed batches, allocation⇔child-opening coherence, single split-parent, lineage cycles over splits+related+merge edges); new `merge_batches` (reasoned link, merged batch closes atomically, openings untouched); `batch_lineage` surfaces merge edges both ways |
| `app/schema_pr08.py` + `app/db.py` | `batch_merges` table (a batch merges away exactly once) |
| `app/transport.py` | Closed batches refuse new consignments (`BATCH_CLOSED`); actuals after closure deliberately unaffected |
| `app/submissions.py` | `compare_revisions` gains `physical_areas_changed`, `administrative_with_physical_change`, and a `declaration_assertion` diff area |
| `app/http_api.py` + `app/http_pr08.py` | `POST /v1/batches/{batch_id}/merge`; `/health` release → `pr-8` |
| `tests/test_pr08_lineage.py`, `tests/test_http_pr8.py` | 14 new tests (189 total), incl. a barrier-synchronised split race |

### Defects found by the audit (each covered by a failing-first test)

1. **Child opening vs allocation unchecked** — a 50 kL child could reserve
   1 kL from a parent, inventing unaccounted volume under a lineage link.
   Recorded child openings must now equal the allocation
   (`SPLIT_ALLOCATION_MISMATCH`); unknown-opening children may still be
   allocated (the allocation is their first quantified claim).
2. **Self-splits accepted** (`SPLIT_SELF`), double-counting the batch's own
   remainder arithmetic.
3. **One child, many parents** — `(parent, child)` uniqueness did not stop
   two parents reserving the same child in full
   (`CHILD_ALREADY_HAS_PARENT`, also race-tested concurrently).
4. **Lineage cycles accepted** (A→B and B→A splits both stored).
   Ancestor walks over the union graph (splits + related links + merges)
   now refuse (`SPLIT_CYCLE` / `MERGE_CYCLE`), visited-set bounded.
5. **Closed batches could split and dispatch** — closed status was checked
   only by `add_revision`. Splits and consignments now refuse closed
   batches; actuals (reports about the past) remain admissible after
   closure per PR-20 semantics.
6. **Merges did not exist** — the `lineage_merge` action was granted but
   unused. `merge_batches` links survivor←merged with a required reason,
   closes the merged batch in the same transaction, and surfaces in
   lineage from both sides. Deliberately distinct from duplicate
   detection, which still never merges similar cases automatically.
7. **Administrative-vs-material tracking was honor-system** — kind is
   attested, but comparison now flags `administrative_with_physical_change`
   when quantity/assets/declarations changed (a transcription fix may
   legitimately edit a physical field; reviewers now see it labelled).

### Behaviour highlights

- Reserve-once and remainder enforcement from PR-2 are unchanged (legacy
  codes preserved, including `CHILD_ALREADY_RESERVED` for exact
  re-reservation, which is checked ahead of the broader coherence rules).
- Remaining inventory (`remaining_parent_volume`, exposed per batch) is
  unchanged for coherent graphs; merges do not rewrite openings or
  remainders — roll-up, if ever needed, must sum over merge edges
  explicitly.
- The merged batch stays fully readable (history, custody, declarations)
  but asserts nothing new: no revisions, splits or consignments.

## Traceability

| Requirement | Implementation | Automated evidence |
| --- | --- | --- |
| Split fictional batch; reserve once; reject over-remainder | `cases.split_batch` | legacy `TestLineageSplits` incl. concurrency |
| Coherent splits (opening, single parent, acyclic, open) | inside-tx checks, ADR 13 | `TestSplitCoherence` incl. race injection |
| Link merges | `cases.merge_batches`, `batch_merges` | `TestMerge`, HTTP merge test |
| Link transfers / changed contents | consignments by batch; material revisions + related batches (PR-05) | transport suite; `TestMerge` cycle via related edges in walks |
| Remaining inventory | `remaining_parent_volume` on batch reads | legacy split tests, `TestSplitCoherence` |
| Administrative vs physical tracking | `compare_revisions` flags | `TestAdministrativeTracking`, legacy compare test |

Run the suite (189 tests, no dependencies):

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile app/*.py tests/*.py    # syntax gate (no linter is vendored)
```

Release marker: `/health` → `pr-8`.

## Known limitations of this slice (honest list)

- **Merge is a link, not a union:** surviving-batch balances do not absorb
  the merged batch's volume; per-batch reconciliation stays as recorded.
- **Ancestry walks are O(lineage)** per split/merge — fine at pilot scale;
  pre-existing cyclic graphs (only creatable before PR-8) terminate via
  the visited set and remain visible in lineage views.
- **Kind enforcement remains attestation + visibility**, not a structural
  gate, by design (transcription fixes legitimately touch physical fields).
- **Unknown-opening split children** are allowed by design; their opening
  record stays unknown even after allocation (no backfill mutation).
