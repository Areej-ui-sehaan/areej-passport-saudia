# ADR 13 — Lineage integrity: split coherence, cycles and merge links (PR-08)

**Status:** implemented in PR-8 (audit of the PR-2 lineage slice).

## Context — system map before changes

Lineage is a directed graph over batches, assembled from three edge types:

```
splits (batch_splits)          parent ──allocates volume──▶ child
related batch (PR-05 links)    prior ──material change──▶ new batch
revisions                      parent_revision ──▶ successor (same batch)

remaining_parent_volume(parent) = opening − Σ splits(parent)
```

PR-2 shipped `split_batch` with reserve-once + remainder enforcement
inside `store.tx()` (probe-verified sound, including the concurrency
test). The audit found the surrounding graph integrity missing:

1. **Child opening vs allocation unchecked.** A 50 kL child could be
   reserved 1 kL from a parent — inventing 49 kL of unreserved physical
   volume under a lineage link that claims the remainder is accounted.
2. **Self-splits accepted** (a batch splitting volume into itself,
   double-counting its own remainder arithmetic).
3. **One child, many parents.** The same child could be reserved in full
   by two different parents; `(parent, child)` uniqueness does not stop
   it. Its volume is then double-claimed.
4. **Cycles accepted** (A→B and B→A): remaining-volume arithmetic stays
   locally consistent while the lineage graph is meaningless.
5. **Closed batches could still split** (status `closed` was only checked
   by `add_revision`), and new consignments could be dispatched against
   any batch regardless of closure.
6. **Merges did not exist.** `lineage_merge` actions were granted to
   preparer/admin roles but no function used them; PR-08 requires merges
   to be linked. (The "no merge path" note in duplicate detection is a
   different, deliberate stance: *similar cases* are never auto-merged.
   A lineage merge is an explicit, reasoned act by a preparer.)
7. **Administrative-vs-material tracking is honor-system.** Revision
   `kind` is preparer-attested; `compare_revisions` shows diffs per area
   but did not flag the specific hazard: an `administrative` revision
   whose physical areas (quantity/assets/declarations) changed.

## Considered alternatives

1. *Merge by summing openings into the surviving batch.* Rejected: it
   rewrites recorded openings, breaks split reservations already made
   against the survivor (remainder can go negative), and violates the
   append-only principle every other correction path follows. A merge is
   a **link**, not a union of rows: openings and histories stay intact,
   the merged batch closes, and lineage surfaces the edge from both sides.
2. *Merge by minting a new combined batch.* Rejected for scope: it
   duplicates the related-batch mechanism and strands both sources'
   consignments/custody. Link-relations already express supersession
   (related) and consolidation (merge) distinctly.
3. *Enforce administrative revisions cannot touch physical fields.*
   Rejected: a transcription correction legitimately edits a quantity
   digit; intent is not structurally distinguishable. Instead the
   comparison surface flags `administrative_with_physical_change` for
   reviewers — visibility, not a false gate.
4. *Check split coherence outside the transaction (like the PR-2 dup
   check was inside, the rest outside).* Rejected: single-parent and
   cycle checks read the splits graph, so they belong inside `store.tx()`
   with the remainder reservation — otherwise two racing writers can both
   pass (the existing barrier test proves the tx funnel serialises;
   the checks must be inside it to benefit).

## Decision

- **`split_batch` hardening** (all graph checks inside the tx):
  `SPLIT_SELF`; child opening (when recorded) must equal the allocation
  (`SPLIT_ALLOCATION_MISMATCH`); a child may have only one split-parent
  (`CHILD_ALREADY_HAS_PARENT`); the child must not be an ancestor of the
  parent over the union lineage graph (splits + related links + merges)
  (`SPLIT_CYCLE`); closed parent or child refused (`BATCH_CLOSED`).
  Unknown-opening children remain allowed — the allocation is their first
  quantified claim.
- **`merge_batches`** (new `batch_merges` table, action
  `lineage_merge`): reason required; same project; merged batch merges
  away exactly once and closes (`status='closed'`, `closed_at` set) in
  the same transaction as the link + journal event; the survivor must
  not itself be merged-away; merging an ancestor into its descendant is
  a cycle (`MERGE_CYCLE`). Openings, splits and consignments of both
  batches are untouched. `batch_lineage` surfaces merge edges both ways.
- **`transport.create_consignment`** refuses closed batches
  (`BATCH_CLOSED`): a merged-away batch stops asserting new movements.
  Actuals are deliberately *not* guarded — reports may arrive after
  closure and must remain discoverable (PR-20 semantics).
- **`submissions.compare_revisions`** gains `physical_areas_changed`
  and `administrative_with_physical_change`, plus a
  `declaration_assertion` diff area — the review-time tracking PR-08
  asks for, without pretending intent is structural.

## Consequences and second-order effects

- Remaining-inventory arithmetic is unchanged for coherent graphs; the
  new refusals only reject graphs whose volumes were already meaningless.
- A merged-away batch becomes read-only through existing closed checks
  (`add_revision`, splits, consignments) while staying fully readable —
  history, custody and declarations remain linked and discoverable.
- Surviving-batch balances do **not** absorb the merged batch's volume
  automatically: reconciliation stays per-batch and honest about scope.
  Roll-up reporting, if ever required, must sum over merge edges
  explicitly rather than reading a mutated opening.
- The ancestry walk is O(lineage) per split/merge — trivial at pilot
  scale and bounded by a visited set; cycles in pre-existing data (only
  creatable before PR-8) terminate via the visited set and surface in
  lineage views rather than looping.
- Seeded/demo data contains no splits or merges, so no fixture migration
  is needed; all existing split tests already use equal opening/allocation.
