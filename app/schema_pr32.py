"""PR-32 operations schema (PRD 11 / §24, observable failure and recovery).

Additive only.  Five tables, each with one job:

* ``operations_contacts`` — the **staffed** escalation roster: a group, a named
  person or role, a channel and a contact reference, the staffed window and the
  last attestation with its test record.  A contact that has never been attested
  is shown as unattested rather than assumed to work.
* ``operations_fallbacks`` — one tested fallback instruction per dependency,
  with the drill record (performer, expected, observed, evidence, approver) and
  an expiry, so "maintain tested fallback instructions" is a date, not a claim.
* ``operations_dependency_state`` — an operator's recorded interruption of a
  dependency.  Probes decide health; this table records a declared outage that
  probes cannot see (a partner whose API answers but delivers nothing).
* ``operations_incidents`` — one row per alarm, carrying the severity, the
  affected checks, the fallback state at the time and the closure evidence.
* ``operations_alerts`` — one row per notified contact, with dispatch state and
  a separate acknowledgement.  Dispatch is never acknowledgement (PRD §19).
"""

PR32_SCHEMA = """
CREATE TABLE IF NOT EXISTS operations_contacts (
    id TEXT PRIMARY KEY,
    group_key TEXT NOT NULL,
    display_name TEXT NOT NULL,
    person_id TEXT,
    organisation_id TEXT,
    channel TEXT NOT NULL DEFAULT 'phone',
    contact_ref TEXT NOT NULL,
    staffed_from TEXT NOT NULL DEFAULT '00:00',
    staffed_to TEXT NOT NULL DEFAULT '23:59',
    days_json TEXT NOT NULL DEFAULT '[]',
    time_zone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    backup_contact_id TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    attested_at TEXT,
    attested_by_person TEXT,
    attestation_ref TEXT NOT NULL DEFAULT '',
    test_record_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_operations_contacts_group
    ON operations_contacts(group_key, status);

CREATE TABLE IF NOT EXISTS operations_fallbacks (
    dependency_key TEXT PRIMARY KEY,
    instruction TEXT NOT NULL,
    instruction_ref TEXT NOT NULL DEFAULT '',
    owner_group TEXT NOT NULL DEFAULT '',
    tested_at TEXT,
    tested_by_person TEXT,
    test_record_json TEXT NOT NULL DEFAULT '{}',
    outcome TEXT NOT NULL DEFAULT '',
    expires_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operations_dependency_state (
    dependency_key TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    incident_id TEXT,
    changed_at TEXT NOT NULL,
    changed_by_person TEXT
);

CREATE TABLE IF NOT EXISTS operations_incidents (
    id TEXT PRIMARY KEY,
    dependency_key TEXT NOT NULL,
    severity INTEGER NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    detected_at TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    opened_by_person TEXT NOT NULL,
    opened_by_org TEXT NOT NULL,
    checks_json TEXT NOT NULL DEFAULT '[]',
    fallback_state TEXT NOT NULL DEFAULT '',
    fallback_note TEXT NOT NULL DEFAULT '',
    alert_state TEXT NOT NULL DEFAULT '',
    closure_note TEXT NOT NULL DEFAULT '',
    closure_evidence_ref TEXT NOT NULL DEFAULT '',
    closed_at TEXT,
    closed_by_person TEXT,
    closed_by_org TEXT
);
CREATE INDEX IF NOT EXISTS idx_operations_incidents_open
    ON operations_incidents(status, opened_at);

CREATE TABLE IF NOT EXISTS operations_alerts (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL,
    dependency_key TEXT NOT NULL,
    group_key TEXT NOT NULL,
    contact_id TEXT,
    channel TEXT NOT NULL DEFAULT '',
    contact_ref TEXT NOT NULL DEFAULT '',
    required INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'queued',
    dispatch_ref TEXT NOT NULL DEFAULT '',
    failure_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    acknowledged_at TEXT,
    acknowledged_by_person TEXT,
    acknowledgement_ref TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_operations_alerts_incident
    ON operations_alerts(incident_id, status);
CREATE INDEX IF NOT EXISTS idx_operations_alerts_group
    ON operations_alerts(group_key, status);
"""

PR32_COLUMNS: dict = {}
