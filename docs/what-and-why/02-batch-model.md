# ADR 02 — Batch / revision / declaration / lineage model (PR-05/06/07/08)

**Context.** PR-05 issues server-generated batch + revision IDs and stores
project/system/tank/valve/point IDs, source, physical boundary, event purpose,
responsible person and prior lineage; a reused tank name on another site must
bind only inside the verified context (ambiguity blocks binding). PR-07 captures
declared additives with supplier/SDS/amount and a completeness assertion; an
unknown component stays visible and a restricted disclosure cannot satisfy a
required check the reviewer lacks access to. PR-08 links transfers/splits/merges
and tracks administrative revisions separately from physical material; splitting
reserves child volumes once and rejects a second child allocation exceeding the
parent remainder.

**Considered alternatives.**
1. *One flat `batches` row with mutable fields.* Rejected: violates PR-08
   ("administrative revisions separately from changed physical material") and the
   PRD write invariant "a signed event is corrected by a linked event".
2. *Separate `case` and `batch` entities.* Over-modelling for this slice; the
   passport *is* the batch. Chosen: `batches` (identity/opening) +
   `batch_revisions` (append-only, sealed) + `batch_assets` (verified-context
   IDs) + `batch_quantities` + `batch_declarations` + `batch_splits`.

**Decision.**
- `batches.id` opaque (`BAT-`); `batch_revisions.revision_no` allocated
  monotonically inside the batch by the server (UNIQUE(batch_id, revision_no) is
  the backstop against concurrent allocation).
- Asset IDs are stored per `revision_id` + `facility_id`; "resolve only inside
  the verified context" is enforced by the service layer: an asset external_id is
  looked up under the batch's project/facility, and an ambiguous (multi-site)
  match raises rather than binding. *(Refined by ADR 10 / PR-5: identity is
  facility-scoped (`resolve_asset`), so reuse at a pinned second facility
  binds; ambiguity blocks unpinned resolution.)*
- Declarations keep `status` (`unknown/declared/disclosed/restricted`) and a
  `restricted_ref`; the completeness check is explicit and never infers a passing
  default from an unknown additive. *(Hardened in PR-7/ADR 12: status coherence
  at capture, duplicate refusal, a revision-level `none`/`complete` assertion
  so an empty list cannot pass silently, and restricted access derived from
  actor grants server-side instead of a client-supplied flag.)*
- `batch_splits` reserves `allocated_litres` from the parent opening. The
  reservation runs inside `store.tx()` so it is atomic: total reserved must stay
  ≤ parent opening; a second allocation for the same child is rejected (reserved
  once); any allocation exceeding the remaining parent remainder is rejected
  before any row is written. *(Hardened in PR-8/ADR 13: allocation⇔child-opening
  coherence, single split-parent, cycle refusal over the union lineage graph,
  closed-batch refusal, and explicit reasoned `merge_batches` links.)*

**Consequences / second-order.**
- Sealed revisions are immutable (no UPDATE path), matching the PR-04 profile
  posture, so historical decisions survive corrections.
- Because split reservation fails closed, transport reconciliation (ADR 04) can
  trust that parent volume was never over-committed.
- Administrative vs material revisions are tagged at creation, so a typo fix
  (administrative) is distinguishable from a changed physical composition
  (material → new related batch) per the PRD material-change rule.
