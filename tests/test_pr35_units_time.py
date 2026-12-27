"""PR-35 / A16: original values, Indian grouping, kL/L/m3, rates vs windows, IST.

A16 asks one continuous question: "Round-trip 1,20,000 L to 120 kL. Reject
substitution of 120 KLD. Confirm 7 October 16:40 IST equals 11:10 UTC and a
00:10 IST receipt belongs to the intended local period."

Each assertion below is one half of that sentence, and each is asserted on the
*stored* record rather than on an intermediate parse, because the point of the
row is that nothing is silently converted on the way to a reader.
"""
from __future__ import annotations

import unittest
from decimal import Decimal

from app import actuals, cases, field, quantities
from app.errors import ApiError
from app.quantities import (derive_volume_from_rate, in_window, parse_volume,
                            quantity_view, rate_for_window, render_ist,
                            render_quantity, reporting_window, window_label)
from app.seed import ASHA
from tests.test_iteration6_status_holds import StatusFixture, iso
from tests.test_iteration6_actuals import StatusFixture as ActualsFixture
from app.util import now_dt


class TestRoundTrip(unittest.TestCase):
    """1,20,000 L = 120 kL = 120 m3, with the original text kept verbatim."""

    def test_one_hundred_and_twenty_thousand_litres_round_trips_to_120_kl(self):
        view = quantity_view("120000", raw="1,20,000 L", unit="L")
        self.assertEqual(view["raw"], "1,20,000 L")
        self.assertEqual(view["litres"], "120000")
        self.assertEqual(view["kilolitres"], "120")
        self.assertEqual(view["cubic_metres"], "120")
        self.assertEqual(view["rendered"]["L"], "1,20,000 L")
        self.assertEqual(view["rendered"]["KL"], "120 kL")
        self.assertEqual(view["rendered"]["M3"], "120 m\u00b3")
        self.assertEqual(view["rendered"]["as_given"], "1,20,000 L")
        self.assertTrue(view["round_trips"])

    def test_indian_grouping_is_rendered_and_western_grouping_is_refused(self):
        self.assertEqual(render_quantity(Decimal(120000), "L"), "1,20,000 L")
        self.assertEqual(render_quantity(Decimal(120000), "kL"), "120 kL")
        for malformed in ("1,200,000 L", "120,000 L", "12,00,00 L"):
            with self.subTest(raw=malformed):
                with self.assertRaises(ApiError) as ctx:
                    parse_volume(malformed)
                # Refused rather than corrected: the reporter's text is not ours
                # to repair, and a "fixed" number is a different number.
                self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
                self.assertIn("grouping", ctx.exception.message.lower())

    def test_units_normalise_to_one_identifier_each(self):
        for spelling in ("L", "l", "litre", "litres", "LITRES"):
            self.assertEqual(quantities.normalise_unit(spelling), "L", spelling)
        for spelling in ("kL", "KL", "kl", "kilolitre", "kilolitres"):
            self.assertEqual(quantities.normalise_unit(spelling), "KL", spelling)
        for spelling in ("m3", "m\u00b3", "M3", "cum", "cubic metres"):
            self.assertEqual(quantities.normalise_unit(spelling), "M3", spelling)

    def test_a_rate_cannot_be_normalised_into_a_quantity(self):
        with self.assertRaises(ApiError) as ctx:
            quantities.normalise_unit("KLD")
        self.assertEqual(ctx.exception.code, "RATE_IS_NOT_A_QUANTITY")


