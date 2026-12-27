"""PR-41 schema: a later decision references the previous one (PRD §14).

One additive column.  ``supersedes_decision_id`` links a decision to the
decision it replaces, so an authority that changes its mind produces a chain
("authorise → withdraw → re-authorise") rather than two rows that both claim to
be current.  The column is nullable: a first decision references nothing.
"""
from __future__ import annotations

PR41_COLUMNS = {
    "decisions": {
        "supersedes_decision_id": "TEXT",
    },
}
