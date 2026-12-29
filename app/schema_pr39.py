"""PR-39 schema: incident clocks, log-retention obligations, DPDP provisions.

Four tables, all additive.  ``Store`` runs this block on every init with
``IF NOT EXISTS``, so an older database gains the tables on first open and no
data is touched (ADR 11's additive-migration rule).
"""
from __future__ import annotations

PR39_SCHEMA = """
-- One row per noticed incident.  ``clock_hours`` NULL means "immediate":
-- the due time is the noticed time, because the obligation is to communicate
-- at once rather than within a window.  The two kinds are deliberately
-- separate rows with separate dues, so closing one cannot close the other.
CREATE TABLE IF NOT EXISTS incident_clocks (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id),
    kind TEXT NOT NULL CHECK (kind IN ('cyber','environmental')),
    noticed_at TEXT NOT NULL,
    noticed_by_person TEXT NOT NULL,
    notice_channel TEXT NOT NULL DEFAULT '',
    clock_hours REAL,
    due_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','notified','closed')),
    provision_ref TEXT NOT NULL DEFAULT '',
    provision_state TEXT NOT NULL DEFAULT 'NOT_CHECKED',
    preserved_classes_json TEXT NOT NULL DEFAULT '[]',
    notification_ref TEXT NOT NULL DEFAULT '',
    notification_channel TEXT NOT NULL DEFAULT '',
    notified_at TEXT,
    closure_ref TEXT NOT NULL DEFAULT '',
    closed_at TEXT,
    closed_by_person TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_incident_clocks_status
    ON incident_clocks(status, due_at);
CREATE INDEX IF NOT EXISTS idx_incident_clocks_kind
    ON incident_clocks(kind, status);
CREATE INDEX IF NOT EXISTS idx_incident_clocks_project
    ON incident_clocks(project_id, status);

-- Which log class is kept for how long, and on what basis.  An incident
-- cites the classes it preserves, and a class with no declared obligation
-- cannot be preserved — an incident never invents a retention period.
CREATE TABLE IF NOT EXISTS log_retention_obligations (
    id TEXT PRIMARY KEY,
    log_class TEXT NOT NULL UNIQUE,
    days INTEGER NOT NULL CHECK (days > 0),
    basis_ref TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

-- DPDP commencement: a provision applies from the date it commences, not
-- before, and a version that supersedes another keeps both rows so the
-- record shows what was in force when a decision was taken.
CREATE TABLE IF NOT EXISTS data_protection_provisions (
    id TEXT PRIMARY KEY,
    provision_ref TEXT NOT NULL,
    title TEXT NOT NULL,
    commenced_on TEXT,
    version TEXT NOT NULL,
    basis_ref TEXT NOT NULL,
    supersedes_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dpdp_provisions_ref
    ON data_protection_provisions(provision_ref, version);
"""

PR39_COLUMNS = {
    "incident_clocks": {
        # Who owns the incident.  Before this column the listing had no owner,
        # so one organisation's incidents were visible to another's reader.
        "organisation_id": "TEXT",
        # A cyber incident is either *qualifying* (the six-hour duty applies),
        # not qualifying (and the reason is recorded), or still undetermined.
        # An unassessed incident can never be quietly closed as "not a duty".
        "qualification_state": "TEXT NOT NULL DEFAULT 'UNDETERMINED'",
        "qualification_basis_ref": "TEXT NOT NULL DEFAULT ''",
        # The retention versions that applied when the incident was raised, so a
        # later re-declaration cannot move a window that has already started.
        "preserved_versions_json": "TEXT NOT NULL DEFAULT '[]'",
        "closure_kind": "TEXT NOT NULL DEFAULT ''",
        # Which version of the provision was in force when the incident was
        # raised — a later commencement must not be read back onto the incident.
        "provision_version": "TEXT NOT NULL DEFAULT ''",
    },
}

PR39_SCHEMA += """
-- The assessment that makes an incident *qualifying* (A20's word).  One row per
-- incident: what was considered, who decided, and on what basis.
CREATE TABLE IF NOT EXISTS incident_qualifications (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incident_clocks(id),
    state TEXT NOT NULL CHECK (state IN ('QUALIFYING','NOT_QUALIFYING','UNDETERMINED')),
    criteria_json TEXT NOT NULL DEFAULT '[]',
    basis_ref TEXT NOT NULL DEFAULT '',
    assessed_by_person TEXT NOT NULL,
    assessed_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_incident_qualifications_incident
    ON incident_qualifications(incident_id, created_at);

-- Log retention is versioned, not overwritten: the same history discipline the
-- rest of the platform uses (ADR 33/34).  A version applies from effective_from,
-- and an incident keeps the version that applied to it.
CREATE TABLE IF NOT EXISTS log_retention_versions (
    id TEXT PRIMARY KEY,
    log_class TEXT NOT NULL,
    days INTEGER NOT NULL CHECK (days > 0),
    basis_ref TEXT NOT NULL,
    version INTEGER NOT NULL,
    organisation_id TEXT,
    effective_from TEXT NOT NULL,
    declared_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_retention_versions_class
    ON log_retention_versions(log_class, effective_from, version);

-- What an incident preserves, fixed at the moment it was raised: class, the
-- obligation version relied on, the period and the instant the window closes.
-- Preservation outlives the incident, so this is its own record rather than a
-- projection of the incident's status.
CREATE TABLE IF NOT EXISTS incident_preservation (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incident_clocks(id),
    log_class TEXT NOT NULL,
    days INTEGER NOT NULL,
    obligation_version_id TEXT NOT NULL DEFAULT '',
    obligation_version INTEGER NOT NULL DEFAULT 0,
    basis_ref TEXT NOT NULL DEFAULT '',
    effective_from TEXT,
    resolution TEXT NOT NULL DEFAULT '',
    until TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_incident_preservation_class
    ON incident_preservation(log_class, until);

-- A disposal attempt against a log class, kept whether it was refused or taken.
CREATE TABLE IF NOT EXISTS log_disposals (
    id TEXT PRIMARY KEY,
    log_class TEXT NOT NULL,
    basis_ref TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('REFUSED','TAKEN')),
    blocking_json TEXT NOT NULL DEFAULT '[]',
    organisation_id TEXT NOT NULL,
    attempted_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""
