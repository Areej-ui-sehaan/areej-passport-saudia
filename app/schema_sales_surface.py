"""PR-73 schema: the briefing a buyer is shown (§04's sales surface).

Everything before this PR was built so that a surface had nothing to inflate: the register cites,
the replay measures, the claim points. This schema records the one artefact a buyer actually reads.

* ``briefings`` — the alternative it is about, the **claim** it presents, the replay that claim
  stands on, who it was issued to, the day, and ``content_json``: the eight sections exactly as they
  were rendered, with a ``digest`` over them. The surface is a **snapshot**, not a view: what the
  buyer was shown stays what they were shown, even after a claim is withdrawn or another
  alternative is recorded. Reading it re-hashes the stored content and says whether it still
  matches.
* There is no column for a price, a discount, a score, a rank, a forecast, a market share or a
  recommendation, and no column for a section list: the eight sections are fixed, so a briefing
  cannot be issued without its limits.
* ``superseded_at`` / ``superseded_by`` / ``supersede_reason`` — a correction is a **later
  briefing**, never an edit to what was already handed over.
"""
from __future__ import annotations

SALES_SURFACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS briefings (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    alternative_id TEXT NOT NULL,
    -- the claim this briefing presents.  A briefing with no claim is a deck.
    claim_id TEXT NOT NULL REFERENCES gap_claims(id),
    replay_id TEXT NOT NULL,
    briefing_ref TEXT NOT NULL,
    -- the buying organisation, by reference; fictional in the fixtures.
    issued_to TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT '',
    issued_on TEXT NOT NULL,
    -- exactly what the buyer was shown, and a digest over it.
    content_json TEXT NOT NULL,
    digest TEXT NOT NULL,
    issued_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    -- a correction is a later briefing that supersedes this one, with a reason.
    superseded_at TEXT,
    superseded_by TEXT,
    supersede_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS briefings_ref
    ON briefings(organisation_id, briefing_ref);
CREATE INDEX IF NOT EXISTS briefings_alternative
    ON briefings(alternative_id, created_at);
"""
