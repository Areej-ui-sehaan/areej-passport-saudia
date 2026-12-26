"""PR-06/PR-35/A16 pure quantity and time rules (no DB)."""
import unittest
from decimal import Decimal

from app.errors import ApiError
from app.quantities import (coerce_state, derive_volume_from_rate,
                            litres_to_str, litres_to_unit, local_reporting_day,
                            parse_volume, render_indian, utc_to_ist)
from app.util import parse_instant


class TestVolumeNormalisation(unittest.TestCase):
    def test_kilolitre_round_trip(self):
        self.assertEqual(litres_to_str(parse_volume("12 kL").litres), "12000")
        self.assertEqual(parse_volume("12 kL").litres,
                         parse_volume("12000 L").litres)
        self.assertEqual(litres_to_unit(Decimal("12000"), "kL"), Decimal("12"))

    def test_cubic_metre_equivalence(self):
        self.assertEqual(parse_volume("12 m3").litres, Decimal("12000"))
        self.assertEqual(parse_volume("1.5 kL").litres, Decimal("1500"))

    def test_indian_grouping_preserved_and_round_tripped(self):
        vol = parse_volume("1,20,000 L")
        self.assertEqual(litres_to_str(vol.litres), "120000")
        self.assertEqual(render_indian(Decimal("120000")), "1,20,000")
        self.assertEqual(render_indian(Decimal("12000")), "12,000")
        self.assertEqual(render_indian(Decimal("100000")), "1,00,000")
        self.assertEqual(litres_to_unit(Decimal("120000"), "kL"), Decimal("120"))
        self.assertEqual(render_indian(Decimal("700")), "700")

    def test_western_grouping_rejected_not_corrected(self):
        for bad in ("1,200,000 L", "120,000 L"):
            with self.assertRaises(ApiError):
                parse_volume(bad)


class TestRatesAndStates(unittest.TestCase):
    def test_rate_is_never_a_volume(self):
        vol = parse_volume("120 KLD")
        self.assertTrue(vol.is_rate)
        self.assertIsNone(vol.litres)
        with self.assertRaises(ApiError):
            litres_to_unit(Decimal("120000"), "KLD")

    def test_rate_without_interval_rejected(self):
        with self.assertRaises(ApiError) as ctx:
            derive_volume_from_rate(Decimal("120"), "KLD", None, None)
        self.assertEqual(ctx.exception.extra.get("missing_field"),
                         "proposed_interval")

    def test_rate_with_explicit_day_interval_derives_volume(self):
        start = parse_instant("2026-10-07T00:00:00+05:30", "start")
        end = parse_instant("2026-10-08T00:00:00+05:30", "end")
        self.assertEqual(
            derive_volume_from_rate(Decimal("120"), "KLD", start, end),
            Decimal("120000"))

    def test_missing_zero_estimated_measured_preserved(self):
        for state in ("missing", "zero", "estimated", "measured"):
            self.assertEqual(coerce_state(state), state)
        with self.assertRaises(ApiError):
            coerce_state("guessed")


class TestIstUtc(unittest.TestCase):
    def test_1640_ist_is_1110_utc(self):
        dt = parse_instant("2026-10-07T16:40:00+05:30", "t")
        self.assertEqual((dt.hour, dt.minute), (11, 10))
        back = utc_to_ist(parse_instant("2026-10-07T11:10:00Z", "t"))
        self.assertEqual((back.hour, back.minute), (16, 40))

    def test_0010_ist_receipt_keeps_local_reporting_day(self):
        dt = parse_instant("2026-10-08T00:10:00+05:30", "t")
        # UTC date is still 7 Oct; the intended local period is 8 Oct.
        self.assertEqual(dt.date().isoformat(), "2026-10-07")
        self.assertEqual(local_reporting_day(dt).isoformat(), "2026-10-08")


if __name__ == "__main__":
    unittest.main()