class TestRatesAreNotQuantities(unittest.TestCase):
    """120 KLD is a rate.  Substituting it for a volume invents a figure."""

    def test_parsing_a_rate_yields_a_rate_and_no_litres(self):
        vol = parse_volume("120 KLD")
        self.assertTrue(vol.is_rate)
        self.assertIsNone(vol.litres)
        self.assertEqual(vol.unit, "KLD")

    def test_a_rate_becomes_a_volume_only_across_a_stated_window(self):
        window = reporting_window("2026-10-08T00:10:00+05:30")
        # One local day at 120 kL/day is 120,000 L — and only because the
        # interval is explicit, not because the reader guessed one.
        self.assertEqual(rate_for_window(120, "KLD", window), Decimal("120000"))
        with self.assertRaises(ApiError) as ctx:
            derive_volume_from_rate(Decimal(120), "KLD",
                                    window["start_utc"], None)
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        self.assertEqual(ctx.exception.extra.get("missing_field"),
                         "proposed_interval")


class TestInstants(unittest.TestCase):
    """7 October 2026 16:40 IST is 11:10 UTC, and it renders that way."""

    def test_the_local_reading_and_the_stored_utc_agree(self):
        self.assertEqual(quantities.ist_to_utc(
            quantities._as_instant("2026-10-07T16:40:00+05:30")).isoformat(),
            "2026-10-07T11:10:00+00:00")
        self.assertEqual(render_ist("2026-10-07T11:10:00Z"), "07 Oct 2026 16:40 IST")
        # Stored UTC is the fact; IST is the rendering.  Neither is derived from
        # the other's formatted text.
        stored = "2026-10-07T11:10:00.000Z"
        self.assertEqual(render_ist(stored), "07 Oct 2026 16:40 IST")

    def test_a_midnight_past_receipt_belongs_to_its_local_day(self):
        receipt = "2026-10-08T00:10:00+05:30"
        window = reporting_window(receipt)
        self.assertEqual(window["day"], "2026-10-08")
        self.assertEqual(window["start_utc"], "2026-10-07T18:30:00Z")
        self.assertEqual(window["end_utc"], "2026-10-08T18:30:00Z")
        self.assertEqual(window["time_zone"], "Asia/Kolkata")
        self.assertIn("2026-10-08", window_label(receipt))
        # The same instant, written in UTC, is the previous date — which is
        # exactly the mistake a UTC-day boundary would make.
        self.assertEqual(window_label("2026-10-07T18:40:00Z"),
                         window_label(receipt))
        self.assertTrue(in_window(receipt, window))
        # Half-open: the boundary instant belongs to the next window, never to
        # both, so no receipt is counted twice.
        self.assertFalse(in_window(window["end_utc"], window))
        self.assertTrue(in_window(window["end_utc"],
                                  reporting_window(window["end_utc"])))
        self.assertFalse(in_window("2026-10-07T18:29:59Z", window))


