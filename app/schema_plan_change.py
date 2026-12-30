"""PR-57 schema: a change of plan as a first-class business outcome (§01).

§01's third sentence is the one this table exists for:

    Record a refusal or change of plan as a valid business outcome.

The refusal half was already a decision intent (PR-16/17).  The change-of-plan half
was prose: ``execution_reports.deviations_text`` is a sentence inside a factual
report, ``batch_revisions.change_reason`` explains a correction, and ``closeout_runs``
counts a ``DOCUMENTED_CHANGE`` litre bucket.  None of them says *what the plan was*,
*what it became*, *who decided it* and *whether the case can still be read as evidence
for the plan it was authorised under* — which is the PRD's own warning (§25): "Do not
label a mitigated case as evidence for the original proposal."

One table, one row per recorded change:

* the **planned side** is a frozen citation (``planned_json`` plus the flattened
  columns) of the sealed packet's plan — destination, route, receiving point,
  quantity, event purpose, evidence count and the packet digest it was read from.  A
  pointer would drift; a citation cannot;
* the **new side** holds only what the kind requires (``new_destination`` for a
  diversion, ``new_litres``/``new_raw`` for a quantity revision, ``new_on`` for a
  reschedule) and nothing else;
* the **decision** that authorised it is named (``decided_by_org``,
  ``decided_by_person``, ``decided_at``, ``authority_ref``) and *resolved* where the
  product can resolve it (``authority_status``, ``authority_decision_id``) — a
  reference that does not resolve is stored as unresolved, not as authority;
* what was known when is stored (``known_when``, ``earliest_activity_at``), computed
  from the case's own execution reports rather than taken on trust from the caller;
* ``plan_status`` and ``evidence_for_original_plan`` are the answer to §25's caution:
  a case whose plan was diverted, re-quantified or abandoned is not evidence for the
  plan it was sealed under.

A change never rewrites the sealed packet, never deletes its predecessor
(``supersedes_change_id``/``state``), and creates no decision, signature or
submission.  It is a valid outcome, not an error path: nothing here refuses, holds or
authorises anything.
"""

PLAN_CHANGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS plan_changes (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id),
  batch_id TEXT NOT NULL REFERENCES batches(id),
  revision_id TEXT NOT NULL,
  revision_no INTEGER NOT NULL,
  submission_id TEXT NOT NULL,
  manifest_digest TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN
    ('DIVERTED','RESCHEDULED','QUANTITY_REVISED','ABANDONED','REVERTED_TO_PLAN')),
  reason TEXT NOT NULL,
  planned_json TEXT NOT NULL DEFAULT '{}',
  planned_destination TEXT NOT NULL DEFAULT '',
  planned_route TEXT NOT NULL DEFAULT '',
  planned_receiving_point TEXT NOT NULL DEFAULT '',
  planned_litres TEXT,
  planned_on TEXT NOT NULL DEFAULT '',
  planned_on_source TEXT NOT NULL DEFAULT 'NOT_IN_PACKET',
  new_destination TEXT NOT NULL DEFAULT '',
  new_route TEXT NOT NULL DEFAULT '',
  new_receiving_point TEXT NOT NULL DEFAULT '',
  new_litres TEXT,
  new_raw TEXT NOT NULL DEFAULT '',
  new_unit TEXT NOT NULL DEFAULT '',
  new_on TEXT NOT NULL DEFAULT '',
  decided_by_org TEXT NOT NULL,
  decided_by_person TEXT,
  decided_at TEXT NOT NULL,
  authority_ref TEXT NOT NULL DEFAULT '',
  authority_status TEXT NOT NULL CHECK (authority_status IN
    ('NAMED_AND_FOUND','NAMED_NOT_FOUND','NONE_NAMED')),
  authority_decision_id TEXT,
  authority_kind TEXT NOT NULL DEFAULT '',
  known_when TEXT NOT NULL CHECK (known_when IN
    ('BEFORE_ACTIVITY','AFTER_ACTIVITY','NO_ACTIVITY_REPORTED')),
  earliest_activity_at TEXT,
  plan_status TEXT NOT NULL CHECK (plan_status IN
    ('AS_SEALED','CHANGED','ABANDONED')),
  evidence_for_original_plan INTEGER NOT NULL DEFAULT 1,
  change_digest TEXT NOT NULL,
  change_ref TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'EFFECTIVE' CHECK (state IN
    ('EFFECTIVE','SUPERSEDED')),
  supersedes_change_id TEXT,
  superseded_by_change_id TEXT,
  recorded_by_person TEXT NOT NULL,
  recorded_by_org TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE(batch_id, change_digest)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_plan_change_ref
  ON plan_changes(batch_id, change_ref) WHERE change_ref <> '';
CREATE INDEX IF NOT EXISTS idx_plan_change_batch
  ON plan_changes(batch_id, created_at);
CREATE INDEX IF NOT EXISTS idx_plan_change_project
  ON plan_changes(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_plan_change_effective
  ON plan_changes(batch_id, state);
"""
