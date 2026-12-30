"""PR-55 schema: the imported commissioning register (Delivery Plan §01).

§01 starts from the customer, not from us: *"The first customer should be able to
show an actual commissioning register and a returned handover file."*  A sheet that
is already in use is evidence in its own right, so the import has to keep it —
the file's digest, the cells exactly as sent, the row it became and the reason a
row was refused.

Two tables, and the split matters:

* ``register_imports`` — one row per *file accepted for this project and site*,
  carrying the digest of the bytes read, the site label the customer's sheet uses,
  how many rows arrived and how many became cases.  The content digest is the
  idempotency key for a *project* — not for a project and label, because the same
  file imported twice under two spellings of one site would duplicate every event.  A dry run is stored with its own state, so a rehearsal is visible and
  citable without pretending to be an import.
* ``register_rows`` — one row per data line of the sheet, with the raw cells
  preserved verbatim, the parsed attributes, the batch/revision it produced (or
  none), and the refusal reasons.  A refused row stays in the table: an importer
  that silently drops a line is indistinguishable from one that never saw it.

Nothing here signs, submits, approves or closes anything.  An imported row becomes
a *draft* case, because the sheet is a claim about the past and the product's draft
is where a claim can be examined.
"""

REGISTER_SCHEMA = """
CREATE TABLE IF NOT EXISTS register_imports (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id),
  source_name TEXT NOT NULL,
  site_label TEXT NOT NULL,
  content_digest TEXT NOT NULL,
  content_bytes INTEGER NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('DRY_RUN','IMPORTED','EMPTY')),
  rows_total INTEGER NOT NULL DEFAULT 0,
  rows_imported INTEGER NOT NULL DEFAULT 0,
  rows_refused INTEGER NOT NULL DEFAULT 0,
  rows_pending INTEGER NOT NULL DEFAULT 0,
  absent_columns_json TEXT NOT NULL DEFAULT '[]',
  unmapped_columns_json TEXT NOT NULL DEFAULT '[]',
  duplicate_refs_json TEXT NOT NULL DEFAULT '[]',
  imported_by_person TEXT NOT NULL,
  imported_by_org TEXT NOT NULL,
  created_at TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS register_rows (
  id TEXT PRIMARY KEY,
  import_id TEXT NOT NULL REFERENCES register_imports(id),
  line_no INTEGER NOT NULL,
  event_ref TEXT NOT NULL DEFAULT '',
  site TEXT NOT NULL DEFAULT '',
  phase TEXT NOT NULL DEFAULT '',
  route TEXT NOT NULL DEFAULT '',
  acceptor_party TEXT NOT NULL DEFAULT '',
  evidence_ref TEXT NOT NULL DEFAULT '',
  quantity_raw TEXT NOT NULL DEFAULT '',
  quantity_litres TEXT,
  outcome TEXT NOT NULL DEFAULT '',
  occurred_on TEXT NOT NULL DEFAULT '',
  event_purpose TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  boundary TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  responsible_person TEXT,
  raw_json TEXT NOT NULL,
  mapped_json TEXT NOT NULL DEFAULT '{}',
  state TEXT NOT NULL CHECK (state IN ('PENDING','IMPORTED','REFUSED','DRY_RUN')),
  errors_json TEXT NOT NULL DEFAULT '[]',
  batch_id TEXT,
  revision_id TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(import_id, line_no)
);

CREATE INDEX IF NOT EXISTS idx_register_rows_import
  ON register_rows(import_id, line_no);
CREATE INDEX IF NOT EXISTS idx_register_rows_batch ON register_rows(batch_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_register_imports_digest
  ON register_imports(project_id, content_digest)
  WHERE state = 'IMPORTED';
"""
