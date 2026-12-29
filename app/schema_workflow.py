"""PR-43 schema: G2's core workflow record and the artefacts it cites.

G2's required record is "A14–A18 results, field mappings, effective-date tests
and double-entry reconciliation".  Those are four different kinds of thing, so
they get four tables and one record that cites them:

* `acceptance_results` — one row per acceptance run (A14…A18), with the checks
  that were executed and what they found.
* `field_mapping_sets` — a versioned declaration of source field → canonical
  field, with the coverage the declaration actually achieves.
* `effective_date_tests` — boundary tests computed against the case's own
  instruments and reporting windows, not a written claim about dates.
* `reconciliation_runs` — the two sides of the double entry and the identity
  that makes them equal.
* `workflow_records` — the versioned record a G2 signature cites, with one entry
  per gate item pointing at the artefact above.
"""

WORKFLOW_SCHEMA = """
CREATE TABLE IF NOT EXISTS field_mapping_sets (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  supersedes_id TEXT,
  superseded_by TEXT,
  source_system TEXT NOT NULL,
  purpose TEXT NOT NULL,
  entries_json TEXT NOT NULL,
  coverage_json TEXT NOT NULL,
  complete INTEGER NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_field_mapping_sets_project
  ON field_mapping_sets(project_id, version);

CREATE TABLE IF NOT EXISTS acceptance_results (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  batch_id TEXT,
  acceptance TEXT NOT NULL,
  row_ref TEXT NOT NULL,
  subject TEXT NOT NULL,
  verdict TEXT NOT NULL,
  checks_json TEXT NOT NULL,
  checked INTEGER NOT NULL,
  failed_json TEXT NOT NULL,
  inputs_digest TEXT NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_acceptance_results_project
  ON acceptance_results(project_id, acceptance, created_at);

CREATE TABLE IF NOT EXISTS effective_date_tests (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  tests_json TEXT NOT NULL,
  verdict TEXT NOT NULL,
  checked INTEGER NOT NULL,
  failed_json TEXT NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reconciliation_runs (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  batch_id TEXT,
  left_json TEXT NOT NULL,
  right_json TEXT NOT NULL,
  left_total TEXT NOT NULL,
  right_total TEXT NOT NULL,
  difference TEXT NOT NULL,
  balanced INTEGER NOT NULL,
  identities_json TEXT NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_records (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  batch_id TEXT,
  version INTEGER NOT NULL,
  supersedes_id TEXT,
  superseded_by TEXT,
  items_json TEXT NOT NULL,
  failing_items_json TEXT NOT NULL,
  nothing_checked_json TEXT NOT NULL,
  complete INTEGER NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workflow_records_project
  ON workflow_records(project_id, version);
"""
