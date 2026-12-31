"""PR-66 schema: the smallest sale, rebuilt from the client's redacted copies (§03).

§03's last instruction before scaling is to sell the smallest possible thing once and prove it
end to end:

> Rebuild one phase's trail from the client's redacted copies. Success criteria agreed in
> advance. Four deliverables. An outside reviewer identifies the revision, the receiving party
> and the quantity unaided.

The product already holds cases, offer arithmetic and an interview register; what it could not
hold is *the proof that a small sale actually happened in a way somebody else could check*.
This schema holds the pieces of that proof — and the client redacted them, so the copies are
what exists, not the originals.

* ``smallest_sales`` — one phase: its scope, the client, when the offer was agreed, when the
  phase started, and the opening quantity the offer declares. Criteria are judged against the
  start date, which is why it is a column and not a note.
* ``sale_criteria`` — the success criteria, each with ``satisfied_when`` and its ``agreed_on``;
  a criterion dated after the phase started is refused by the service (a description of the
  outcome is not a criterion).
* ``sale_deliverables`` — exactly four, one per kind, ``UNIQUE(phase_id, kind)`` in the table
  as well as in the service.
* ``client_copies`` — the redacted copies, each filed under the document reference it carries
  (two copies of *the same document* disagreeing is a conflict; two documents that both moved
  water are not), its revision, who received it, its direction — ``IN``, ``OUT``, ``NONE`` or
  ``OPENING`` for the quantity the signed offer declares — and **what was redacted and why**.
  The trail is rebuilt from these and nothing else.
* ``outside_reviews`` — what an outside reviewer read, unaided: the revision, the receiving
  party and the quantity, as they stated them, compared by the service against the copies.
* ``conflict_closures`` — two copies disagreeing are both kept; a disagreement is closed only
  by naming a *later* copy, never by editing either side.
"""
from __future__ import annotations

SMALLEST_SALE_SCHEMA = """
CREATE TABLE IF NOT EXISTS smallest_sales (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    label TEXT NOT NULL,
    scope TEXT NOT NULL,
    client_ref TEXT NOT NULL,
    agreed_on TEXT NOT NULL,
    started_on TEXT NOT NULL,
    opening_quantity_raw INTEGER NOT NULL DEFAULT 0,
    unit TEXT NOT NULL DEFAULT 'litres',
    stated_closing_quantity_raw INTEGER,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS smallest_sales_org
    ON smallest_sales(organisation_id, started_on);

CREATE TABLE IF NOT EXISTS sale_criteria (
    id TEXT PRIMARY KEY,
    phase_id TEXT NOT NULL REFERENCES smallest_sales(id),
    criterion_ref TEXT NOT NULL,
    statement TEXT NOT NULL,
    satisfied_when TEXT NOT NULL,
    agreed_on TEXT NOT NULL,
    agreed_with TEXT NOT NULL,
    basis_ref TEXT NOT NULL,
    met INTEGER,
    met_evidence_ref TEXT NOT NULL DEFAULT '',
    met_on TEXT NOT NULL DEFAULT '',
    recorded_at TEXT NOT NULL,
    UNIQUE(phase_id, criterion_ref)
);

CREATE TABLE IF NOT EXISTS sale_deliverables (
    id TEXT PRIMARY KEY,
    phase_id TEXT NOT NULL REFERENCES smallest_sales(id),
    deliverable_ref TEXT NOT NULL,
    kind TEXT NOT NULL
        CHECK (kind IN ('SIGNED_OFFER','MOVEMENT_RECORD',
                        'RECEIVING_RECORD','ACCEPTANCE_RECORD')),
    what TEXT NOT NULL,
    due_on TEXT NOT NULL DEFAULT '',
    delivered_on TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    recorded_at TEXT NOT NULL,
    UNIQUE(phase_id, deliverable_ref),
    UNIQUE(phase_id, kind)
);

CREATE TABLE IF NOT EXISTS client_copies (
    id TEXT PRIMARY KEY,
    phase_id TEXT NOT NULL REFERENCES smallest_sales(id),
    copy_ref TEXT NOT NULL,
    document_ref TEXT NOT NULL,
    doc_kind TEXT NOT NULL
        CHECK (doc_kind IN ('SIGNED_OFFER','MOVEMENT_RECORD','RECEIVING_RECORD',
                            'ACCEPTANCE_RECORD','OTHER')),
    revision_label TEXT NOT NULL,
    issued_by TEXT NOT NULL DEFAULT '',
    received_by TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT 'NONE'
        CHECK (direction IN ('IN','OUT','NONE','OPENING')),
    quantity_raw INTEGER,
    document_date TEXT NOT NULL,
    redacted INTEGER NOT NULL DEFAULT 0,
    redactions_json TEXT NOT NULL DEFAULT '[]',
    legible INTEGER NOT NULL DEFAULT 1,
    source_ref TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE(phase_id, copy_ref)
);

CREATE TABLE IF NOT EXISTS outside_reviews (
    id TEXT PRIMARY KEY,
    phase_id TEXT NOT NULL REFERENCES smallest_sales(id),
    reviewer_ref TEXT NOT NULL,
    reviewer_org_ref TEXT NOT NULL DEFAULT '',
    from_the_selling_organisation INTEGER NOT NULL DEFAULT 0,
    unaided INTEGER NOT NULL,
    revision_said TEXT NOT NULL DEFAULT '',
    receiving_party_said TEXT NOT NULL DEFAULT '',
    quantity_said TEXT NOT NULL DEFAULT '',
    basis_ref TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reviewed_on TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conflict_closures (
    id TEXT PRIMARY KEY,
    phase_id TEXT NOT NULL REFERENCES smallest_sales(id),
    conflict_key TEXT NOT NULL,
    later_copy_ref TEXT NOT NULL,
    basis_ref TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(phase_id, conflict_key)
);
"""
