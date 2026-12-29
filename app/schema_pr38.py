"""PR-38 schema: rotation-capable signing keys, device facts, refusal records.

PRD §10 asks the pilot to keep four artefact kinds distinct (native signed
evidence, provider proof, regulator-issued documents, party attestations) and to
produce a section-63 **support** inventory without claiming certification.  A19
adds three mechanics that the earlier model could not express:

* **key rotation** — ``signer_keys`` was ``UNIQUE(org_id, purpose)``, so an
  organisation could hold exactly one key of a purpose forever.  Re-exporting
  after a rotation was therefore either impossible or a re-signature with the
  same key.  The table is rebuilt without the constraint; "one *active* key" is
  enforced in code, and every retired key stays resolvable so old signatures keep
  their archived trust evidence;
* **refusals as records** — the recorder-cannot-be-issuer rule was enforced by an
  exception, which left no trace that an attempt was made.  ``artefact_refusals``
  keeps the attempt (who, which kind, which org they tried to name) so the
  inventory can show it;
* **source-device facts with a state** — a single free-text ``device_facts``
  column couldn't distinguish "unknown" from "not supplied" from "declared
  without a source", and the difference is the whole point of A19's last clause.
  Facts are stored as per-field states and are never inferred.
"""
from __future__ import annotations

PR38_COLUMNS = {
    "signed_artefacts": {
        # Per-field device facts: {field: {state, value, source, reason}}.
        # `device_facts` (the coarse label) is kept for compatibility and is
        # always derived from this document, never the other way round.
        "device_facts_json": "TEXT NOT NULL DEFAULT '{}'",
        "device_facts_source": "TEXT NOT NULL DEFAULT ''",
        # Who says the issuer is the issuer: the document's own metadata, the
        # provider, or the recorder's statement.
        "issuer_identity_source": "TEXT NOT NULL DEFAULT ''",
        "received_via": "TEXT NOT NULL DEFAULT ''",
        "received_at": "TEXT",
        "recorder_role": "TEXT NOT NULL DEFAULT ''",
        "order_ref": "TEXT NOT NULL DEFAULT ''",
        "order_issued_at": "TEXT",
    },
    "signer_keys": {
        "generation": "INTEGER NOT NULL DEFAULT 1",
        "rotated_from": "TEXT NOT NULL DEFAULT ''",
        "valid_to": "TEXT",
        "retired_at": "TEXT",
        "rotation_basis_ref": "TEXT NOT NULL DEFAULT ''",
    },
}

PR38_SCHEMA = """
CREATE TABLE IF NOT EXISTS key_rotations (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    retired_key_id TEXT NOT NULL,
    new_key_id TEXT NOT NULL,
    basis_ref TEXT NOT NULL,
    rotated_by_person TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artefact_refusals (
    id TEXT PRIMARY KEY,
    artefact_kind TEXT NOT NULL,
    attempted_issuer_org_id TEXT NOT NULL DEFAULT '',
    recorder_person_id TEXT NOT NULL,
    recorder_org_id TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    batch_revision_id TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""

#: `signer_keys` as it should have been written: one row per generation, no
#: organisation-wide uniqueness.  Applied to fresh and existing databases by the
#: rebuild below (SQLite cannot drop a table constraint in place).
PR38_SIGNER_KEYS_DDL = """
CREATE TABLE signer_keys_pr38 (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES organisations(id),
    person_id TEXT,
    purpose TEXT NOT NULL,
    secret TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
    created_at TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 1,
    rotated_from TEXT NOT NULL DEFAULT '',
    valid_to TEXT,
    retired_at TEXT,
    rotation_basis_ref TEXT NOT NULL DEFAULT ''
);
"""

#: Statements that carry every existing key across the rebuild unchanged.
PR38_SIGNER_KEYS_REBUILD = (
    PR38_SIGNER_KEYS_DDL
    + """
INSERT INTO signer_keys_pr38(id,org_id,person_id,purpose,secret,key_digest,
                             status,created_at)
    SELECT id,org_id,person_id,purpose,secret,key_digest,status,created_at
    FROM signer_keys;
DROP TABLE signer_keys;
ALTER TABLE signer_keys_pr38 RENAME TO signer_keys;
CREATE INDEX IF NOT EXISTS idx_signer_keys_org_purpose
    ON signer_keys(org_id, purpose, status);
"""
)
