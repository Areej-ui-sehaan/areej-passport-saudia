"""PR-72 schema: the gap claim, as a record that has to point at a replay (§04).

PR-69 built the register, PR-71 built the replay. §04's sentence — *ask the incumbent team to perform
the same disputed-case replay before claiming a capability gap* — leaves one thing to record: the
claim itself. This schema records it, and the columns are the argument:

* ``gap_claims`` — one row per claim: the alternative it is about, the **replay** it stands on, the
  case that replay was run on, the day it was asserted and by whom. The replay is a foreign key,
  not a sentence: a claim without a replay cannot exist here.
* ``asserts`` is a single value with a ``CHECK`` that permits exactly ``'feature_absence'``. The
  other three things §04 leaves open — category uniqueness, exclusive datasets, willingness to pay
  — have no value it could hold, so a claim cannot assert them by any route, including a direct
  insert.
* ``acknowledges`` records the three items the claimant stated the claim does **not** establish.
  A claim that does not say what it leaves open is refused before it is written.
* ``scope`` is ``'ONE_CASE'`` by ``CHECK``: a claim is about the case that was played.

There is no column for a percentage, a rank, a market, a share, a forecast or a score, and no
column for the other three items at all. A withdrawal is a later row — ``withdrawn_at``, the person
and the reason — never an edit to what was asserted.
"""
from __future__ import annotations

GAP_CLAIMS_SCHEMA = """
CREATE TABLE IF NOT EXISTS gap_claims (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    alternative_id TEXT NOT NULL,
    -- the replay this claim stands on.  A claim with no replay is not a gap claim.
    replay_id TEXT NOT NULL REFERENCES replays(id),
    claim_ref TEXT NOT NULL,
    -- a claim is about the case that was played, and nothing wider.
    scope TEXT NOT NULL DEFAULT 'ONE_CASE' CHECK (scope = 'ONE_CASE'),
    case_ref TEXT NOT NULL,
    -- the one item a claim can assert.  The CHECK is the boundary: category uniqueness,
    -- exclusive datasets and willingness to pay have no value this column could hold.
    asserts TEXT NOT NULL CHECK (asserts = 'feature_absence'),
    -- the three items the claimant stated this claim does NOT establish.
    acknowledges TEXT NOT NULL,
    asserted_on TEXT NOT NULL,
    asserted_by TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    -- a withdrawal is a later row, not an edit to what was asserted.
    withdrawn_at TEXT,
    withdrawn_by TEXT,
    withdrawal_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS gap_claims_ref
    ON gap_claims(organisation_id, claim_ref);
CREATE INDEX IF NOT EXISTS gap_claims_alternative
    ON gap_claims(alternative_id, created_at);
"""
