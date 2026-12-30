"""PR-63 schema: the counted case (Delivery Plan §03).

§03 fixes the unit before it sizes anything:

> Use a **case** for one physically defined batch and its linked reviews through
> accountable closeout. One commissioning package may generate several cases.

The case already exists in this product — a batch, its revisions, its reviews and its
closeout. What did not exist is the record that says *this case is the unit we count*, with
the rules that decide when two batches are one case and when a case is counted exactly
once. That is this table.

The once-only rule is a **partial unique index** on the active counts, so it holds at the
storage layer and not only in a check: a caller that skipped the service still cannot write
a second active count for one case. ``withdrawn_at`` keeps a withdrawn count visible instead
of deleting it — the register's history is the point — and because the index covers only
active rows, a case that was counted in error can be counted again once the wrong row is
withdrawn. ``basis_ref`` is the agreed unit the count rests on.
"""
from __future__ import annotations

COUNTING_SCHEMA = """
CREATE TABLE IF NOT EXISTS case_counts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT NOT NULL REFERENCES batches(id),
    package_ref TEXT NOT NULL DEFAULT '',
    basis_ref TEXT NOT NULL,
    unit TEXT NOT NULL,
    outcome_at_count TEXT NOT NULL DEFAULT '',
    route_decisions_json TEXT NOT NULL DEFAULT '[]',
    separate_physical_batch INTEGER NOT NULL DEFAULT 0,
    lineage_note TEXT NOT NULL DEFAULT '',
    counted_by TEXT NOT NULL,
    counted_at TEXT NOT NULL,
    withdrawn_at TEXT,
    withdrawn_by TEXT,
    withdrawal_basis_ref TEXT NOT NULL DEFAULT '',
    withdrawal_reason TEXT NOT NULL DEFAULT ''
);
-- At most one ACTIVE count per case. A withdrawn row stays as history and does not hold
-- the case, which is how a count recorded in error is corrected without a delete.
CREATE UNIQUE INDEX IF NOT EXISTS case_counts_one_active
    ON case_counts(batch_id) WHERE withdrawn_at IS NULL;
CREATE INDEX IF NOT EXISTS case_counts_project
    ON case_counts(project_id, counted_at);
"""
