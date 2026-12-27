"""PR-29 availability schema (PRD 11, reliability and usability).

Additive only, same pattern as ``schema_pr24``/``schema_pr25``:
``CREATE TABLE IF NOT EXISTS`` plus the ADR 11 column-alter map.  Nothing here
touches case state — the measurement is an observation *about* the system, so
it lives beside the case ledger and never rewrites it.

* ``reliability_windows`` — one declared measurement (profile, targets,
  verdict).  A window says what was claimed before any sample was taken, so a
  smaller rehearsal cannot be presented as the pilot profile after the fact.
* ``reliability_samples`` — one observed operation: kind, latency, outcome
  and, for a read, the committed sequence it was served at.  ``fresh`` is
  derived from ``served_seq``/``head_seq``, never from a client's claim.
* ``reliability_defects`` — defects found during the window.  A
  safety-relevant defect blocks release regardless of the percentages.
"""

PR29_SCHEMA = """
-- ---------------------------------------------------------------------------
-- A measurement window is opened before the load is applied and closed with a
-- computed report; the declared profile is frozen at open time.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS reliability_windows (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id),
    purpose TEXT NOT NULL DEFAULT 'MIXED_TEST',
    target_concurrency INTEGER NOT NULL,
    target_case_revisions INTEGER NOT NULL,
    write_ratio REAL NOT NULL,
    file_workers INTEGER NOT NULL DEFAULT 0,
    planned_minutes REAL NOT NULL,
    sample_cap INTEGER,
    min_samples INTEGER NOT NULL,
    pilot_profile INTEGER NOT NULL DEFAULT 0,
    corpus_ref TEXT NOT NULL DEFAULT '',
    profile_accepted_json TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
    verdict TEXT NOT NULL DEFAULT 'PENDING',
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    actual_minutes REAL,
    opened_by_person TEXT NOT NULL,
    opened_by_org TEXT NOT NULL,
    report_json TEXT,
    blocking_reasons_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_reliability_windows_project
    ON reliability_windows(project_id, status);

CREATE TABLE IF NOT EXISTS reliability_samples (
    id TEXT PRIMARY KEY,
    window_id TEXT NOT NULL REFERENCES reliability_windows(id),
    operation TEXT NOT NULL,
    operation_kind TEXT NOT NULL
        CHECK (operation_kind IN ('CORE_READ','CORE_WRITE')),
    session_ref TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('OK','ERROR','TIMEOUT')),
    error_code TEXT NOT NULL DEFAULT '',
    served_seq INTEGER,
    head_seq INTEGER,
    fresh INTEGER,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reliability_samples_window
    ON reliability_samples(window_id, operation_kind, fresh);

CREATE TABLE IF NOT EXISTS reliability_defects (
    id TEXT PRIMARY KEY,
    window_id TEXT NOT NULL REFERENCES reliability_windows(id),
    severity TEXT NOT NULL
        CHECK (severity IN ('SAFETY_RELEVANT','NON_SAFETY')),
    summary TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    recorded_at TEXT NOT NULL,
    recorded_by_person TEXT NOT NULL,
    recorded_by_org TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reliability_defects_window
    ON reliability_defects(window_id, severity);
"""

# ADR 11 additive columns: a database created before the acceptance record
# gains it on open, with no rewrite of the window rows.
PR29_COLUMNS = {
    "reliability_windows": {
        "profile_accepted_json": "TEXT NOT NULL DEFAULT ''",
    },
}
