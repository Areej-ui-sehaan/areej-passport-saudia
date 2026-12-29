"""PR-46 schema: G5's next-project record, and the commercial facts it observes.

G5's required record is "exact case counts by participation mode, measured
burden, price realised and the next project's new policy approval".  Three of
those four have no home in the domain yet:

* the **case counts** are read from the participation report (PR-40); nothing new
  is stored for them;
* **measured burden** has to be *measured*, per organisation, with waiting kept
  out of the effort figure — so a measurement is its own row, taken by a person,
  with the basis it rests on;
* **price realised** needs an agreed term before anything can be realised, so the
  commercial basis is a versioned row rather than a number in a report: a price
  agreed after delivery is not a price that was realised;
* the **next project and its policy** are named in that same basis, so the version
  the buyer signs says which project follows, under which approved policy, with
  which receiver.

This file adds those three tables; the fourth is the versioned record that cites
them and keeps, per item, what the observation saw.
"""

NEXT_PROJECT_SCHEMA = """
CREATE TABLE IF NOT EXISTS next_project_records (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  next_project_id TEXT,
  version INTEGER NOT NULL,
  supersedes_id TEXT,
  superseded_by TEXT,
  items_json TEXT NOT NULL,
  failing_items_json TEXT NOT NULL,
  nothing_checked_json TEXT NOT NULL,
  detail_json TEXT NOT NULL,
  complete INTEGER NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_next_project_records_project
  ON next_project_records(project_id, version);

CREATE TABLE IF NOT EXISTS burden_measurements (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  organisation_id TEXT NOT NULL,
  role TEXT NOT NULL,
  participation_mode TEXT NOT NULL,
  active_minutes INTEGER NOT NULL,
  waiting_minutes INTEGER NOT NULL DEFAULT 0,
  revisions INTEGER NOT NULL DEFAULT 1,
  basis_ref TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  measured_by_person TEXT NOT NULL,
  measured_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_burden_measurements_project
  ON burden_measurements(project_id, batch_id);

CREATE TABLE IF NOT EXISTS next_project_terms (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  next_project_id TEXT NOT NULL,
  policy_version_id TEXT NOT NULL,
  policy_key TEXT NOT NULL,
  receiver_mode TEXT NOT NULL,
  price_basis TEXT NOT NULL,
  price_amount_inr TEXT NOT NULL,
  price_basis_ref TEXT NOT NULL,
  baselines_json TEXT NOT NULL DEFAULT '[]',
  baseline_ref TEXT NOT NULL DEFAULT '',
  declared_by_person TEXT NOT NULL,
  supersedes_id TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_next_project_terms_project
  ON next_project_terms(project_id, created_at);
"""
