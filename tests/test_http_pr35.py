"""PR-35 over HTTP: the A16 round trip, the rate refusal, and the IST window.

The three facts a caller can check without reading any code: a batch created
with "1,20,000 L" reads back as 1,20,000 L and 120 kL; "120 KLD" is refused with
a code that says why; and a report filed at 00:10 IST is filed on that local day
with the IST rendering of the stored UTC instant beside it.
"""
import unittest

from app.seed import ASHA, EPC_ORG
from tests.test_http_pr24 import Pr24HttpFixture


class Pr35HttpFixture(Pr24HttpFixture):
    def create_batch(self, opening, **extra):
        body = {"project_id": self.pid, "opening_litres_raw": opening,
                "opening_state": "measured",
                "event_purpose": "COMMISSIONING_DISCHARGE"}
        body.update(extra)
        return self.call("POST", "/v1/batches", body, token=self.preparer_tok)


class TestRoundTripOverHttp(Pr35HttpFixture):
    def test_a_batch_opening_reads_back_in_both_units(self):
        status, batch = self.create_batch("1,20,000 L")
        self.assertEqual(status, 201, batch)
        opening = batch["opening"]
        self.assertEqual(opening["raw"], "1,20,000 L")
        self.assertEqual(opening["litres"], "120000")
        self.assertEqual(opening["kilolitres"], "120")
        self.assertEqual(opening["cubic_metres"], "120")
        self.assertEqual(opening["rendered"]["KL"], "120 kL")
        self.assertEqual(opening["rendered"]["M3"], "120 m\u00b3")
        self.assertEqual(opening["rendered"]["as_given"], "1,20,000 L")
        self.assertTrue(opening["round_trips"])
        status, again = self.call("GET", f"/v1/batches/{batch['id']}",
                                  token=self.preparer_tok)
        self.assertEqual(status, 200, again)
        # Stored, not re-derived from the response that created it.
        self.assertEqual(again["opening_raw"], "1,20,000 L")
        self.assertEqual(again["opening"]["rendered"]["KL"], "120 kL")
        self.assertEqual(again["opening_litres"], "120000")

    def test_western_grouping_is_refused_rather_than_corrected(self):
        status, body = self.create_batch("1,200,000 L")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "VALIDATION_FAILED")
        self.assertIn("grouping", body["message"].lower())
        status, body = self.create_batch("120,000 L")
        self.assertEqual(status, 422, body)
        self.assertIn("grouping", body["message"].lower())

    def test_a_daily_rate_is_not_substituted_for_an_opening_volume(self):
        status, body = self.create_batch("120 KLD")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "RATE_IS_NOT_A_QUANTITY")
        self.assertEqual(body["rate_unit"], "KLD")
        self.assertEqual(body["raw"], "120 KLD")
        self.assertIn("window", body["message"].lower())

    def test_a_rate_quantity_in_an_execution_report_is_refused(self):
        status, batch = self.create_batch("12 kL")
        self.assertEqual(status, 201, batch)
        rev = batch["revisions"][0]["id"]
        status, body = self.call(
            "POST", f"/v1/batches/{batch['id']}/execution-reports",
            {"revision_id": rev, "bucket": "NETWORK_MOVEMENT",
             "started_at": "2026-10-08T00:10:00+05:30",
             "quantity_raw": "120 KLD", "source_ref": "RATE-HTTP-1",
             "quantity_basis": "Meter (fictional)",
             "operator_ref": "Operator (fictional)"},
            token=self.preparer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "RATE_IS_NOT_A_QUANTITY")


class TestLocalWindowOverHttp(Pr35HttpFixture):
    def test_a_midnight_past_report_is_filed_on_its_local_day(self):
        status, batch = self.create_batch("12 kL")
        self.assertEqual(status, 201, batch)
        rev = batch["revisions"][0]["id"]
        status, report = self.call(
            "POST", f"/v1/batches/{batch['id']}/execution-reports",
            {"revision_id": rev, "bucket": "NETWORK_MOVEMENT",
             "started_at": "2026-10-08T00:10:00+05:30",
             "ended_at": "2026-10-08T00:40:00+05:30",
             "quantity_raw": "120 kL", "source_ref": "MIDNIGHT-HTTP-1",
             "quantity_basis": "Meter (fictional)",
             "operator_ref": "Operator (fictional)"},
            token=self.preparer_tok)
        self.assertEqual(status, 201, report)
        window = report["reporting_window"]
        self.assertEqual(window["day"], "2026-10-08")
        self.assertEqual(window["start_utc"], "2026-10-07T18:30:00Z")
        self.assertEqual(window["end_utc"], "2026-10-08T18:30:00Z")
        self.assertEqual(window["time_zone"], "Asia/Kolkata")
        self.assertFalse(window["crosses_local_day"])
        self.assertEqual(report["started_at"], "2026-10-07T18:40:00Z")
        self.assertEqual(report["started_at_ist"], "08 Oct 2026 00:10 IST")
        self.assertEqual(report["quantity"]["rendered"]["L"], "1,20,000 L")
        self.assertEqual(report["quantity"]["rendered"]["KL"], "120 kL")
        status, listed = self.call(
            "GET", f"/v1/batches/{batch['id']}/execution-reports",
            token=self.preparer_tok)
        self.assertEqual(status, 200, listed)
        row = listed["items"][0]
        self.assertEqual(row["reporting_window"]["day"], "2026-10-08")
        self.assertEqual(row["started_at_ist"], "08 Oct 2026 00:10 IST")


if __name__ == "__main__":
    unittest.main()
