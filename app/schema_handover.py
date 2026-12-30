"""PR-56 schema: the returned handover file (Delivery Plan §01).

§01 asks the first customer to show two buyer-side artefacts: *an actual
commissioning register* (PR-55) and *a returned handover file*.  The second is the
harder one, because it arrives from the other side of the transaction and speaks
about a packet we sent.

Two tables:

* ``handover_returns`` — one row per returned file filed against a submission, with
  the digest of the bytes read, the bytes themselves, what the file says it answers
  (``packet_digest_claimed``) beside what the sealed packet actually is
  (``packet_digest_actual``), the issuer and signatory, the outcome the file claims,
  and a snapshot of what the product's own records said at the moment of filing
  (``record_snapshot_json``, ``agrees``, ``differences_json``).
* ``handover_return_items`` — one row per line of a returned manifest, with the
  reviewer's disposition and whether that line matched an artefact in the sealed
  inventory.  A line naming something the packet never contained is kept and
  refused, not dropped.

Nothing here is a decision.  There is no column for "the packet is authorised" and no
statement in this schema that a returned file can make one: PR-13's rule is that
dispatch, reviewer receipt and official filing are separate facts and none implies
another, and a returned file is evidence about the first two.
"""

HANDOVER_SCHEMA = """
CREATE TABLE IF NOT EXISTS handover_returns (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id),
  submission_id TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  revision_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN
    ('RETURNED_MANIFEST','COVERING_LETTER','ACKNOWLEDGEMENT')),
  source_name TEXT NOT NULL,
  media_type TEXT NOT NULL DEFAULT 'text/plain',
  content_digest TEXT NOT NULL,
  content_bytes INTEGER NOT NULL,
  content_blob BLOB,
  packet_digest_claimed TEXT,
  packet_digest_actual TEXT NOT NULL,
  packet_verified INTEGER NOT NULL DEFAULT 0,
  unverified_reason TEXT NOT NULL DEFAULT '',
  issuer_org_id TEXT NOT NULL,
  issuer_ref TEXT NOT NULL DEFAULT '',
  signatory_ref TEXT NOT NULL DEFAULT '',
  issued_on TEXT NOT NULL DEFAULT '',
  claimed_outcome TEXT NOT NULL,
  agrees INTEGER NOT NULL DEFAULT 0,
  unmapped_json TEXT NOT NULL DEFAULT '[]',
  record_snapshot_json TEXT NOT NULL DEFAULT '{}',
  differences_json TEXT NOT NULL DEFAULT '[]',
  receipt_ref TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'FILED' CHECK (state IN ('FILED')),
  recorded_by_person TEXT NOT NULL,
  recorded_by_org TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE(submission_id, content_digest)
);

CREATE TABLE IF NOT EXISTS handover_return_items (
  id TEXT PRIMARY KEY,
  return_id TEXT NOT NULL REFERENCES handover_returns(id),
  line_no INTEGER NOT NULL,
  artefact_ref TEXT NOT NULL,
  disposition TEXT NOT NULL,
  file_disposition TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL CHECK (state IN ('MATCHED','REFUSED')),
  errors_json TEXT NOT NULL DEFAULT '[]',
  raw_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  UNIQUE(return_id, line_no)
);

CREATE INDEX IF NOT EXISTS idx_handover_returns_submission
  ON handover_returns(submission_id, created_at);
CREATE INDEX IF NOT EXISTS idx_handover_returns_project
  ON handover_returns(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_handover_items_return
  ON handover_return_items(return_id, line_no);
"""
