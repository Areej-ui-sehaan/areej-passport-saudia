"""PR-64 schema: a survey is an intention, and a prospect list is arithmetic (§03).

§03 opens by refusing the conversion everybody makes:

> CBRE's December 2026 survey reports Mumbai as an expansion location for 83% of its
> surveyed operators and Chennai for 67%. These are stated intentions within a survey. They
> support an interview sequence. They cannot be converted into flush counts, market share or
> software spending.

So an intention is its own kind of record, with a publisher, a surveyed base, the statement
it makes and — the field that gives it its value — what it does *not* support. And a prospect
list is a second record: five judged inputs, each carrying where it came from, plus the
accounts themselves, so the arithmetic can be re-derived and argued with.

Four small tables, no prices of the product's own: a claim is not a count, an input is not a
fact until it names its source, and an account is counted once even when it appears twice in
the same deal (a developer and the contractor working on the developer's own project).
"""
from __future__ import annotations

DEMAND_SCHEMA = """
CREATE TABLE IF NOT EXISTS demand_claims (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    publisher TEXT NOT NULL,
    title TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    published_on TEXT NOT NULL,
    surveyed_base TEXT NOT NULL,
    statement TEXT NOT NULL,
    figure TEXT NOT NULL DEFAULT '',
    geography TEXT NOT NULL DEFAULT '',
    supports_text TEXT NOT NULL DEFAULT '',
    does_not_support_json TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS demand_claims_org
    ON demand_claims(organisation_id, published_on);

CREATE TABLE IF NOT EXISTS prospect_lists (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    label TEXT NOT NULL,
    as_of TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    fee_per_case INTEGER NOT NULL,
    fee_basis_ref TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS prospect_lists_org
    ON prospect_lists(organisation_id, as_of);

CREATE TABLE IF NOT EXISTS prospect_inputs (
    id TEXT PRIMARY KEY,
    list_id TEXT NOT NULL REFERENCES prospect_lists(id),
    name TEXT NOT NULL,
    value_text TEXT NOT NULL,
    unit TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    obtained_on TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    recorded_at TEXT NOT NULL,
    UNIQUE(list_id, name)
);

CREATE TABLE IF NOT EXISTS prospect_accounts (
    id TEXT PRIMARY KEY,
    list_id TEXT NOT NULL REFERENCES prospect_lists(id),
    account_ref TEXT NOT NULL,
    legal_name TEXT NOT NULL DEFAULT '',
    relationship TEXT NOT NULL
        CHECK (relationship IN ('DEVELOPER','CONTRACTOR','BOTH')),
    parent_account_ref TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE(list_id, account_ref)
);
"""
