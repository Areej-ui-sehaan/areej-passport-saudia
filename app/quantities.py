"""PR-06 quantity capture and PR-35 unit / time normalisation.

Pure, dependency-free arithmetic.  Every downstream module (cases, custody,
evidence, transport) imports the *same* canonical litre so balances never drift
between representations.  See docs/what-and-why/01-quantities.md.

Key invariants enforced here:
* volumes normalise to canonical litres via Decimal (exact, bounded precision);
* rate units (KLD/CMD/...) are NEVER volumes - a rate cannot silently become a
  batch quantity without an explicit interval (PR-35 "reject substitution");
* Indian number grouping is validated, not guessed, so a western-style
  "1,200,000" is refused rather than silently factor-of-ten corrected;
* instants carry an explicit offset; IST is UTC+05:30 and a local reporting
  day is computed in IST, never by resetting at UTC midnight.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, date, timezone, timedelta
from decimal import Decimal, InvalidOperation

from .errors import ApiError, validation, missing_basis

# 1 kL == 1 m3 == 1000 L.  Volumes only; keys are canonical (upper-case).
VOLUME_UNITS = {
    "L": Decimal(1), "LITRE": Decimal(1), "LITRES": Decimal(1),
    "KL": Decimal(1000), "KILOLITRE": Decimal(1000),
    "KILOLITRES": Decimal(1000),
    "M3": Decimal(1000), "CUM": Decimal(1000),
    "CUBIC_METRE": Decimal(1000), "CUBIC_METRES": Decimal(1000),
}
# Daily-rate units.  Distinct from volume units on purpose.
RATE_UNITS = {"KLD", "KLPD", "CMD", "MLD"}
# Canonical litres represented by one unit-day of each rate.  MLD is a
# *mega*litre per day: using the KLD factor for it understates volume by
# 1000x (PR-06 audit, ADR 11).  Conversion of a rate to a volume still
# requires a confirmed basis at the capture boundary (cases.set_quantity).
RATE_LITRES_PER_DAY = {
    "KLD": Decimal(1000), "KLPD": Decimal(1000), "CMD": Decimal(1000),
    "MLD": Decimal(1000000),
}
VALID_STATES = {"missing", "zero", "estimated", "measured"}


def _ist_tz():
    return timezone(timedelta(hours=5, minutes=30))


def is_rate_unit(unit: str) -> bool:
    return (unit or "").upper() in RATE_UNITS


def validate_indian_grouping(num: str) -> None:
    """Refuse malformed grouping (e.g. western 1,200,000) per PR-35."""
    if "," not in num:
        return
    int_part = num.split(".")[0]
    groups = int_part.split(",")
    if any(len(g) == 0 for g in groups):
        raise validation("Malformed number grouping.", field=num)
    # Canonical Indian grouping: first group 1-2 digits, every middle group
    # exactly 2, last group exactly 3 ("12,00" and "120,00" are refused,
    # never silently renumbered; PR-35).
    if len(groups[-1]) != 3:
        raise validation(
            "Number grouping is not valid Indian grouping.", field=num)
    for i, g in enumerate(groups[:-1]):
        if i == 0:
            if len(g) > 2:
                raise validation(
                    "Number grouping is not valid Indian grouping.", field=num)
        elif len(g) != 2:
            raise validation(
                "Number grouping is not valid Indian grouping.", field=num)


def parse_decimal(num: str) -> Decimal:
    validate_indian_grouping(num)
    try:
        return Decimal(num.replace(",", ""))
    except InvalidOperation:
        raise validation("Value is not a valid decimal number.", field=num)


@dataclass
class Volume:
    raw: str
    value: Decimal
    unit: str
    litres: Decimal | None  # None when the unit is a rate (not a volume)
    is_rate: bool


def parse_volume(raw: str) -> Volume:
    """Parse a quantity string such as '1,20,000 L', '12 kL' or '120 KLD'."""
    text = (raw or "").strip().replace("³", "3")
    if not text:
        raise missing_basis("quantity")
    m = re.match(r"^([0-9][0-9,]*(?:\.[0-9]+)?)\s*([A-Za-z0-9/]+)?$", text)
    if not m:
        raise validation("Quantity must be '<number> <unit>'.",
                         field=raw, example="12 kL")
    num, unit = m.group(1), (m.group(2) or "L")
    unit = unit.upper()
    value = parse_decimal(num)
    if is_rate_unit(unit):
        return Volume(raw=text, value=value, unit=unit, litres=None,
                      is_rate=True)
    if unit not in VOLUME_UNITS:
        raise validation("Unit is not a recognised volume unit.", field=unit,
                         allowed=sorted(VOLUME_UNITS))
    litres = (value * VOLUME_UNITS[unit]).normalize()
    return Volume(raw=text, value=value, unit=unit, litres=litres,
                  is_rate=False)


def render_indian(value: Decimal) -> str:
    """Render an integer-ish litre count with Indian grouping: 120000 -> 1,20,000."""
    if value == value.to_integral_value():
        digits = str(int(value))
    else:
        digits = format(value, "f").rstrip("0").rstrip(".")
    if not digits or digits == "0":
        return "0"
    neg = digits.startswith("-")
    if neg:
        digits = digits[1:]
    n = len(digits)
    if n <= 3:
        grouped = digits
    else:
        tail = digits[-3:]
        rest = digits[:-3]
        parts = [tail]
        while rest:
            parts.append(rest[-2:])
            rest = rest[:-2]
        grouped = ",".join(reversed(parts))
    return ("-" + grouped) if neg else grouped


def litres_to_str(litres: Decimal | None) -> str | None:
    """Canonical storage string: plain decimal, never scientific notation
    (``Decimal('12000').normalize()`` would otherwise store ``1.2E+4``)."""
    if litres is None:
        return None
    return format(litres.normalize(), "f")


def litres_to_unit(litres: Decimal, unit: str) -> Decimal:
    unit = (unit or "L").upper()
    if is_rate_unit(unit):
        raise validation("Cannot express a volume in a rate unit.", field=unit)
    if unit not in VOLUME_UNITS:
        raise validation("Unit is not a recognised volume unit.", field=unit)
    return (litres / VOLUME_UNITS[unit]).normalize()


def derive_volume_from_rate(rate_value: Decimal, rate_unit: str,
                            interval_start: datetime | None,
                            interval_end: datetime | None) -> Decimal:
    """PR-06: a rate may only become a volume with an explicit interval.

    Refuses an unqualified comparison to a daily rate (no interval => no volume).
    """
    if not is_rate_unit(rate_unit):
        raise validation("Not a rate unit.", field=rate_unit)
    if interval_start is None or interval_end is None:
        raise validation(
            "A rate cannot be compared to a batch volume without an explicit "
            "interval. Supply proposed_interval_start and proposed_interval_end.",
            missing_field="proposed_interval")
    if not isinstance(interval_start, datetime) or not isinstance(interval_end, datetime):
        raise validation("Interval bounds must be instants.",
                          missing_field="proposed_interval")
    if rate_value < 0:
        # Defence in depth: the capture boundary refuses this too, but a
        # negative daily rate can never derive a positive proposal volume.
        raise validation("A rate value cannot be negative.",
                         code="NEGATIVE_QUANTITY", field=rate_unit)
    # Exact Decimal seconds - float hours drift on odd intervals (ADR 11).
    delta = interval_end - interval_start
    seconds = (Decimal(delta.days * 86400 + delta.seconds)
               + Decimal(delta.microseconds) / Decimal(1000000))
    if seconds <= 0:
        raise validation("Interval must be positive.",
                         missing_field="proposed_interval")
    per_day = RATE_LITRES_PER_DAY[rate_unit.upper()]
    return (rate_value * seconds * per_day / Decimal(86400)).normalize()


def parse_numeric_value(raw) -> Decimal:
    """Extract the numeric magnitude from '120', '120 KLD' or '1,20,000 L'."""
    text = str(raw).strip()
    m = re.match(r"^([0-9][0-9,]*(?:\.[0-9]+)?)(?:\s*[A-Za-z0-9/]+)?$", text)
    if not m:
        raise validation("Value is not a recognised quantity.", field=str(raw))
    return parse_decimal(m.group(1))


def coerce_state(state: str | None) -> str:
    state = (state or "measured").lower()
    if state not in VALID_STATES:
        raise validation("Quantity state is not recognised.", field="state",
                         allowed=sorted(VALID_STATES))
    return state


# ----------------------------------------------------------- IST / UTC (PR-35)
def ist_to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_ist_tz())
    return dt.astimezone(timezone.utc)


def utc_to_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_ist_tz())


def local_reporting_day(dt: datetime) -> date:
    """The local (IST) calendar day a receipt belongs to.

    A 00:10 IST receipt stays on the intended local day; a naive UTC-midnight
    reset would push it to the previous day, which PR-35 forbids.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_ist_tz())
    return dt.astimezone(_ist_tz()).date()


