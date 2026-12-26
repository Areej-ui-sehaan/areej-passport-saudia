"""SQLite store, schema (PRD 13/14 logical relations for the PR-1 slice),
append-only audit journal and idempotency store.

PR-1 owns identity + authority relations only.  Case/revision/signature
relations arrive in iterations 4-6; the audit journal shape (sequence,
previous_digest, payload_digest) is already the PRD 14 shape so those
iterations extend rather than replace it.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager

from .util import canonical_json, sha256_hex, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS organisations (
    id TEXT PRIMARY KEY,
    legal_name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    org_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_verification'
        CHECK (status IN ('pending_verification','verified','suspended')),
    verified_by TEXT, verified_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS persons (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    mfa_enrolled INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memberships (
    id TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES persons(id),
    organisation_id TEXT NOT NULL REFERENCES organisations(id),
    role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked','suspended')),
    revoked_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(person_id, organisation_id, role)
);
CREATE TABLE IF NOT EXISTS invitations (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    organisation_id TEXT NOT NULL REFERENCES organisations(id),
    email TEXT NOT NULL,
    role TEXT NOT NULL,
    invited_by TEXT NOT NULL REFERENCES persons(id),
    expires_at TEXT NOT NULL,
    accepted_at TEXT, accepted_person_id TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    person_id TEXT NOT NULL REFERENCES persons(id),
    acting_organisation_id TEXT NOT NULL REFERENCES organisations(id),
    mfa_verified INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grants (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL REFERENCES organisations(id),
    person_id TEXT NOT NULL REFERENCES persons(id),
    project_id TEXT,
    role TEXT NOT NULL,
    actions_json TEXT NOT NULL DEFAULT '[]',
    starts_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    issuer_person_id TEXT NOT NULL REFERENCES persons(id),
    delegation_ref TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    programme TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active')),
    created_by_org TEXT NOT NULL REFERENCES organisations(id),
    created_by_person TEXT NOT NULL REFERENCES persons(id),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_parties (
    project_id TEXT NOT NULL REFERENCES projects(id),
    party_role TEXT NOT NULL,
    organisation_id TEXT,
    person_id TEXT,
    legal_name_snapshot TEXT NOT NULL DEFAULT '',
    delegation_ref TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project_id, party_role)
);
CREATE TABLE IF NOT EXISTS authority_profiles (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    programme TEXT NOT NULL,
    facility_id TEXT NOT NULL,
    parcel_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL,
    created_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS authority_profile_versions (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES authority_profiles(id),
    version_no INTEGER NOT NULL,
    receiving_point TEXT NOT NULL,
    route TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    instrument_ref TEXT NOT NULL DEFAULT '',
    effective_from TEXT,
    effective_to TEXT,
    official_channel TEXT NOT NULL DEFAULT '',
    suspension_scope TEXT NOT NULL DEFAULT '',
    change_reason TEXT NOT NULL,
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(profile_id, version_no)
);
CREATE TABLE IF NOT EXISTS profile_assets (
    profile_id TEXT NOT NULL REFERENCES authority_profiles(id),
    facility_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    asset_type TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    UNIQUE(facility_id, asset_type, external_id)
);
CREATE TABLE IF NOT EXISTS instruments (
    id TEXT PRIMARY KEY,
    issuer_ref TEXT NOT NULL,
    instrument_type TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    holder_org_id TEXT,
    parcel_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    validity_mode TEXT NOT NULL DEFAULT 'unknown'
        CHECK (validity_mode IN ('fixed','continuing','unknown')),
    printed_valid_from TEXT,
    printed_valid_to TEXT,
    supersedes_id TEXT,
    instrument_status TEXT NOT NULL DEFAULT 'recorded'
        CHECK (instrument_status IN ('recorded','active','superseded','cancelled')),
    recorded_by TEXT NOT NULL,
    verified_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scope_findings (
    id TEXT PRIMARY KEY,
    profile_version_id TEXT NOT NULL REFERENCES authority_profile_versions(id),
    instrument_id TEXT REFERENCES instruments(id),
    phase TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL CHECK (decision IN
        ('satisfied','verified_inapplicable','prohibited','unresolved','mismatch')),
    basis_ref TEXT NOT NULL DEFAULT '',
    basis_kind TEXT NOT NULL DEFAULT 'source_text',
    obligation TEXT NOT NULL DEFAULT '',
    reviewer_person_id TEXT NOT NULL,
    reviewer_grant_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence_docs (
    id TEXT PRIMARY KEY,
    profile_version_id TEXT REFERENCES authority_profile_versions(id),
    kind TEXT NOT NULL,
    issuer_ref TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 0,
    verified_by TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS route_assessments (
    id TEXT PRIMARY KEY,
    profile_version_id TEXT NOT NULL REFERENCES authority_profile_versions(id),
    status TEXT NOT NULL,
    dimensions_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    evaluator_version TEXT NOT NULL,
    assessed_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    organisation_id TEXT,
    project_id TEXT,
    actor_person_id TEXT,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    previous_digest TEXT NOT NULL,
    digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS idempotency_keys (
    scope TEXT NOT NULL,
    idem_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status INTEGER NOT NULL,
    body_json TEXT NOT NULL,
    PRIMARY KEY (scope, idem_key)
);
"""


