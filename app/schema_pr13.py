"""PR-13 submission receipt recorder columns (ADR 18).

Single source for the additive columns: Store.__init__ applies them to
fresh and existing databases alike (PRAGMA table_info + ALTER TABLE ADD
COLUMN for any that are missing), so the migration is idempotent and
history-preserving — the ADR 11 pattern.  Identifiers here are internal
constants only.
"""

SUBMISSION_COLUMNS = {
    "reviewer_received_by_person": "TEXT",
    "official_received_by_person": "TEXT",
}
