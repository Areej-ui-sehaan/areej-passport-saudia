"""PR-69 schema: the alternative is a citation with a demonstration to request (§04).

§04 is the section that tells the product what it may **not** say. Its hardest competitor is
not another platform:

> The hardest competitor may be a permit specialist using an existing portal, a shared folder
> and a well-run checklist. Ask the incumbent team to perform the same disputed-case replay
> before claiming a capability gap.

So the register holds an **alternative** — the tool, portal, informal record or site paperwork
that a buyer already uses — and nothing about it that the register has not been shown. Two
tables, and the absences are deliberate:

* ``alternatives`` — the citation (publisher, title, item, source, when it was retrieved, page),
  what the public materials **show**, what they **do not establish** (required at the API: that
  sentence is the value), the kind of tool it is, and **the demonstration to request**. There is
  no column for features, capabilities, weaknesses, score, rank, funding, customers, gap or
  result. Every one of those would be a claim the register cannot support, and each is refused
  by name in the service rather than stored.
* ``alternative_asks`` — one row per demonstration asked of that alternative: which §04 task,
  who was asked, when, and what came back — ``UNANSWERED``, ``OFFERED`` or ``REFUSED`` with the
  reason. There is no column for the *result* of a demonstration, because this PR cannot record
  one: a workflow gap remains unproven until the same redacted case has actually been replayed,
  and that replay is its own record (PR-70), not a field here.

The state of an alternative is derived from its asks, never stored as an opinion:
``PUBLIC_MATERIAL_ONLY`` until somebody asks, then requested / offered / refused / partly
answered. No row in either table can say that a competitor lacks something, that a category is
unique, or that a buyer will pay.
"""
from __future__ import annotations

ALTERNATIVES_SCHEMA = """
CREATE TABLE IF NOT EXISTS alternatives (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    -- the register's own handle for the tool, unique inside the organisation
    alternative_ref TEXT NOT NULL,
    label TEXT NOT NULL,
    -- what kind of thing it is: a statutory portal, a CETP gate register, a monitoring
    -- platform, telemetry, site paperwork, a shared drive or portal, pretreatment software,
    -- or a treatment simulation model.  §04 names all eight kinds; the register must know
    -- which it is looking at before the demonstration can mean anything.
    kind TEXT NOT NULL,
    -- the citation: who published it, what it is called, which item, where the copy came
    -- from, when it was retrieved, and on what page.  A row without these is an anecdote.
    publisher TEXT NOT NULL,
    title TEXT NOT NULL,
    item_ref TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    retrieved_at TEXT NOT NULL,
    page_ref TEXT NOT NULL DEFAULT '',
    -- what the public materials show, and what they do not.  The second is required,
    -- because §04's whole content is the distance between the two.
    establishes TEXT NOT NULL,
    does_not_establish TEXT NOT NULL,
    -- the demonstration to request, in the requester's words: the right-hand column of
    -- §04's tables.  The structured tasks live in alternative_asks.
    demonstration TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (organisation_id, alternative_ref)
);
CREATE INDEX IF NOT EXISTS alternatives_org ON alternatives(organisation_id, kind);

CREATE TABLE IF NOT EXISTS alternative_asks (
    id TEXT PRIMARY KEY,
    alternative_id TEXT NOT NULL REFERENCES alternatives(id),
    -- one of §04's nine tasks.  Stored as a code so the same demonstration asked of two
    -- alternatives can be compared; the sentence behind the code lives in the service.
    task TEXT NOT NULL,
    asked_of TEXT NOT NULL DEFAULT '',
    asked_at TEXT NOT NULL,
    asked_by TEXT NOT NULL,
    -- UNANSWERED until the alternative answers; there is no RAN here, because a
    -- demonstration that has run is a replay (PR-70) and this table cannot describe one.
    response TEXT NOT NULL DEFAULT 'UNANSWERED'
        CHECK (response IN ('UNANSWERED','OFFERED','REFUSED')),
    basis_ref TEXT NOT NULL DEFAULT '',
    responded_at TEXT,
    responded_by TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS alternative_asks_alternative
    ON alternative_asks(alternative_id, task);
"""
