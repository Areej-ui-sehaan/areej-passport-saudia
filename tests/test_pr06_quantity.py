"""PR-06 / Quantity audit tests (PRD §04 PR-06 row, PR-35, field contract).

Acceptance under test:
* round-trip 12 kL == 12,000 L; raw AND normalised fields retained (unit too);
* missing / zero / estimated / measured states preserved - coherently;
* an unqualified comparison to a daily rate is rejected (no interval);
* a rate derives a volume only with an explicit interval AND a confirmed
  rate basis, at the correct per-unit daily factor (MLD != KLD);
* proposal window: both bounds, end after start, original text retained;
* precision and time zone are validated, not free text;
* Indian grouping is canonical or refused (never silently renumbered).
"""
import unittest
from decimal import Decimal

from app import cases
from app.errors import ApiError
from app.quantities import derive_volume_from_rate, parse_volume
from app.seed import ASHA
from app.util import parse_instant
from tests.support import actor, project_id, seeded_store

DAY = ("2026-10-07T00:00:00+05:30", "2026-10-08T00:00:00+05:30")


class TestPureRateDerivation(unittest.TestCase):
    def _derive(self, value, unit, start, end):
        return derive_volume_from_rate(
            Decimal(value), unit, parse_instant(start, "s"), parse_instant(end, "e"))

    def test_mld_factor_is_not_kld_factor(self):
        # 1 MLD = 1,000,000 L/day; 1 KLD = 1,000 L/day. The PR-2 code used
        # 1000 for every rate unit (2 MLD/day derived 2,000 L).
        self.assertEqual(self._derive("2", "MLD", *DAY), Decimal("2000000"))
        self.assertEqual(self._derive("120", "KLD", *DAY), Decimal("120000"))
        self.assertEqual(self._derive("12", "CMD", *DAY), Decimal("12000"))
        self.assertEqual(self._derive("12", "KLPD", *DAY), Decimal("12000"))

    def test_partial_day_and_odd_interval_are_exact(self):
        self.assertEqual(
            self._derive("120", "KLD", DAY[0], "2026-10-07T01:00:00+05:30"),
            Decimal("5000"))
        # 90 KLD for 61 minutes = 90 * 3660s * 1000 / 86400 = 3812.5 exactly;
        # float-hour arithmetic must not drift this.
        self.assertEqual(
            self._derive("90", "KLD", DAY[0], "2026-10-07T01:01:00+05:30"),
            Decimal("3812.5"))

    def test_negative_rate_value_refused_in_pure_function(self):
        with self.assertRaises(ApiError):
            self._derive("-120", "KLD", *DAY)


class TestIndianGroupingStrictness(unittest.TestCase):
    def test_non_canonical_grouping_refused(self):
        for bad in ("12,00 L", "120,00 L", "1,0,000 L"):
            with self.assertRaises(ApiError, msg=bad):
                parse_volume(bad)

    def test_canonical_grouping_unchanged(self):
        self.assertEqual(parse_volume("1,200 L").litres, Decimal("1200"))
        self.assertEqual(parse_volume("12,000 L").litres, Decimal("12000"))
        self.assertEqual(parse_volume("1,20,000 L").litres, Decimal("120000"))
        self.assertEqual(parse_volume("10,00,000 L").litres, Decimal("1000000"))


class QuantityFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.pid = project_id(self.store)
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        self.rev = batch["revisions"][0]["id"]

    def set_q(self, **kw):
        return cases.set_quantity(self.store, self.preparer,
                                  revision_id=self.rev, **kw)["quantity"]


class TestCaptureRetention(QuantityFixture):
    def test_submitted_unit_is_retained_not_defaulted(self):
        q = self.set_q(raw="12 kL")
        self.assertEqual(q["unit"], "KL")
        self.assertEqual(q["requested_litres"], "12000")
        q = self.set_q(raw="1.5 m3")
        self.assertEqual(q["unit"], "M3")
        self.assertEqual(q["requested_litres"], "1500")

    def test_bare_number_with_explicit_unit_parses_in_that_unit(self):
        q = self.set_q(raw="12", unit="kL")
        self.assertEqual(q["requested_litres"], "12000")
        self.assertEqual(q["unit"], "KL")

    def test_explicit_unit_conflicting_with_raw_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self.set_q(raw="12 kL", unit="L")
        self.assertEqual(ctx.exception.code, "QUANTITY_UNIT_CONFLICT")

    def test_precision_and_timezone_validated(self):
        q = self.set_q(raw="12 kL", precision="100 L", time_zone="Asia/Kolkata")
        self.assertEqual(q["precision"], "100 L")
        for bad_precision in ("banana", "0 L", "5 KLD"):
            with self.assertRaises(ApiError, msg=bad_precision):
                self.set_q(raw="12 kL", precision=bad_precision)
        with self.assertRaises(ApiError) as ctx:
            self.set_q(raw="12 kL", time_zone="Foo/Bar")
        self.assertEqual(ctx.exception.code, "INVALID_TIME_ZONE")
        q = self.set_q(raw="12 kL", time_zone="+05:30")
        self.assertEqual(q["time_zone"], "+05:30")


