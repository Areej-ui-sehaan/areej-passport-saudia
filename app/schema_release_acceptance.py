"""PR-47 schema: the release acceptance record, its test records and its waivers.

PRD §31 asks for a record that is *signed by both organisations*, not asserted in
a meeting:

    Record build identifier, policy version, supported jurisdiction, named
    approvers, test artefacts, known limitations, date, fallback plan and next
    review.  Both organisations receive the same signed release summary.

Three tables carry it, and the split is deliberate:

* `acceptance_tests` — one row per PRD acceptance test per release: who ran it,
  what they expected, what they saw, and the three artefacts that must agree
  before it counts as a pass (§29: "the visible result, persisted events and
  independent export agree.  A screenshot alone is insufficient test evidence").
  A failed row is never edited: a retest is a new row pointing at it, so an
  incomplete or failed test stays visible (§31).

* `acceptance_waivers` — §31 allows a waiver only for a *noncritical* item with a
  compensating control, an accountable owner and an expiry, and forbids it
  outright for false authority, lost holds and uncontained disclosure.  A waiver
  is therefore a row with a class, not a line of minutes.

* `acceptance_records` — versioned and superseded like every other record here.
  It stores the nine §31 fields, the summary it produced, and the checks that
  produced it, so a later reader can see what the record examined.
"""

RELEASE_ACCEPTANCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS acceptance_tests (
  id TEXT PRIMARY KEY,
  release_ref TEXT NOT NULL,
  test_id TEXT NOT NULL,
  capability TEXT NOT NULL,
  failure_class TEXT NOT NULL,
  fixture TEXT,
  starting_version TEXT,
  visible_result_ref TEXT,
  events_ref TEXT,
  export_ref TEXT,
  expected_outcome TEXT NOT NULL,
  observed_outcome TEXT NOT NULL,
  result TEXT NOT NULL,
  defect TEXT,
  retest_of TEXT,
  performer_person TEXT NOT NULL,
  performed_at TEXT NOT NULL,
  approved_by_person TEXT,
  approved_at TEXT,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_acceptance_tests_release
  ON acceptance_tests(release_ref, test_id, performed_at);

CREATE TABLE IF NOT EXISTS acceptance_waivers (
  id TEXT PRIMARY KEY,
  release_ref TEXT NOT NULL,
  test_id TEXT NOT NULL,
  failure_class TEXT NOT NULL,
  noncritical_reason TEXT NOT NULL,
  compensating_control TEXT NOT NULL,
  accountable_person TEXT NOT NULL,
  accountable_role TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  granted_by TEXT NOT NULL,
  granted_at TEXT NOT NULL,
  withdrawn_at TEXT,
  withdrawn_reason TEXT,
  withdrawn_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_acceptance_waivers_release
  ON acceptance_waivers(release_ref, test_id, granted_at);

CREATE TABLE IF NOT EXISTS acceptance_records (
  id TEXT PRIMARY KEY,
  release_ref TEXT NOT NULL,
  version INTEGER NOT NULL,
  supersedes_id TEXT,
  superseded_by TEXT,
  build_identifier TEXT NOT NULL,
  policy_version_id TEXT NOT NULL,
  jurisdiction TEXT NOT NULL,
  approvers_json TEXT NOT NULL,
  test_artefacts_json TEXT NOT NULL,
  known_limitations_json TEXT NOT NULL,
  fallback_plan TEXT NOT NULL,
  next_review_at TEXT NOT NULL,
  accepted_at TEXT NOT NULL,
  detail_json TEXT NOT NULL,
  complete INTEGER NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_acceptance_records_release
  ON acceptance_records(release_ref, version);
"""