class Store:
    """One sqlite connection per operation; PR-1 is a single-node pilot
    store.  Mutations run inside explicit transactions so the journal
    row and the state change commit (or fail) together (PRD 09)."""

    def __init__(self, path: str = ":memory:"):
        self.path = path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    @contextmanager
    def tx(self):
        with self._lock:
            try:
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def q(self, sql, params=()):
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def q1(self, sql, params=()):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    # -- append-only audit journal (PRD 14: Event, outbox row shape) --
    def append_event(self, conn, *, organisation_id, project_id, actor_person_id,
                     action, entity_type, entity_id, payload) -> dict:
        last = conn.execute(
            "SELECT digest FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
        previous = last["digest"] if last else "GENESIS"
        recorded_at = now_iso()
        body = {
            "organisation_id": organisation_id, "project_id": project_id,
            "actor_person_id": actor_person_id, "action": action,
            "entity_type": entity_type, "entity_id": entity_id,
            "payload": payload, "recorded_at": recorded_at,
            "previous_digest": previous,
        }
        digest = sha256_hex(canonical_json(body))
        from .util import new_id
        event_id = new_id("EV")
        conn.execute(
            "INSERT INTO audit_events(event_id, organisation_id, project_id,"
            " actor_person_id, action, entity_type, entity_id, payload_json,"
            " recorded_at, previous_digest, digest)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (event_id, organisation_id, project_id, actor_person_id, action,
             entity_type, entity_id, json.dumps(payload, sort_keys=True),
             recorded_at, previous, digest))
        return {"event_id": event_id, "digest": digest, "recorded_at": recorded_at}

    def verify_chain(self) -> bool:
        prev = "GENESIS"
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM audit_events ORDER BY seq").fetchall()
        for r in rows:
            if r["previous_digest"] != prev:
                return False
            body = {
                "organisation_id": r["organisation_id"], "project_id": r["project_id"],
                "actor_person_id": r["actor_person_id"], "action": r["action"],
                "entity_type": r["entity_type"], "entity_id": r["entity_id"],
                "payload": json.loads(r["payload_json"]),
                "recorded_at": r["recorded_at"], "previous_digest": prev,
            }
            if sha256_hex(canonical_json(body)) != r["digest"]:
                return False
            prev = r["digest"]
        return True

    def events_for(self, entity_type, entity_id):
        return self.q(
            "SELECT * FROM audit_events WHERE entity_type=? AND entity_id=?"
            " ORDER BY seq", (entity_type, entity_id))
