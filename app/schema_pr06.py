"""PR-06 quantity columns for batch_quantities (ADR 11).

Single source for the additive columns: Store.__init__ applies them to
fresh and existing databases alike (PRAGMA table_info + ALTER TABLE ADD
COLUMN for any that are missing), so the migration is idempotent and
history-preserving.  Identifiers here are internal constants only.
"""

BATCH_QUANTITY_COLUMNS = {
    "rate_value": "TEXT",
    "rate_basis": "TEXT NOT NULL DEFAULT ''",
    "proposed_interval_start_raw": "TEXT",
    "proposed_interval_end_raw": "TEXT",
}
