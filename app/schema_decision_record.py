"""Decision-record schema: one row per required decision, and the release gates.

``decision_record_rows`` is the minimum production decision record.  It is a
table rather than a view because the row *is* the artefact a reviewer signs: the
legal entity, acting role, decision type, verified source, controlling clause,
physical scope, reporting basis, effective time, validity, open conditions,
receiver evidence mode, status reason and next reviewer, each recorded as a
value rather than inferred from whichever document happens to be newest.  A row
references either the case's current proposal or an explicitly applicable
standing determination, and the reference is stored, so "which proposal does this
believe?" is answerable years later.

``standing_determinations`` holds the standing basis a row may lean on instead of
a fresh proposal — scoped on the same dimensions as an instrument, with its own
window, so it cannot become a blanket permission by being cited often.

``decision_release_gates`` records gate evidence **by owner**: the gate, the
signer and the role they signed in, the items the gate demands, the evidence
reference, and when it was recorded.  ``decision_release_triggers`` records the
events that invalidate earlier gate evidence — a release change, a new state, a
materially different receiver — because "run A14–A21 before activating" is only
true if something can tell that the activation happened.
"""
from __future__ import annotations

DECISION_RECORD_SCHEMA = """
CREATE TABLE IF NOT EXISTS standing_determinations (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    obligation TEXT NOT NULL
        CHECK (obligation IN ('site','network','destination')),
    issuer_org_id TEXT NOT NULL,
    reference TEXT NOT NULL,
    clause_ref TEXT NOT NULL,
    decision_type TEXT NOT NULL,
    jurisdiction TEXT NOT NULL DEFAULT '',
    holder_org_id TEXT NOT NULL DEFAULT '',
    parcel_ref TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    receiver_evidence_mode TEXT NOT NULL DEFAULT '',
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_standing_determinations_project
    ON standing_determinations(project_id, obligation, valid_from);

CREATE TABLE IF NOT EXISTS decision_record_rows (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    obligation TEXT NOT NULL
        CHECK (obligation IN ('site','network','destination')),
    legal_entity_org_id TEXT NOT NULL,
    legal_entity_name TEXT NOT NULL,
    acting_role TEXT NOT NULL,
    decision_type TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_verified INTEGER NOT NULL DEFAULT 0,
    clause_ref TEXT NOT NULL,
    parcel_ref TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    reporting_basis TEXT NOT NULL DEFAULT '',
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    validity_state TEXT NOT NULL,
    conditions_json TEXT NOT NULL DEFAULT '[]',
    receiver_evidence_mode TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    status_reason TEXT NOT NULL,
    next_reviewer_role TEXT NOT NULL,
    proposal_revision_id TEXT,
    standing_determination_id TEXT,
    superseded_by TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decision_record_rows_batch
    ON decision_record_rows(batch_id, obligation, created_at);

CREATE TABLE IF NOT EXISTS decision_release_gates (
    id TEXT PRIMARY KEY,
    release_ref TEXT NOT NULL,
    gate TEXT NOT NULL,
    signer_person_id TEXT NOT NULL,
    signer_role TEXT NOT NULL,
    items_json TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    state TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decision_release_gates_release
    ON decision_release_gates(release_ref, gate, recorded_at);

CREATE TABLE IF NOT EXISTS decision_release_triggers (
    id TEXT PRIMARY KEY,
    release_ref TEXT NOT NULL,
    trigger TEXT NOT NULL,
    reason TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decision_release_triggers_release
    ON decision_release_triggers(release_ref, recorded_at);
"""
