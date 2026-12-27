# ADR 04 — Transport reconciliation (PR-36)

**Context.** PR-36 must track dispatch, custody, destination proof, partial
acceptance, rejection and return, plus separately applicable waste documents,
**without double-counting**. Acceptance A17 (PRD §09): from a 12 kL opening,
route-1 delivers 4.5 kL; route-2 dispatches 7 kL, the destination accepts 6.8 kL
and returns 0.2 kL; final site balance = 4.5 + 6.8 + 0.7 = 12 kL (i.e. site
balance = 12,000 − 4,500 − 6,800 = **700 L**). A duplicate receipt adds nothing;
missing destination evidence leaves the trip open.

**Considered alternatives.**
1. *Net the consignment by (dispatched − returned).* Wrong: it would treat the
   0.2 kL return as the only adjustment and ignore that 6.8 kL left permanently,
   yielding the wrong site balance. The authoritative invariant is
   `site_balance = opening − Σ(accepted)` where `accepted` excludes returns.
2. *Allow mutable edits to a receipt.* Rejected: breaks the PRD write invariant
   "reverse by new entry rather than mutation" and enables double counting.

**Decision.**
- `consignments` carry `declared_litres`; `consignment_receipts` carry
  `accepted/returned/rejected` and a unique `(consignment_id, receipt_ref)` so a
  replayed slip is a no-op (or a conflict), never a second movement.
- `reconcile(batch_id)` computes:
  - `total_accepted = Σ accepted` over all receipts (accepted = permanently off-site),
  - `in_transit = Σ dispatched − Σ(accepted + returned)` across receipts,
  - `site_balance = opening − total_accepted` when `in_transit == 0` (reconciled);
    when `in_transit > 0` the trip is `open` and the call still reports the
    tentative site balance plus the open trips.
- Returns are *excluded* from `accepted` (they never left permanently), which is
  why the 0.2 kL return is already reflected in the 700 L site balance without a
  separate add-back.
- `waste_documents` are independent rows linked to a consignment so a hazardous-
  waste manifest is recorded separately from the movement (no double counting).

**Consequences / second-order.**
- Because the split-reservation invariant (ADR 02) is enforced, `opening` is
  always a known quantity here; an unknown opening yields `unknown_balance` rather
  than a false zero.
- Duplicate-receipt idempotency mirrors the HTTP `Idempotency-Key` guarantee, so a
  retried delivery integration cannot inflate the ledger.
- Open trips are surfaced explicitly, so a missing destination proof degrades
  gracefully (trip flagged, balance marked tentative) instead of silently closing.

**Extension (PR-36).** The identity above is unchanged and A17 still asserts it.
What PR-36 added is the *custody* the PRD's event table names: proposals that
reserve without moving, gate-out evidence (challan, custodian, destination),
receipts that are the receiver's own record, destination proofs as separate rows
that can arrive later, rejection dispositions, typed waste documents and a
custody ledger that names unresolved material as unexplained. See ADR 50
(`50-custody-is-a-place-not-an-absence.md`) and `docs/pr-36.md`.