class TestStoredRecordsCarryTheirWindow(ActualsFixture):
    """The attribution is a fact of the record, not a rendering choice."""

    def test_a_case_opening_keeps_its_text_beside_120_kl(self):
        batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="1,20,000 L", opening_state="measured",
            event_purpose="COMMISSIONING_DISCHARGE",
            responsible_person_id=ASHA)
        opening = batch["opening"]
        self.assertEqual(opening["raw"], "1,20,000 L")
        self.assertEqual(opening["litres"], "120000")
        self.assertEqual(opening["kilolitres"], "120")
        self.assertEqual(opening["cubic_metres"], "120")
        self.assertEqual(opening["rendered"]["KL"], "120 kL")
        self.assertEqual(opening["rendered"]["as_given"], "1,20,000 L")
        # Reading it back does not lose either half of that pair.
        again = cases.get_batch(self.store, self.preparer, batch["id"])
        self.assertEqual(again["opening"]["raw"], "1,20,000 L")
        self.assertEqual(again["opening"]["rendered"]["M3"], "120 m\u00b3")

    def test_a_rate_opening_is_refused_with_the_original_text_named(self):
        with self.assertRaises(ApiError) as ctx:
            cases.create_batch(
                self.store, self.preparer, project_id=self.pid,
                opening_litres_raw="120 KLD", opening_state="measured",
                event_purpose="COMMISSIONING_DISCHARGE",
                responsible_person_id=ASHA)
        self.assertEqual(ctx.exception.code, "RATE_IS_NOT_A_QUANTITY")
        self.assertEqual(ctx.exception.extra.get("rate_unit"), "KLD")
        self.assertEqual(ctx.exception.extra.get("raw"), "120 KLD")
        self.assertEqual(store_openings(self.store), [])  # nothing was invented

    def test_a_rate_execution_quantity_is_refused_too(self):
        self.make_decision(start_h=-3, end_h=3)
        with self.assertRaises(ApiError) as ctx:
            actuals.record_execution_report(
                self.store, self.preparer, batch_id=self.batch["id"],
                revision_id=self.rev, bucket="NETWORK_MOVEMENT",
                started_at=iso(now_dt()), quantity_raw="120 KLD",
                source_ref="RATE-1", quantity_basis="Meter (fictional)",
                operator_ref="Operator (fictional)")
        self.assertEqual(ctx.exception.code, "RATE_IS_NOT_A_QUANTITY")

    def test_a_report_just_after_local_midnight_is_filed_on_that_day(self):
        self.make_decision(start_h=-3, end_h=3)
        report = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at="2026-10-08T00:10:00+05:30",
            ended_at="2026-10-08T00:40:00+05:30",
            quantity_raw="120 kL", source_ref="MIDNIGHT-1",
            quantity_basis="Meter (fictional)",
            operator_ref="Operator (fictional)")
        self.assertEqual(report["reporting_window"]["day"], "2026-10-08")
        self.assertEqual(report["reporting_window"]["start_utc"],
                         "2026-10-07T18:30:00Z")
        self.assertEqual(report["reporting_window"]["end_utc"],
                         "2026-10-08T18:30:00Z")
        self.assertEqual(report["started_at"], "2026-10-07T18:40:00Z")
        self.assertEqual(report["started_at_ist"], "08 Oct 2026 00:10 IST")
        self.assertFalse(report["reporting_window"]["crosses_local_day"])
        self.assertEqual(report["quantity"]["raw"], "120 kL")
        self.assertEqual(report["quantity"]["rendered"]["L"], "1,20,000 L")
        # Stored, not recomputed at read time.
        row = self.store.q1("SELECT reporting_day, window_start_utc "
                            "FROM execution_reports WHERE id=?", (report["id"],))
        self.assertEqual(row["reporting_day"], "2026-10-08")
        self.assertEqual(row["window_start_utc"], "2026-10-07T18:30:00Z")

    def test_a_report_spanning_local_midnight_says_so(self):
        self.make_decision(start_h=-3, end_h=3)
        report = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at="2026-10-07T23:50:00+05:30",
            ended_at="2026-10-08T00:20:00+05:30",
            quantity_raw="1 kL", source_ref="SPAN-1",
            quantity_basis="Meter (fictional)",
            operator_ref="Operator (fictional)")
        self.assertEqual(report["reporting_window"]["day"], "2026-10-07")
        self.assertTrue(report["reporting_window"]["crosses_local_day"])


class TestFieldReceiptShowsLocalPeriod(StatusFixture):
    """The phone's receipt names the day and the grouped quantity."""

    def test_the_receipt_carries_grouping_and_the_local_day(self):
        receipt = field.receipt(self.store, self.preparer, self.batch["id"])
        self.assertEqual(receipt["quantity"]["litres"], "12000")
        self.assertEqual(receipt["quantity"]["kilolitres"], "12")
        self.assertEqual(receipt["quantity"]["rendered"]["as_given"], "12 kL")
        self.assertEqual(receipt["time_zone"], "Asia/Kolkata")
        self.assertRegex(receipt["reporting_day"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertIn("IST day", receipt["reporting_window"])
        self.assertTrue(receipt["rendered_at_ist"].endswith("IST"))


def store_openings(store) -> list:
    return [dict(r) for r in store.q(
        "SELECT id, opening_litres FROM batches WHERE opening_raw = '120 KLD'")]


if __name__ == "__main__":
    unittest.main()
