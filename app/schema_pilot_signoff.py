"""PR-52 schema: the pilot baseline, its local decisions and their approval (PRD §31).

§31 treats the PRD as a *proposed* baseline and asks for the opposite of a
certificate: each local decision recorded with an accountable owner, evidence, an
effective date, the requirements it affects and the test that will change it; the
six decision owners, their required artefacts and the default that stays in force
until they sign; and a baseline that is updated — and re-signed — when a role, a
reporting route, a policy, a retention obligation or an external dependency
changes.

Three tables, one per thing that has to survive the meeting:

* ``pilot_decisions`` — one row per local decision, with the six fields §31 names,
  the state it is in (accepted, superseded, withdrawn) and who recorded it.  A
  decision is never edited: it is superseded, so a reader can see what changed.
* ``pilot_baselines`` — the baseline versions.  A baseline update names its
  triggers, the requirements it touches, the areas that must sign again and the
  tests that will be re-run; the row is what makes "update the baseline" a fact
  rather than a sentence.
* ``pilot_approvals`` — an approval recorded only after every blocking area has a
  live decision over present evidence, with the participation mode it was given
  under (two-party or reconstruction only).

Nothing here can approve a pilot because the document exists: an approval needs
the decisions, and a unilateral record says so in the row itself.
"""

PILOT_SIGNOFF_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_baselines (
  id TEXT PRIMARY KEY,
  version_no INTEGER NOT NULL,
  reason TEXT NOT NULL,
  triggers_json TEXT NOT NULL,
  affected_requirements_json TEXT NOT NULL,
  affected_areas_json TEXT NOT NULL,
  tests_to_rerun_json TEXT NOT NULL,
  supersedes_id TEXT,
  recorded_by_person TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  note TEXT
);

CREATE TABLE IF NOT EXISTS pilot_decisions (
  id TEXT PRIMARY KEY,
  area TEXT NOT NULL,
  decision TEXT NOT NULL,
  state TEXT NOT NULL,
  owner_person TEXT NOT NULL,
  owner_org TEXT,
  owner_role TEXT NOT NULL,
  evidence_json TEXT NOT NULL,
  effective_from TEXT NOT NULL,
  requirement_ids_json TEXT NOT NULL,
  changes_when TEXT NOT NULL,
  note TEXT,
  recorded_by_person TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  superseded_by TEXT,
  superseded_at TEXT,
  withdrawn_reason TEXT
);

CREATE TABLE IF NOT EXISTS pilot_approvals (
  id TEXT PRIMARY KEY,
  release_ref TEXT NOT NULL,
  approvers_json TEXT NOT NULL,
  areas_json TEXT NOT NULL,
  participation_mode TEXT NOT NULL,
  independent_adoption INTEGER NOT NULL,
  summary TEXT NOT NULL,
  recorded_by_person TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  note TEXT
);

CREATE INDEX IF NOT EXISTS pilot_decisions_area ON pilot_decisions(area, state);
CREATE INDEX IF NOT EXISTS pilot_baselines_version ON pilot_baselines(version_no);
"""
