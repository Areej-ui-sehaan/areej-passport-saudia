"""Iteration 6 (PR-17..PR-23) relations for app.db.SCHEMA.

Kept beside the schema so app/db.py stays focused on the store/journal;
CREATE TABLE IF NOT EXISTS makes this safe for existing databases.
"""
ITER6_SCHEMA = """
-- ---------------------------------------------------------------------------
-- PR-4 iteration (Iteration 6): signed decision — protective holds and
-- escalation (PR-18/19), computed current status (PR-17), execution actuals
-- and immutable closeout reconciliation (PR-20/21), follow-up (PR-22) and
-- disputes (PR-23).  Decisions remain historical facts; reliance is derived.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS scope_epochs (
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    epoch INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (scope_type, scope_id)
);

CREATE TABLE IF NOT EXISTS holds (
    id TEXT PRIMARY KEY,
    batch_id TEXT REFERENCES batches(id),
    project_id TEXT REFERENCES projects(id),
    revision_id TEXT,
    scope_type TEXT NOT NULL CHECK (scope_type IN
        ('BATCH','PROJECT','POINT','EVENT_CLASS','PROGRAMME','AUTHORITY')),
    scope_id TEXT NOT NULL,
    original_scope_type TEXT NOT NULL,
    original_scope_id TEXT NOT NULL,
    corrected_scope_type TEXT,
    corrected_scope_id TEXT,
    programme_scope_id TEXT NOT NULL DEFAULT '',
    authority_scope_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'concern',
    source TEXT NOT NULL DEFAULT 'written',
    concern_text TEXT NOT NULL DEFAULT '',
    source_event_ref TEXT NOT NULL DEFAULT '',
    issuer_ref TEXT NOT NULL DEFAULT '',
    issuer_person_id TEXT,
    issuer_org_id TEXT,
    contact_ref TEXT NOT NULL DEFAULT '',
    contact_route TEXT NOT NULL DEFAULT '',
    occurred_at TEXT,
    effective_from TEXT,
    effective_to TEXT,
    confirmation_status TEXT NOT NULL DEFAULT 'unconfirmed',
    confirmation_ref TEXT NOT NULL DEFAULT '',
    confirmed_by_person TEXT,
    confirmed_by_org TEXT,
    confirmed_at TEXT,
    acknowledgement_status TEXT NOT NULL DEFAULT 'pending',
    acknowledged_by_person TEXT,
    acknowledged_by_org TEXT,
    acknowledged_at TEXT,
    acknowledgement_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'protective'
        CHECK (status IN ('protective','confirmed','released','cleared_mistaken')),
    scope_uncertain INTEGER NOT NULL DEFAULT 0,
    programme_flagged INTEGER NOT NULL DEFAULT 0,
    flags_json TEXT NOT NULL DEFAULT '[]',
    reported_by_person TEXT NOT NULL,
    reported_by_org TEXT NOT NULL,
    released_by_person TEXT,
    released_by_org TEXT,
    released_at TEXT,
    release_kind TEXT NOT NULL DEFAULT '',
    release_reason TEXT NOT NULL DEFAULT '',
    release_basis_ref TEXT NOT NULL DEFAULT '',
    linked_decision_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_holds_batch ON holds(batch_id, status);
CREATE INDEX IF NOT EXISTS idx_holds_scope ON holds(scope_type, scope_id, status);

CREATE TABLE IF NOT EXISTS hold_field_confirmations (
    id TEXT PRIMARY KEY,
    hold_id TEXT NOT NULL REFERENCES holds(id),
    confirmed_by_person TEXT,
    confirmed_by_org TEXT,
    recipient_ref TEXT NOT NULL DEFAULT '',
    observed_at TEXT NOT NULL,
    cessation_status TEXT NOT NULL CHECK (cessation_status IN
        ('ceased','not_ceased','unknown')),
    method TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS escalation_notices (
    id TEXT PRIMARY KEY,
    hold_id TEXT REFERENCES holds(id),
    batch_id TEXT REFERENCES batches(id),
    project_id TEXT REFERENCES projects(id),
    notice_type TEXT NOT NULL DEFAULT 'direct_contact',
    recipient_ref TEXT NOT NULL DEFAULT '',
    recipient_person_id TEXT,
    recipient_org_id TEXT,
    channel TEXT NOT NULL DEFAULT 'phone',
    required_recipient INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'queued',
    dispatch_status TEXT NOT NULL DEFAULT 'queued',
    delivery_status TEXT NOT NULL DEFAULT 'pending',
    acknowledgement_status TEXT NOT NULL DEFAULT 'pending',
    reconciliation_status TEXT NOT NULL DEFAULT 'pending',
    formal_notice_ref TEXT NOT NULL DEFAULT '',
    backup_ref TEXT NOT NULL DEFAULT '',
    backup_person_id TEXT,
    backup_org_id TEXT,
    backup_assigned_by TEXT,
    backup_assigned_at TEXT,
    acknowledged_by_person TEXT,
    acknowledged_by_org TEXT,
    acknowledged_at TEXT,
    acknowledgement_ref TEXT NOT NULL DEFAULT '',
    created_by_person TEXT NOT NULL,
    created_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS escalation_attempts (
    id TEXT PRIMARY KEY,
    notice_id TEXT NOT NULL REFERENCES escalation_notices(id),
    attempt_no INTEGER NOT NULL,
    channel TEXT NOT NULL,
    outcome TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    initiated_by_person TEXT,
    initiated_by_org TEXT,
    response_ref TEXT NOT NULL DEFAULT '',
    failure_reason TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS execution_reports (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    revision_id TEXT,
    project_id TEXT NOT NULL,
    correction_of_id TEXT,
    supersedes_id TEXT,
    route TEXT NOT NULL DEFAULT '',
    bucket TEXT NOT NULL CHECK (bucket IN
        ('NETWORK_MOVEMENT','OFF_SITE_ACCEPTED','OFF_SITE_DISPATCHED',
         'INTERNAL_USE','RETAINED_OBSERVED','DOCUMENTED_CHANGE','OTHER')),
    direction TEXT NOT NULL DEFAULT 'observation',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    quantity_raw TEXT NOT NULL DEFAULT '',
    quantity_litres TEXT NOT NULL,
    unit TEXT NOT NULL DEFAULT 'L',
    quantity_basis TEXT NOT NULL DEFAULT '',
    operator_ref TEXT NOT NULL DEFAULT '',
    operator_person_id TEXT,
    operator_org_id TEXT,
    receiving_point TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    deviations_text TEXT NOT NULL DEFAULT '',
    relied_decision_id TEXT,
    flags_json TEXT NOT NULL DEFAULT '[]',
    incident_review_status TEXT NOT NULL DEFAULT 'not_required',
    incident_review_ref TEXT NOT NULL DEFAULT '',
    incident_review_by_person TEXT,
    incident_review_at TEXT,
    reported_by_person TEXT NOT NULL,
    reported_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_execution_batch ON execution_reports(batch_id, started_at);

CREATE TABLE IF NOT EXISTS closeout_runs (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    revision_id TEXT,
    project_id TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('COMPLETE','BLOCKED','EXCEPTION_CLOSED')),
    counts_as_complete INTEGER NOT NULL DEFAULT 0,
    opening_litres TEXT,
    network_litres TEXT NOT NULL DEFAULT '0',
    internal_use_litres TEXT NOT NULL DEFAULT '0',
    off_site_accepted_litres TEXT NOT NULL DEFAULT '0',
    off_site_dispatched_litres TEXT NOT NULL DEFAULT '0',
    in_transit_litres TEXT NOT NULL DEFAULT '0',
    documented_changes_litres TEXT NOT NULL DEFAULT '0',
    returned_litres TEXT NOT NULL DEFAULT '0',
    rejected_litres TEXT NOT NULL DEFAULT '0',
    expected_retained_litres TEXT,
    retained_observed_litres TEXT,
    retained_litres TEXT,
    retained_inferred INTEGER NOT NULL DEFAULT 0,
    unexplained_litres TEXT,
    tolerance_litres TEXT,
    tolerance_basis_ref TEXT NOT NULL DEFAULT '',
    blockers_json TEXT NOT NULL DEFAULT '[]',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    buckets_json TEXT NOT NULL DEFAULT '{}',
    exception_procedure_ref TEXT NOT NULL DEFAULT '',
    exception_accepted_by_person TEXT,
    exception_accepted_by_org TEXT,
    exception_reason TEXT NOT NULL DEFAULT '',
    digest TEXT NOT NULL,
    created_by_person TEXT NOT NULL,
    created_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_closeout_batch ON closeout_runs(batch_id, created_at);

CREATE TABLE IF NOT EXISTS followup_definitions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    code TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    definition_ref TEXT NOT NULL DEFAULT '',
    window_days INTEGER,
    window_start TEXT,
    window_end TEXT,
    approved_by_person TEXT NOT NULL,
    approved_by_org TEXT NOT NULL,
    approved_at TEXT NOT NULL,
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(project_id, code)
);

CREATE TABLE IF NOT EXISTS followup_assignments (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    revision_id TEXT,
    project_id TEXT NOT NULL,
    definition_id TEXT NOT NULL REFERENCES followup_definitions(id),
    definition_ref TEXT NOT NULL DEFAULT '',
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    assignee_person_id TEXT,
    assignee_org_id TEXT,
    status TEXT NOT NULL DEFAULT 'assigned',
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS followup_outcomes (
    id TEXT PRIMARY KEY,
    assignment_id TEXT NOT NULL REFERENCES followup_assignments(id),
    correction_of_id TEXT,
    reported_by_person TEXT NOT NULL,
    reported_by_org TEXT NOT NULL,
    reported_at TEXT NOT NULL,
    coverage_text TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    outcome_code TEXT NOT NULL CHECK (outcome_code IN
        ('NO_IMPACT','IMPACT_OBSERVED','NO_EXPOSURE','UNKNOWN','NOT_APPLICABLE')),
    outcome_label TEXT NOT NULL,
    uncertainty_text TEXT NOT NULL DEFAULT '',
    competing_events TEXT NOT NULL DEFAULT '',
    reviewer_person_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS disputes (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    revision_id TEXT,
    project_id TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL DEFAULT '',
    challenger_person_id TEXT NOT NULL,
    challenger_org_id TEXT NOT NULL,
    counterstatement TEXT NOT NULL DEFAULT '',
    independent_reviewer_person_id TEXT,
    independent_reviewer_org_id TEXT,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','under_review','resolved','withdrawn')),
    outcome TEXT NOT NULL DEFAULT '',
    resolution_text TEXT NOT NULL DEFAULT '',
    resolved_by_person TEXT,
    resolved_by_org TEXT,
    resolved_at TEXT,
    reopened_closeout INTEGER NOT NULL DEFAULT 0,
    closeout_run_id TEXT,
    notifications_json TEXT NOT NULL DEFAULT '[]',
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_disputes_batch ON disputes(batch_id, status);

CREATE TABLE IF NOT EXISTS dispute_evidence (
    id TEXT PRIMARY KEY,
    dispute_id TEXT NOT NULL REFERENCES disputes(id),
    evidence_ref TEXT NOT NULL,
    evidence_kind TEXT NOT NULL DEFAULT 'reference',
    added_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS status_snapshots (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    revision_id TEXT,
    project_id TEXT NOT NULL,
    status TEXT NOT NULL,
    as_of TEXT NOT NULL,
    audit_head_seq INTEGER NOT NULL DEFAULT 0,
    status_json TEXT NOT NULL,
    digest TEXT NOT NULL,
    created_by_person TEXT NOT NULL,
    created_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""
