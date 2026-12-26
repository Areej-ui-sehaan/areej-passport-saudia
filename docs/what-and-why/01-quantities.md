# ADR 01 — Quantity model and Indian unit normalisation (PR-06 / PR-35)

**Context.** PR-06 must capture requested quantity + unit + basis of estimate +
precision + interval + timezone + rate + measurement source, retaining both raw
and normalised fields. PR-35 must preserve original values and Indian number
grouping, normalise kL/L/m³, distinguish rates from volumes, and render IST
from UTC. Acceptance A16: round-trip `1,20,000 L` ⇄ `120 kL`; reject
substituting `120 KLD`; confirm `7 Oct 16:40 IST == 11:10 UTC`; and that a
`00:10 IST` receipt keeps its intended local reporting day.

**Considered alternatives.**
1. *Store everything as float litres.* Rejected: floats corrupt the exact
   `1,20,000`/precision semantics and give silent rounding on `12 kL ⇄ 12,000 L`.
2. *Use `int` microlitres.* Rejects fractional precision the PRD explicitly
   requires ("bounded precision", "preserve precision").
3. *Use `decimal.Decimal`.* Chosen: exact, lossless, gives explicit precision
   and a canonical string for storage and digests.

**Decision.** `quantities.py` is a pure module:
- `Decimal` canonical litres; volumetric units `L, kL, m³` (1 kL = 1 m³ = 1000 L).
- Rate units `KLD, CMD` are **never** volumes: `is_rate` gates them; deriving a
  volume requires an explicit interval (`derive_volume_from_rate`), else refuse.
  *(PR-6/ADR 11: per-unit daily factors — `MLD` is 1,000,000 L/day, not 1,000 —
  exact Decimal-seconds arithmetic, and capture additionally requires a
  recorded instrument `rate_basis`.)*
- Indian grouping parsed permissively (`1,20,000`) and rendered back; malformed
  separators raise. Grouping is cosmetic only — numeric value is canonical.
  *(Tightened in PR-6/ADR 11: comma form requires first group 1–2 digits,
  middle groups exactly 2, last group exactly 3 — `12,00` is refused.)*
- Time: instants carry an explicit offset; `ist_to_utc`/`utc_to_ist` use
  `Asia/Kolkata = UTC+05:30`; `local_reporting_day` answers the `00:10 IST`
  test without a UTC-midnight reset.

**Consequences / second-order.**
- Every downstream module (cases, custody, evidence, transport) imports the same
  canonical litre so balances never drift between representations.
- A rate stored without an interval becomes an explicit `missing_interval`
  blocker rather than a fabricated volume — prevents the PR-05/35 "factor-of-ten"
  silent correction failure mode.
- Pure functions are unit-tested in isolation (no DB), giving the cheapest,
  fastest coverage for the riskiest arithmetic.
