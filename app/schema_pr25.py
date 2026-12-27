"""PR-25 verifier handover schema (PRD 16, A08).

Additive only, same pattern as ``schema_pr24``: ``CREATE TABLE IF NOT
EXISTS`` plus the ADR 11 column-alter map.  Three durable facts are added:

* ``verifier_releases`` — a published verifier, pinned by the checksum of
  the kit it was published with.  The pin is written once and can never be
  re-pointed, so "checksum-pinned verifier release" is a stored property,
  not a documentation claim.
* ``archive_fixtures`` — a deliberately failed (or example) package kept
  for every supported archive format version, with the origin of the
  fixture recorded.  A self-produced fixture satisfies regression testing
  but not the PRD's "independently produced sample package".
* ``verifier_kits`` / ``verifier_kit_files`` — the handover kit itself:
  specification, pinned verifier sources, a signed example bundle with its
  sample trust policy, the failed fixtures and the self-check result.
"""

PR25_SCHEMA = """
-- ---------------------------------------------------------------------------
-- A verifier release is the published, checksum-pinned answer to "which
-- verifier do I keep for this archive profile?" (PRD 16, verifier handover).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS verifier_releases (
    id TEXT PRIMARY KEY,
    verifier_version TEXT NOT NULL,
    format_version TEXT NOT NULL,
    profiles_json TEXT NOT NULL DEFAULT '[]',
    spec_ref TEXT NOT NULL DEFAULT '',
    release_ref TEXT NOT NULL,
    artefact_digest TEXT NOT NULL DEFAULT '',
    pinned_at TEXT,
    published_at TEXT NOT NULL,
    published_by_person TEXT NOT NULL,
    published_by_org TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'supported'
        CHECK (status IN ('supported','retired')),
    supersedes_id TEXT REFERENCES verifier_releases(id),
    retired_at TEXT,
    attestation_ref TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    UNIQUE(verifier_version, format_version, artefact_digest)
);

CREATE INDEX IF NOT EXISTS idx_verifier_releases_format
    ON verifier_releases(format_version, status);

-- ---------------------------------------------------------------------------
-- Compatibility fixtures: one deliberately failed or example package per
-- supported archive format version.  ``origin`` records whether the fixture
-- was produced independently of this application; only an independent
-- fixture satisfies the PRD requirement, and the compatibility report says
-- so explicitly rather than inferring it.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS archive_fixtures (
    id TEXT PRIMARY KEY,
    format_version TEXT NOT NULL,
    profile TEXT NOT NULL,
    origin TEXT NOT NULL CHECK (origin IN ('INDEPENDENT','SELF')),
    producer_ref TEXT NOT NULL,
    package_id TEXT REFERENCES export_packages(id),
    content_digest TEXT NOT NULL,
    package_digest TEXT NOT NULL,
    expected_outcome TEXT NOT NULL,
    expected_reasons_json TEXT NOT NULL DEFAULT '[]',
    actual_outcome TEXT NOT NULL DEFAULT '',
    actual_reasons_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    recorded_at TEXT NOT NULL,
    recorded_by_person TEXT NOT NULL,
    UNIQUE(format_version, profile, content_digest, expected_outcome)
);

CREATE INDEX IF NOT EXISTS idx_archive_fixtures_format
    ON archive_fixtures(format_version, profile);

-- ---------------------------------------------------------------------------
-- The handover kit: files are retained so a kit can be re-downloaded and
-- re-checked after the vendor account is gone (PRD 16, PR-28).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS verifier_kits (
    id TEXT PRIMARY KEY,
    release_id TEXT NOT NULL REFERENCES verifier_releases(id),
    project_id TEXT REFERENCES projects(id),
    package_id TEXT REFERENCES export_packages(id),
    checksums_digest TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    self_check_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    created_by_person TEXT NOT NULL,
    created_by_org TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verifier_kit_files (
    kit_id TEXT NOT NULL REFERENCES verifier_kits(id),
    path TEXT NOT NULL,
    digest TEXT NOT NULL,
    length INTEGER NOT NULL DEFAULT 0,
    content BLOB NOT NULL,
    PRIMARY KEY (kit_id, path)
);
"""

PR25_COLUMNS: dict[str, dict[str, str]] = {}
