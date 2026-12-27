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

PR39_COLUMNS: dict = {}
