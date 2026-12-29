# 49 — A number keeps its text, a rate keeps its interval, a time keeps its zone

**Decision.** A quantity is stored as three facts, not one: the text as written
(`requested_raw`, `opening_raw`), the canonical litres, and the unit actually
submitted. Every read path returns the original beside its renderings
(`app/quantities.py:quantity_view`, used by `app/cases.py`, `app/actuals.py` and
`app/field.py`). A rate unit is never normalised into a quantity
(`RATE_IS_NOT_A_QUANTITY`); it becomes a volume only across an explicit interval.
An instant is stored in UTC and rendered in IST (`render_ist`), and the *local*
reporting day an execution report belongs to is computed once, at write time,
and stored (`reporting_day`, `window_start_utc`, `window_end_utc`).

## Why

**The text is evidence.** `1,20,000 L` and `120000 L` are the same quantity and
not the same statement. The first is what a person wrote on a form, the second is
what the system made of it. A dispute about a figure is usually a dispute about
which of the two is being read, so both are kept and both are shown. That is also
why malformed grouping is refused instead of repaired: a "corrected" `120,000`
is a number the reporter did not write, and there is no record that it was
changed.

**A rate is a different kind of quantity.** `120 KLD` is litres *per day*. Turn
it into litres by assuming a day and you have invented the day — and the invented
day is indistinguishable, later, from a measured one. So the parse yields a rate
with no litres, and a volume appears only when an interval is supplied by
somebody: `derive_volume_from_rate` refuses with `missing_field:
proposed_interval`, and `rate_for_window` is the one door through which a stated
window produces a volume.

**A day is a local fact.** The pilot's day is the IST day. A receipt at 00:10 IST
is 18:40 UTC on the *previous* date, so any boundary computed in UTC files it
under the wrong day — silently, and differently in different reports. Storing
`reporting_day` with the report makes the attribution a property of the record:
it cannot drift when a reader, a query or a time zone changes. `in_window` is
half-open so that a boundary instant belongs to one window and not two.

## What was chosen

* **`quantity_view(litres, raw, unit)`** returns `raw`, `unit`, `litres`,
  `kilolitres`, `cubic_metres`, `rendered{L,KL,M3,as_given}`, `raw_is_volume`
  and `round_trips`. `round_trips` re-parses the raw text and compares it with the
  canonical litres, so the round trip is asserted, not assumed.
* **`normalise_unit`** maps every spelling of litres, kilolitres and cubic metres
  (`kL`, `KL`, `kilolitre(s)`, `m3`, `m³`, `cum`, `cubic metres`) onto `L`, `KL`,
  `M3`, and refuses rate units with `RATE_IS_NOT_A_QUANTITY`.
* **`render_quantity(litres, unit)`** renders in the *chosen* unit with Indian
  grouping: `1,20,000 L`, `120 kL`, `120 m³`. Nothing silently converts a unit on
  the way to a reader.
* **`reporting_window(instant, start_hour=0)`** returns `day`, `label`, `start_utc`,
  `end_utc`, `start_ist`, `end_ist`, `start_hour` and `time_zone`, with
  `render_ist` producing `07 Oct 2026 16:40 IST`. `start_hour` is a parameter so a
  shift-based day is a decision, not a hard-coded zero.
* **Write-time attribution.** `execution_reports` gains `reporting_day`,
  `window_start_utc`, `window_end_utc`, `window_start_hour`; read paths also
  return `started_at_ist`, `ended_at_ist` and `crosses_local_day` so a report
  spanning local midnight is stated rather than inferred.
* **The refusal is actionable.** `RATE_IS_NOT_A_QUANTITY` carries `raw`,
  `rate_unit` and `interval_required_for_a_rate`, and the batch-opening refusal
  names `opening_litres_raw`.

## Consequences

* Read payloads grow: a batch carries `opening` (raw + litres + kL + m³ +
  renderings) and a revision quantity carries `presentation`. Clients that only
  want litres still read `opening_litres` / `quantity_litres` unchanged.
* `batches` gains `opening_raw` and `opening_unit`; rows created before PR-35 have
  `opening_raw` NULL, and their `opening.raw` is `null` rather than a fabricated
  text. Nothing is back-filled by guessing.
* A rate in a quantity position now fails with `422 RATE_IS_NOT_A_QUANTITY`
  instead of `VALIDATION_FAILED`, and with `interval_required_for_a_rate: true`.
* The window is stored per report, so a historical report keeps the day it was
  filed on even if `start_hour` policy changes later.
