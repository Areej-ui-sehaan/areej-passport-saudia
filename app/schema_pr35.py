"""PR-35 schema: the reporting window an execution report belongs to.

PRD §20 (quantities and time), row PR-35, acceptance A16: *preserve original
values and Indian number grouping, normalise kL, L and m3, distinguish rates and
reporting windows, and render IST from UTC.*

The instant is already stored (UTC, offset-bearing).  What was missing is the
*local period* the report belongs to: a receipt at 00:10 IST is 18:40 UTC on the
previous date, so a UTC-day boundary would file it under the wrong day.  These
columns record the window as computed, so the attribution is a fact of the
record rather than a rendering choice made later.
"""
from __future__ import annotations

PR35_COLUMNS = {
    # The opening volume as it was written, beside its canonical litres, so a
    # case read path can show "1,20,000 L" and "120 kL" without inventing either.
    "batches": {
        "opening_raw": "TEXT",
        "opening_unit": "TEXT NOT NULL DEFAULT ''",
    },
    "execution_reports": {
        "reporting_day": "TEXT NOT NULL DEFAULT ''",
        "window_start_utc": "TEXT",
        "window_end_utc": "TEXT",
        "window_start_hour": "INTEGER NOT NULL DEFAULT 0",
    },
}

PR35_SCHEMA = ""
