"""PR-50 schema: the executed acceptance suite (PRD §29).

§29 asks for an acceptance *suite*, run on the B-047 fixture and a second isolated
organisation in a clean environment, recording for each test the actor, starting
version, expected events, visible result and export verdict — and it says a pass
requires those last three to agree.

Three tables, one per thing that has to survive the run:

* `acceptance_runs` — one execution of the suite: the clean environment it ran in,
  the second organisation it was isolated from, when it started and finished, and
  what the aggregate verdict was.
* `acceptance_paths` — one row per A-test: the actor, the starting version, the
  events the PRD expects, the events the journal holds, the claim the path makes,
  which artefact dissented if any, and the verdict.
* `acceptance_artefacts` — the three artefacts of §29 kept separately, because they
  are three different kinds of evidence: the rendered result a person sees, the
  persisted event slice, and an independent export with its verification verdict.

The refs on `acceptance_paths` point at rows here, so `release_acceptance.record_test`
can be handed three refs that resolve to three *different* records rather than three
strings a caller typed.
"""

ACCEPTANCE_SUITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS acceptance_runs (
  id TEXT PRIMARY KEY,
  fixture TEXT NOT NULL,
  environment TEXT NOT NULL,
  second_org_id TEXT,
  second_project_id TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  paths_json TEXT NOT NULL,
  verdict TEXT NOT NULL,
  report_json TEXT NOT NULL,
  performed_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS acceptance_paths (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  test_id TEXT NOT NULL,
  prs TEXT NOT NULL,
  actor_person TEXT NOT NULL,
  starting_version TEXT NOT NULL,
  expected_events_json TEXT NOT NULL,
  observed_events_json TEXT NOT NULL,
  claim TEXT NOT NULL,
  visible_result_ref TEXT,
  events_ref TEXT,
  export_ref TEXT,
  export_verdict TEXT,
  dissenting_json TEXT NOT NULL,
  probes_json TEXT NOT NULL,
  notes_json TEXT NOT NULL DEFAULT '{}',
  verdict TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_acceptance_paths_run
  ON acceptance_paths(run_id, test_id);

CREATE TABLE IF NOT EXISTS acceptance_artefacts (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  test_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  digest TEXT NOT NULL,
  summary TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_acceptance_artefacts_run
  ON acceptance_artefacts(run_id, test_id, kind);
"""
