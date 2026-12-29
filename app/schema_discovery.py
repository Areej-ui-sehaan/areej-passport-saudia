"""G1 schema: the discovery record a gate may cite, and the evidence it carries.

PR-41 made a gate refuse a *partial* list of item names.  That is not yet the
thing the PRD asks for: "current holding entity, phase, operative instruments or
exemption basis, receiver mode and accepted reporting route" is a **record**, and
a gate should cite it rather than restate it.

``discovery_records`` is that record, versioned and scoped to a project: the
holding entity as an organisation, the phase, the basis as either a set of
operative instruments or one exemption (never both), the receiver mode, and the
accepted reporting route with the official channel that carries it.

``decision_release_gates.evidence_items_json`` is the second half: each gate item
may now name the artefact that proves it, so a signature says "this item, backed
by this record" rather than "these words were typed".
"""
from __future__ import annotations

DISCOVERY_SCHEMA = """
CREATE TABLE IF NOT EXISTS discovery_records (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    supersedes_id TEXT,
    superseded_by TEXT,
    holding_entity_org_id TEXT NOT NULL,
    holding_entity_name TEXT NOT NULL,
    phase TEXT NOT NULL,
    basis_kind TEXT NOT NULL
        CHECK (basis_kind IN ('INSTRUMENTS','EXEMPTION')),
    instrument_ids_json TEXT NOT NULL DEFAULT '[]',
    exemption_ref TEXT NOT NULL DEFAULT '',
    exemption_basis TEXT NOT NULL DEFAULT '',
    receiver_mode TEXT NOT NULL,
    reporting_route TEXT NOT NULL,
    reporting_route_channel_id TEXT NOT NULL,
    reporting_route_ref TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_discovery_records_project
    ON discovery_records(project_id, version);
"""

DISCOVERY_COLUMNS = {
    "decision_release_gates": {
        # Each gate item may name the artefact that proves it.  Empty for the
        # gates whose records are still item names, so nothing has to be
        # rewritten to add the column.
        "evidence_items_json": "TEXT NOT NULL DEFAULT '[]'",
    },
}