class TestStateCoherence(QuantityFixture):
    def test_incoherent_state_value_pairs_refused(self):
        cases_pairs = [
            ({"raw": "0 L", "state": "measured"}, "measured zero"),
            ({"raw": "12 kL", "state": "zero"}, "zero with volume"),
            ({"raw": "12 kL", "state": "missing"}, "missing with volume"),
            ({"state": "measured"}, "measured without value"),
            ({"state": "zero"}, "zero without value"),
        ]
        for kw, label in cases_pairs:
            with self.assertRaises(ApiError, msg=label) as ctx:
                self.set_q(**kw)
            self.assertEqual(ctx.exception.code, "INCONSISTENT_QUANTITY_STATE",
                             label)

    def test_coherent_states_preserved(self):
        self.assertEqual(self.set_q(state="missing")["state"], "missing")
        self.assertIsNone(self.set_q(state="missing")["requested_litres"])
        self.assertEqual(self.set_q(raw="0 L", state="zero")["requested_litres"], "0")
        self.assertEqual(self.set_q(raw="11 kL", state="estimated")["state"],
                         "estimated")


class TestWindowAndRateCapture(QuantityFixture):
    def test_window_requires_both_bounds_in_order_and_keeps_originals(self):
        q = self.set_q(raw="12 kL", interval_start=DAY[0], interval_end=DAY[1])
        self.assertEqual(q["proposed_interval_start_raw"], DAY[0])
        self.assertEqual(q["proposed_interval_end_raw"], DAY[1])
        self.assertTrue(q["proposed_interval_start"].endswith("Z"))
        with self.assertRaises(ApiError) as ctx:
            self.set_q(raw="12 kL", interval_start=DAY[0])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.set_q(raw="12 kL", interval_start=DAY[1], interval_end=DAY[0])
        self.assertEqual(ctx.exception.code, "PROPOSED_INTERVAL_INVALID")
        with self.assertRaises(ApiError) as ctx:
            self.set_q(raw="12 kL", interval_start=DAY[0], interval_end=DAY[0])
        self.assertEqual(ctx.exception.code, "PROPOSED_INTERVAL_INVALID")

    def test_rate_derivation_requires_confirmed_basis_and_retains_value(self):
        with self.assertRaises(ApiError) as ctx:
            self.set_q(raw="120 KLD", interval_start=DAY[0], interval_end=DAY[1])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        q = self.set_q(raw="120 KLD", interval_start=DAY[0], interval_end=DAY[1],
                       rate_basis="meter KLD basis, instrument note (fictional)")
        self.assertEqual(q["requested_litres"], "120000")
        self.assertEqual(q["rate_value"], "120")
        self.assertEqual(q["rate_unit"], "KLD")
        self.assertEqual(q["unit"], "KLD")
        self.assertIn("meter KLD basis", q["rate_basis"])

    def test_mld_capture_derives_at_mega_factor(self):
        q = self.set_q(raw="2 MLD", interval_start=DAY[0], interval_end=DAY[1],
                       rate_basis="portal MLD basis (fictional)")
        self.assertEqual(q["requested_litres"], "2000000")

    def test_negative_rate_value_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self.set_q(rate_unit="KLD", rate_value="-120",
                       interval_start=DAY[0], interval_end=DAY[1],
                       rate_basis="meter KLD basis (fictional)")
        self.assertEqual(ctx.exception.code, "NEGATIVE_QUANTITY")

    def test_conflicting_quantity_forms_refused(self):
        # A volume raw plus stray rate fields must not be silently ignored.
        with self.assertRaises(ApiError) as ctx:
            self.set_q(raw="12 kL", rate_value="5")
        self.assertEqual(ctx.exception.code, "QUANTITY_FORM_CONFLICT")
        # Duplicate rate statements that disagree must not silently override.
        with self.assertRaises(ApiError) as ctx:
            self.set_q(raw="120 KLD", rate_value="121",
                       interval_start=DAY[0], interval_end=DAY[1],
                       rate_basis="meter KLD basis (fictional)")
        self.assertEqual(ctx.exception.code, "RATE_VALUE_CONFLICT")
        # Mass is not volume: weighbridge kg never becomes litres here.
        with self.assertRaises(ApiError):
            self.set_q(raw="12000 kg")


if __name__ == "__main__":
    unittest.main()
