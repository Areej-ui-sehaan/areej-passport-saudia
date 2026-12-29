"""PR-48 schema: layer 2, the bounded planning-study advisory (R2-01…R2-04).

The PRD keeps three things in separate records — deterministic checks, expert
analysis and the authority's decision (§26) — and gives the research layer four
required capabilities.  Each gets its own table, and each table exists so that a
claim about the layer can be recomputed rather than believed:

* **R2-01, the reference** — a licensed, expert-approved, non-biological planning
  estimate with its scope, assumptions, limitations, reviewer, version, cost and
  source rights.  A study is versioned and superseded like every other record.
* **R2-02, the surrogate** — an evaluation that compares the fast approximation
  with the reference *and* a transparent baseline on partitioned rows, keeping the
  failed runs in the report rather than outside it.
* **R2-03, the uncertainty** — a calibration set with its population, level,
  sample count and residuals, from which the finite-sample conformal interval is
  computed.  A population that was never validated in the field cannot produce a
  real-world interval.
* **R2-04, the action** — an advisory: a disposition, an interval (or an explicit
  reason there is none), and `can_issue_authorization` hard-wired to false.

Around them: `research_layers` holds the deployment state of each layer (both start
disabled and are enabled independently), `layer_promotions` holds the signed review
packet §27 asks for, `advisory_disagreements` preserves a reviewer's view beside
the advisory, and `advisory_referrals` records an authority's instruction when what
is wanted is treatment and retest rather than a forecast.
"""

PLANNING_STUDY_SCHEMA = """
CREATE TABLE IF NOT EXISTS planning_studies (
  id TEXT PRIMARY KEY,
  study_ref TEXT NOT NULL,
  provider TEXT NOT NULL,
  reference_version TEXT NOT NULL,
  target TEXT NOT NULL,
  units TEXT NOT NULL,
  horizon_hours REAL NOT NULL,
  scope_json TEXT NOT NULL,
  assumptions_json TEXT NOT NULL,
  limitations_json TEXT NOT NULL,
  rights_json TEXT NOT NULL,
  derived_use TEXT NOT NULL,
  outcome_observable INTEGER NOT NULL,
  biological INTEGER NOT NULL,
  reviewer_person TEXT NOT NULL,
  author_person TEXT NOT NULL,
  reviewed_at TEXT NOT NULL,
  cost_inr TEXT,
  version INTEGER NOT NULL,
  supersedes_id TEXT,
  superseded_by TEXT,
  effective_from TEXT NOT NULL,
  effective_to TEXT,
  valid INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_planning_studies_ref
  ON planning_studies(study_ref, version);

CREATE TABLE IF NOT EXISTS surrogate_evaluations (
  id TEXT PRIMARY KEY,
  study_id TEXT NOT NULL,
  model_version TEXT NOT NULL,
  baseline_kind TEXT NOT NULL,
  tolerance_hours REAL NOT NULL,
  min_gain_pct REAL NOT NULL,
  rows_json TEXT NOT NULL,
  metrics_json TEXT NOT NULL,
  checks_json TEXT NOT NULL,
  verdict TEXT NOT NULL,
  evaluated_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_surrogate_evaluations_study
  ON surrogate_evaluations(study_id, model_version, evaluated_at);

CREATE TABLE IF NOT EXISTS calibration_sets (
  id TEXT PRIMARY KEY,
  study_id TEXT NOT NULL,
  model_version TEXT NOT NULL,
  population TEXT NOT NULL,
  level REAL NOT NULL,
  sample_count INTEGER NOT NULL,
  residuals_json TEXT NOT NULL,
  calibrated_at TEXT NOT NULL,
  stale_after_hours REAL NOT NULL,
  profile_revisions_json TEXT NOT NULL,
  field_validation_ref TEXT,
  field_validated INTEGER NOT NULL,
  checks_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calibration_sets_model
  ON calibration_sets(study_id, model_version, calibrated_at);

CREATE TABLE IF NOT EXISTS planning_advisories (
  id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL,
  study_id TEXT,
  model_version TEXT,
  mode TEXT NOT NULL,
  target TEXT,
  units TEXT,
  profile_revision TEXT,
  policy_revision TEXT,
  evidence_snapshot TEXT,
  predicted_hours REAL,
  interval_low REAL,
  interval_high REAL,
  deadline_at TEXT,
  disposition TEXT NOT NULL,
  reasons_json TEXT NOT NULL,
  can_issue_authorization INTEGER NOT NULL,
  detail_json TEXT NOT NULL,
  generated_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_planning_advisories_batch
  ON planning_advisories(batch_id, generated_at);

CREATE TABLE IF NOT EXISTS advisory_referrals (
  id TEXT PRIMARY KEY,
  advisory_id TEXT NOT NULL,
  instruction_ref TEXT NOT NULL,
  required_evidence_json TEXT NOT NULL,
  deadline_at TEXT,
  successor_review_id TEXT NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisory_referrals_advisory
  ON advisory_referrals(advisory_id, created_at);

CREATE TABLE IF NOT EXISTS research_layers (
  layer TEXT PRIMARY KEY,
  state TEXT NOT NULL,
  reason TEXT NOT NULL,
  packet_id TEXT,
  updated_by TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS layer_promotions (
  id TEXT PRIMARY KEY,
  layer TEXT NOT NULL,
  state TEXT NOT NULL,
  study_id TEXT NOT NULL,
  model_version TEXT NOT NULL,
  intended_use TEXT NOT NULL,
  training_population TEXT NOT NULL,
  calibration_population TEXT NOT NULL,
  coverage_json TEXT NOT NULL,
  interval_width_hours REAL NOT NULL,
  unsupported_rate REAL NOT NULL,
  worst_group TEXT NOT NULL,
  deviations_json TEXT NOT NULL,
  hashes_json TEXT NOT NULL,
  reviewer_person TEXT NOT NULL,
  reviewer_role TEXT NOT NULL,
  withdrawal_procedure TEXT NOT NULL,
  withdrawal_within_hours INTEGER NOT NULL,
  field_validation_ref TEXT,
  approved_by TEXT NOT NULL,
  approved_at TEXT NOT NULL,
  superseded_by TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_layer_promotions_layer
  ON layer_promotions(layer, approved_at);

CREATE TABLE IF NOT EXISTS advisory_disagreements (
  id TEXT PRIMARY KEY,
  advisory_id TEXT NOT NULL,
  model_version TEXT,
  reviewer_person TEXT NOT NULL,
  reviewer_reason TEXT NOT NULL,
  actual_decision TEXT NOT NULL,
  confirmed_rule_violation INTEGER NOT NULL,
  adjudication TEXT,
  adjudicated_by TEXT,
  adjudicated_at TEXT,
  used_for_training INTEGER NOT NULL,
  disabled_layer INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisory_disagreements_advisory
  ON advisory_disagreements(advisory_id, created_at);
"""