# ------------------------------------------------ rendering (PR-35 / A16) --
#: Canonical display spellings.  A stored unit is an identifier; what a person
#: reads is a *rendering*, and the two are not allowed to drift.
DISPLAY_UNITS = {"L": "L", "KL": "kL", "M3": "m\u00b3"}


def normalise_unit(unit: str) -> str:
    """Canonical unit identifier for a spelling of litres, kilolitres or m3."""
    u = (unit or "L").strip().replace("\u00b3", "3").replace(" ", "_").upper()
    if is_rate_unit(u):
        raise validation(
            "A rate unit is not a volume unit; it cannot be normalised to a "
            "quantity without an explicit interval.",
            code="RATE_IS_NOT_A_QUANTITY", field=unit,
            rate_unit=u, allowed=sorted(VOLUME_UNITS))
    if u not in VOLUME_UNITS:
        raise validation("Unit is not a recognised volume unit.", field=unit,
                         allowed=sorted(VOLUME_UNITS))
    if u in {"KL", "KILOLITRE", "KILOLITRES"}:
        return "KL"
    if u in {"M3", "CUM", "CUBIC_METRE", "CUBIC_METRES"}:
        return "M3"
    return "L"


def render_quantity(litres: Decimal, unit: str = "L", *,
                    grouping: bool = True) -> str:
    """Render a canonical litre count in a chosen unit, Indian-grouped.

    ``1,20,000 L`` and ``120 kL`` are the same quantity; each renders in its own
    unit rather than being silently converted (A16).
    """
    ident = normalise_unit(unit)
    value = litres_to_unit(Decimal(litres), ident)
    text = render_indian(value) if grouping else format(value.normalize(), "f")
    return f"{text} {DISPLAY_UNITS.get(ident, ident)}"


