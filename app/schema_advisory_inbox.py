"""PR-49 schema: layer 3, the reviewed aggregate advisory inbox (R3-01…R3-03).

PRD §28 asks the platform to receive information, not to produce it: *"Receive only
a reviewed aggregate advisory with an accountable source. The platform does not
interpret raw biological measurements, perform source attribution or automate plant
action."*  Six tables, one per claim that has to be recomputable:

* `advisory_sources` — who is allowed to send, about which site, which classes, under
  which agreement and approved reference.  An unregistered or revoked sender is not
  a source, whatever the message says.
* `advisory_notices` — the advisory itself with R3-01's eleven fields, its version,
  its **issued** and **available** times (both kept: a lead time computed from the
  wrong one is the whole failure A13 is about), its linkage to a correction or a
  duplicate, and its withdrawal.
* `advisory_routes` — dispatch, delivery, acknowledgement, resolution and the
  withdrawal/correction notifications (`kind`), so "one correction reaches every
  earlier recipient" is a set of rows rather than a promise.
* `advisory_links` — a reviewer's documented basis for connecting an advisory to a
  case, plus the separate contractor-sharing determination.  There is no column that
  says a project *caused* anything; temporal overlap is not in this table at all.
* `advisory_episodes` — R3-03's measurements per reviewed episode: both channels'
  first actionable timestamps, the lead time (which may be negative), the review
  state, actionability and the staff minutes the review actually cost.
* `inbox_promotions` — §28's promotion packet: operational ownership, named backups,
  duplicate policy, agreed duty hours, a direct fallback, a prospective comparison
  window and a maximum review burden.

The layer's own on/off state lives in `research_layers` beside layer 2's, because §31
requires that *"Layer 2 and Layer 3 remain disabled independently"* — one table makes
that a row comparison rather than a claim.
"""

ADVISORY_INBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS advisory_sources (
  id TEXT PRIMARY KEY,
  source_org TEXT NOT NULL,
  source_name TEXT NOT NULL,
  issuer_person TEXT NOT NULL,
  issuer_role TEXT NOT NULL,
  site_ref TEXT NOT NULL,
  advisory_classes_json TEXT NOT NULL,
  agreement_ref TEXT NOT NULL,
  approved_reference TEXT NOT NULL,
  status TEXT NOT NULL,
  revoked_reason TEXT,
  recorded_by TEXT NOT NULL,
  recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisory_sources_site
  ON advisory_sources(site_ref, status);

CREATE TABLE IF NOT EXISTS advisory_notices (
  id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  advisory_ref TEXT NOT NULL,
  version INTEGER NOT NULL,
  advisory_class TEXT NOT NULL,
  site_ref TEXT NOT NULL,
  issued_at TEXT NOT NULL,
  available_at TEXT NOT NULL,
  received_at TEXT NOT NULL,
  review_status TEXT NOT NULL,
  reviewed_by TEXT,
  reviewed_at TEXT,
  limitations_json TEXT NOT NULL,
  summary TEXT NOT NULL,
  approved_reference TEXT NOT NULL,
  status TEXT NOT NULL,
  correction_of_id TEXT,
  corrected_by_id TEXT,
  duplicate_of_id TEXT,
  duplicate_replays INTEGER NOT NULL DEFAULT 0,
  withdrawal_reason TEXT,
  withdrawn_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisory_notices_ref
  ON advisory_notices(source_id, advisory_ref, version);

CREATE TABLE IF NOT EXISTS advisory_routes (
  id TEXT PRIMARY KEY,
  notice_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  duty_contact_id TEXT NOT NULL,
  duty_group TEXT NOT NULL,
  dispatched_at TEXT NOT NULL,
  delivered_at TEXT,
  acknowledged_at TEXT,
  acknowledged_by TEXT,
  resolved_at TEXT,
  resolution TEXT,
  repeat_count INTEGER NOT NULL DEFAULT 0,
  repeat_of_id TEXT,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisory_routes_notice
  ON advisory_routes(notice_id, dispatched_at);

CREATE TABLE IF NOT EXISTS advisory_links (
  id TEXT PRIMARY KEY,
  notice_id TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  basis TEXT NOT NULL,
  role TEXT NOT NULL,
  linked_by TEXT NOT NULL,
  linked_at TEXT NOT NULL,
  contractor_visible INTEGER NOT NULL,
  sharing_ref TEXT
);
CREATE INDEX IF NOT EXISTS idx_advisory_links_notice
  ON advisory_links(notice_id, batch_id);

CREATE TABLE IF NOT EXISTS advisory_episodes (
  id TEXT PRIMARY KEY,
  notice_id TEXT,
  batch_id TEXT,
  existing_channel_at TEXT,
  new_channel_at TEXT,
  lead_time_hours REAL,
  review_state TEXT NOT NULL,
  action_required INTEGER,
  acknowledged_at TEXT,
  first_response_at TEXT,
  review_minutes REAL NOT NULL DEFAULT 0,
  duplicate_minutes REAL NOT NULL DEFAULT 0,
  correction_minutes REAL NOT NULL DEFAULT 0,
  on_call_minutes REAL NOT NULL DEFAULT 0,
  reassignment_minutes REAL NOT NULL DEFAULT 0,
  staffed_period TEXT NOT NULL,
  reviewed_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisory_episodes_notice
  ON advisory_episodes(notice_id, created_at);

CREATE TABLE IF NOT EXISTS inbox_promotions (
  id TEXT PRIMARY KEY,
  state TEXT NOT NULL,
  site_ref TEXT NOT NULL,
  operational_owner_person TEXT NOT NULL,
  backups_json TEXT NOT NULL,
  duplicate_policy TEXT NOT NULL,
  duty_hours TEXT NOT NULL,
  direct_fallback TEXT NOT NULL,
  comparison_window_days INTEGER NOT NULL,
  max_review_burden_minutes INTEGER NOT NULL,
  reviewer_person TEXT NOT NULL,
  reviewer_role TEXT NOT NULL,
  withdrawal_procedure TEXT NOT NULL,
  withdrawal_within_hours INTEGER NOT NULL,
  approved_by TEXT NOT NULL,
  approved_at TEXT NOT NULL,
  superseded_by TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inbox_promotions_state
  ON inbox_promotions(state, approved_at);
"""