def quantity_view(litres, raw=None, unit: str = "L") -> dict:
    """Everything a reader needs about one quantity, kept together.

    The original text is preserved verbatim; the canonical litres, the kL and m3
    equivalents and the rendered strings are derived, never substituted for it.
    """
    canon = None if litres is None else Decimal(str(litres))
    view = {
        "raw": raw,
        "unit": (unit or "L"),
        "litres": None if canon is None else format(canon.normalize(), "f"),
        "kilolitres": (None if canon is None
                       else format(litres_to_unit(canon, "KL").normalize(), "f")),
        "cubic_metres": (None if canon is None
                         else format(litres_to_unit(canon, "M3").normalize(), "f")),
        "rendered": {},
        "equivalent": canon is not None,
    }
    if canon is not None:
        for ident in ("L", "KL", "M3"):
            view["rendered"][ident] = render_quantity(canon, ident)
        try:
            as_given = normalise_unit(unit)
        except ApiError:      # a rate or an unknown spelling renders in litres
            as_given = "L"
        view["rendered"]["as_given"] = render_quantity(canon, as_given)
    if raw:
        try:
            parsed = parse_volume(str(raw))
            view["raw_is_volume"] = not parsed.is_rate
            view["raw_unit"] = parsed.unit
            view["round_trips"] = (canon is not None and parsed.litres == canon)
        except ApiError:
            view["raw_is_volume"] = None
            view["round_trips"] = None
    return view


# ---------------------------------------------------- IST rendering (PR-35) --
IST_OFFSET = timezone(timedelta(hours=5, minutes=30))
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _as_instant(value) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        from .util import parse_instant
        dt = parse_instant(value, "instant")
    else:
        raise validation("Not an instant.", field=str(value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def render_ist(value, *, with_label: bool = True) -> str:
    """Render any instant in IST, from UTC or from an offset-bearing stamp.

    The pilot stores UTC; people read IST.  Rendering is one function so that a
    report, a receipt and a console line cannot disagree about the same moment.
    """
    dt = _as_instant(value).astimezone(IST_OFFSET)
    text = (f"{dt.day:02d} {_MONTHS[dt.month - 1]} {dt.year} "
            f"{dt.hour:02d}:{dt.minute:02d}")
    if dt.second or dt.microsecond:
        text += f":{dt.second:02d}"
    return text + (" IST" if with_label else "")


def reporting_window(instant, *, start_hour: int = 0) -> dict:
    """The local reporting window an instant falls in (PR-35).

    A window is a local (IST) period, not a UTC one: a receipt at 00:10 IST
    belongs to the day it started in, even though UTC is still on the previous
    date.  ``start_hour`` allows a shift boundary that is not midnight.
    """
    dt = _as_instant(instant).astimezone(IST_OFFSET)
    if not 0 <= start_hour <= 23:
        raise validation("start_hour must be between 0 and 23.",
                         field=str(start_hour))
    start_local = dt.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    if dt < start_local:
        start_local = start_local - timedelta(days=1)
    end_local = start_local + timedelta(days=1)
    day = start_local.date()
    return {
        "day": day.isoformat(),
        "label": (f"{day.isoformat()} IST day "
                  f"(starts {start_hour:02d}:00 local)"),
        "start_utc": ist_to_utc(start_local).isoformat().replace("+00:00", "Z"),
        "end_utc": ist_to_utc(end_local).isoformat().replace("+00:00", "Z"),
        "start_ist": render_ist(start_local),
        "end_ist": render_ist(end_local),
        "start_hour": start_hour,
        "time_zone": "Asia/Kolkata",
    }


def window_label(instant, *, start_hour: int = 0) -> str:
    return reporting_window(instant, start_hour=start_hour)["label"]


def in_window(instant, window: dict) -> bool:
    """Is the instant inside the given reporting window? (Half-open.)"""
    from .util import parse_instant
    at = _as_instant(instant)
    start = parse_instant(window["start_utc"], "start_utc")
    end = parse_instant(window["end_utc"], "end_utc")
    return start <= at < end


def rate_for_window(rate_value, rate_unit: str, window: dict) -> Decimal:
    """A daily rate expressed as the volume of one reporting window.

    The rate is never a quantity; it becomes one only across a named window, and
    the window is the local one, so a 25-hour window (a clock change, a policy
    shift) yields the right figure rather than a rounded day.
    """
    from .util import parse_instant
    start = parse_instant(window["start_utc"], "start_utc")
    end = parse_instant(window["end_utc"], "end_utc")
    vol = derive_volume_from_rate(Decimal(str(rate_value)), rate_unit, start, end)
    return Decimal(format(vol, "f"))
