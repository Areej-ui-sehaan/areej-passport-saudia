"""PR-60: the field question that can disprove the thesis (Delivery Plan §02).

§02's test, verbatim: *"Ask the commissioning lead for the last three closed-loop flush
records. For each, request a redacted link between the physical system, the identified
route, the documented basis for using it, the party accepting custody and the final
quantity. A team that can already reconstruct all three reliably in minutes may have
little reason to buy."*

The tests hold that this is a **measurement about retrieval**, not a sales verdict:

* five links, four states each — ``MISSING`` (asked, not produced) and ``NOT_ATTEMPTED``
  (never looked) are different answers;
* ``RECONSTRUCTED`` needs a reference a reviewer could follow;
* nothing stores content: a body carrying ``content``/``document``/``file``/``attachment``
  is refused and no column could hold one;
* the documented basis cannot be a published lead (PR-59), and when it names an
  instrument this product holds the probe reports the mismatch instead of editing the
  claim;
* a rate is not a volume (PR-35);
* fewer than three records is ``INCONCLUSIVE`` with the shortfall stated;
* the finding is one of four, and every report says it is not a purchase recommendation.
"""
from __future__ import annotations

import unittest

from app import authority, leads, probe
from app.errors import ApiError
from app.seed import ASHA, FARAH, MEERA, ROHAN
from tests.support import actor, current_version_id, project_id, seeded_store
from tests.test_http_api import HttpFixture

ALL_FIVE = ("PHYSICAL_SYSTEM", "IDENTIFIED_ROUTE", "DOCUMENTED_BASIS",
            "ACCEPTING_PARTY", "FINAL_QUANTITY")


class ProbeFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)     # evidence_record
        self.officer = actor(self.store, MEERA)     # instrument_record
        self.reviewer = actor(self.store, ROHAN)
        self.verifier = actor(self.store, FARAH)
        self.pid = project_id(self.store)
        self.version = current_version_id(self.store)

    def open(self, **kw):
        body = dict(project_id=self.pid,
                    selection_basis="the last three closed-loop flush records",
                    selection_on="2026-12-20",
                    commissioning_lead_ref="LEAD-CONTACT-1 (redacted)")
        body.update(kw)
        return probe.open_probe(self.store, self.preparer, **body)

    def links(self, **overrides):
        base = {
            "PHYSICAL_SYSTEM": {"state": "RECONSTRUCTED", "reference": "TANK-L2"},
            "IDENTIFIED_ROUTE": {"state": "RECONSTRUCTED", "reference": "ROUTE-A"},
            "DOCUMENTED_BASIS": {"state": "RECONSTRUCTED",
                                 "reference": "CTO/NAVI/124 (fictional)"},
            "ACCEPTING_PARTY": {"state": "RECONSTRUCTED",
                                "reference": "PARTY-TTP (redacted)"},
            "FINAL_QUANTITY": {"state": "RECONSTRUCTED", "quantity_raw": "12",
                               "quantity_unit": "kL"},
        }
        base.update(overrides)
        return base

    def record(self, probe_id, **kw):
        body = dict(label="FL-2026-11-02", occurred_on="2026-11-02",
                    minutes_spent=12, links=self.links())
        body.update(kw)
        return probe.record_flush(self.store, self.preparer, probe_id, **body)

    def complete_probe(self, count=3):
        opened = self.open()
        for index in range(count):
            self.record(opened["id"], label=f"FL-2026-11-0{index + 2}",
                        occurred_on=f"2026-11-0{index + 2}", minutes_spent=5,
                        links=self.links())
        return opened

    def instrument(self, **kw):
        body = dict(profile_version_id=self.version,
                    issuer_ref="CTO/NAVI/124 (fictional)", instrument_type="CTO",
                    source_ref="copy (fictional)", validity_mode="fixed",
                    printed_valid_from="2026-01-01", printed_valid_to="2026-12-31")
        body.update(kw)
        return authority.record_instrument(self.store, self.officer, **body)


class TestTheExercise(ProbeFixture):
    def test_the_probe_opens_with_three_records_asked_for(self):
        out = self.open()
        self.assertEqual(out["state"], "OPEN")
        self.assertEqual(out["records_requested"], 3)
        self.assertEqual(out["records_supplied"], 0)
        self.assertEqual(out["shortfall"], 3)
        self.assertTrue(out["not_a_purchase_recommendation"])
        self.assertIn("not a purchase recommendation", out["rule"])

    def test_the_selection_and_the_person_asked_are_recorded(self):
        out = self.open()
        self.assertEqual(out["selection_basis"],
                         "the last three closed-loop flush records")
        self.assertEqual(out["selection_on"], "2026-12-20")
        self.assertEqual(out["commissioning_lead_ref"], "LEAD-CONTACT-1 (redacted)")

    def test_the_selection_basis_and_date_are_required(self):
        for field in ("selection_basis", "selection_on"):
            with self.assertRaises(ApiError) as caught:
                self.open(**{field: ""})
            self.assertEqual(caught.exception.status, 422, field)

    def test_opening_is_audited(self):
        out = self.open()
        rows = self.store.q("SELECT payload_json FROM audit_events WHERE "
                            "action='FLUSH_PROBE_OPENED' AND entity_id=?", (out["id"],))
        self.assertEqual(len(rows), 1)
        self.assertIn("last three", rows[0]["payload_json"])

    def test_a_record_later_than_the_selection_cannot_be_one_of_them(self):
        opened = self.open()
        with self.assertRaises(ApiError) as caught:
            self.record(opened["id"], occurred_on="2027-01-05")
        self.assertEqual(caught.exception.code, "RECORD_OUTSIDE_THE_SELECTION")

    def test_a_record_needs_a_label_and_a_date(self):
        opened = self.open()
        for field in ("label", "occurred_on"):
            with self.assertRaises(ApiError):
                self.record(opened["id"], **{field: ""})


class TestTheFiveLinks(ProbeFixture):
    def test_all_five_links_are_read_back_with_their_state(self):
        opened = self.open()
        self.record(opened["id"])
        out = probe.get_probe(self.store, self.preparer, opened["id"])
        record = out["records"][0]
        self.assertEqual(tuple(record["links"]), ALL_FIVE)
        self.assertTrue(all(link["resolved"] for link in record["links"].values()))
        self.assertTrue(record["chain_complete"])
        self.assertEqual(record["links_resolved"], 5)

    def test_missing_and_not_attempted_are_different_answers(self):
        opened = self.open()
        self.record(opened["id"], links=self.links(
            **{"ACCEPTING_PARTY": {"state": "MISSING"},
               "IDENTIFIED_ROUTE": {"state": "NOT_ATTEMPTED"}}))
        record = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        self.assertEqual(record["missing"], ["ACCEPTING_PARTY"])
        self.assertEqual(record["not_attempted"], ["IDENTIFIED_ROUTE"])
        self.assertEqual(record["links_resolved"], 3)
        self.assertFalse(record["chain_complete"])

    def test_a_contested_link_is_not_a_reconstructed_one(self):
        opened = self.open()
        self.record(opened["id"], links=self.links(
            **{"DOCUMENTED_BASIS": {"state": "CONTESTED",
                                    "reference": "CTO/NAVI/124 or 125 (fictional)"}}))
        record = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        self.assertEqual(record["contested"], ["DOCUMENTED_BASIS"])
        self.assertEqual(record["links_resolved"], 4)

    def test_a_link_marked_found_needs_a_reference(self):
        opened = self.open()
        for state in ("RECONSTRUCTED", "CONTESTED"):
            with self.assertRaises(ApiError) as caught:
                self.record(opened["id"], links=self.links(
                    **{"PHYSICAL_SYSTEM": {"state": state, "reference": ""}}))
            self.assertEqual(caught.exception.code, "LINK_NEEDS_A_REFERENCE")

    def test_a_link_state_is_a_vocabulary(self):
        opened = self.open()
        with self.assertRaises(ApiError) as caught:
            self.record(opened["id"], links={"PHYSICAL_SYSTEM": {"state": "PROBABLY"}})
        self.assertEqual(caught.exception.code, "LINK_STATE_UNKNOWN")

    def test_an_unknown_link_is_refused_with_the_list(self):
        opened = self.open()
        with self.assertRaises(ApiError) as caught:
            self.record(opened["id"], links={"PROCESS": {"state": "MISSING"}})
        self.assertEqual(caught.exception.code, "LINK_UNKNOWN")
        self.assertEqual(caught.exception.extra["allowed"], list(ALL_FIVE))

    def test_an_omitted_link_is_not_attempted_rather_than_missing(self):
        opened = self.open()
        self.record(opened["id"], links={"PHYSICAL_SYSTEM": {
            "state": "RECONSTRUCTED", "reference": "TANK-L2"}})
        record = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        self.assertEqual(len(record["not_attempted"]), 4)
        self.assertEqual(record["missing"], [])


class TestRedaction(ProbeFixture):
    def test_a_document_cannot_be_stored(self):
        opened = self.open()
        for key in ("content", "document", "file", "attachment", "upload"):
            with self.assertRaises(ApiError) as caught:
                self.record(opened["id"], extra={key: "…"})
            self.assertEqual(caught.exception.code,
                             "PROBE_STORES_REFERENCES_NOT_DOCUMENTS")
            self.assertIn(key, caught.exception.extra["fields"])

    def test_the_stored_record_holds_only_references(self):
        opened = self.open()
        self.record(opened["id"])
        row = dict(self.store.q1("SELECT * FROM flush_probe_records WHERE probe_id=?",
                                 (opened["id"],)))
        self.assertTrue(row["redacted"] if "redacted" in row else True)
        for key in row:
            self.assertNotIn("content", key)
            self.assertNotIn("document", key)
            self.assertNotIn("attachment", key)
        public = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        self.assertTrue(public["redacted"])
        self.assertEqual(set(public["links"]) , set(ALL_FIVE))

    def test_the_report_says_so_in_words(self):
        opened = self.complete_probe()
        out = probe.report(self.store, self.preparer, opened["id"])
        self.assertIn("redacted reference", out["discipline"])


class TestTheBasisLink(ProbeFixture):
    def test_a_published_lead_cannot_be_the_documented_basis(self):
        opened = self.open()
        lead = leads.record_lead(
            self.store, self.preparer, project_id=self.pid,
            publisher="MPCB (fictional)", title="minutes (fictional)",
            retrieved_from="https://mpcb.example/x.pdf", retrieved_at="2026-12-20",
            establishes="a development was discussed",
            does_not_establish="that it discharges anywhere")
        with self.assertRaises(ApiError) as caught:
            self.record(opened["id"], basis_lead_id=lead["id"])
        self.assertEqual(caught.exception.code, "LEAD_CANNOT_FILL_THE_BASIS_LINK")
        self.assertEqual(caught.exception.extra["lead_id"], lead["id"])
        self.assertIn("SUPPLY_THE_OPERATIVE_ORDER", caught.exception.next_actions)

    def test_an_instrument_that_had_expired_does_not_reconstruct_the_link(self):
        opened = self.open()
        old = self.instrument(printed_valid_from="2024-01-01",
                              printed_valid_to="2024-12-31")
        self.record(opened["id"], basis_instrument_id=old["id"])
        record = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        self.assertEqual(record["basis_check"]["state"], "NOT_VALID_ON_DATE")
        self.assertFalse(record["links"]["DOCUMENTED_BASIS"]["resolved"])
        self.assertEqual(record["links_resolved"], 4)
        self.assertIn("expired", record["basis_check"]["means"])

    def test_an_instrument_in_force_confirms_the_link(self):
        opened = self.open()
        current = self.instrument()
        self.record(opened["id"], basis_instrument_id=current["id"])
        record = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        self.assertEqual(record["basis_check"]["state"], "VALID_ON_DATE")
        self.assertTrue(record["links"]["DOCUMENTED_BASIS"]["resolved"])

    def test_a_basis_this_product_does_not_hold_is_reported_as_unchecked(self):
        opened = self.open()
        self.record(opened["id"])
        record = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        self.assertEqual(record["basis_check"]["state"], "NOT_CHECKED")
        self.assertIn("neither confirms nor disputes", record["basis_check"]["means"])

    def test_an_unknown_instrument_is_concealed(self):
        opened = self.open()
        with self.assertRaises(ApiError) as caught:
            self.record(opened["id"], basis_instrument_id="INS-NOPE")
        self.assertEqual(caught.exception.status, 404)


class TestTheFinalQuantity(ProbeFixture):
    def test_a_volume_with_a_unit_is_the_link(self):
        opened = self.open()
        self.record(opened["id"])
        record = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        quantity = record["links"]["FINAL_QUANTITY"]["quantity"]
        self.assertEqual(quantity["unit"], "KL")
        self.assertEqual(quantity["litres"], "12000")

    def test_a_rate_is_refused(self):
        opened = self.open()
        for unit in ("KLD", "CMD", "MLD"):
            with self.assertRaises(ApiError) as caught:
                self.record(opened["id"], links=self.links(
                    FINAL_QUANTITY={"state": "RECONSTRUCTED",
                                    "quantity_raw": "600", "quantity_unit": unit}))
            self.assertEqual(caught.exception.code,
                             "QUANTITY_IS_A_RATE_NOT_A_VOLUME")
            self.assertEqual(caught.exception.extra["rate_unit"], unit.upper())

    def test_an_unreadable_quantity_is_refused(self):
        opened = self.open()
        with self.assertRaises(ApiError) as caught:
            self.record(opened["id"], links=self.links(
                FINAL_QUANTITY={"state": "RECONSTRUCTED",
                                "quantity_raw": "about a tanker",
                                "quantity_unit": ""}))
        self.assertEqual(caught.exception.code, "QUANTITY_NOT_READABLE")

    def test_a_missing_quantity_needs_no_value(self):
        opened = self.open()
        self.record(opened["id"], links=self.links(
            FINAL_QUANTITY={"state": "MISSING"}))
        record = probe.get_probe(self.store, self.preparer, opened["id"])["records"][0]
        self.assertIsNone(record["links"]["FINAL_QUANTITY"]["quantity"])
        self.assertEqual(record["links_resolved"], 4)


class TestTheFinding(ProbeFixture):
    def test_all_three_reconstructed_is_no_reconstruction_difficulty(self):
        opened = self.complete_probe()
        out = probe.report(self.store, self.preparer, opened["id"])
        self.assertEqual(out["finding"], "NO_RECONSTRUCTION_DIFFICULTY")
        self.assertEqual(out["totals"]["links_resolved"], 15)
        self.assertEqual(out["totals"]["records_complete"], 3)
        self.assertEqual(out["totals"]["minutes_total"], 15)
        self.assertIn("not about whether this product is needed", out["means"])

    def test_one_complete_record_is_partial(self):
        opened = self.open()
        self.record(opened["id"])
        self.record(opened["id"], label="FL-2", occurred_on="2026-11-03",
                    links=self.links(**{"ACCEPTING_PARTY": {"state": "MISSING"}}))
        self.record(opened["id"], label="FL-3", occurred_on="2026-11-04",
                    links=self.links(**{"IDENTIFIED_ROUTE": {"state": "MISSING"}}))
        out = probe.report(self.store, self.preparer, opened["id"])
        self.assertEqual(out["finding"], "PARTIAL_RECONSTRUCTION")
        self.assertEqual(out["totals"]["records_complete"], 1)
        self.assertEqual(len(out["unresolved"]), 2)

    def test_no_complete_record_is_reconstruction_failed(self):
        opened = self.open()
        for index in range(3):
            self.record(opened["id"], label=f"FL-{index}",
                        occurred_on=f"2026-11-0{index + 2}",
                        links=self.links(**{"ACCEPTING_PARTY": {"state": "MISSING"}}))
        out = probe.report(self.store, self.preparer, opened["id"])
        self.assertEqual(out["finding"], "RECONSTRUCTION_FAILED")
        self.assertIn("No record out of 3", out["means"])

    def test_fewer_than_three_records_is_inconclusive_with_the_shortfall(self):
        opened = self.open()
        self.record(opened["id"])
        self.record(opened["id"], label="FL-2", occurred_on="2026-11-03")
        out = probe.report(self.store, self.preparer, opened["id"])
        self.assertEqual(out["finding"], "INCONCLUSIVE")
        self.assertEqual(out["shortfall"], 1)
        self.assertEqual(out["totals"]["links_resolved"], 10)
        self.assertIn("2 of the 3", out["means"])

    def test_a_probe_with_no_records_is_inconclusive_not_a_failure(self):
        opened = self.open()
        out = probe.report(self.store, self.preparer, opened["id"])
        self.assertEqual(out["finding"], "INCONCLUSIVE")
        self.assertEqual(out["records_supplied"], 0)
        self.assertIn("No flush record was produced", out["means"])

    def test_every_report_refuses_to_recommend_a_purchase(self):
        opened = self.complete_probe()
        for out in (probe.report(self.store, self.preparer, opened["id"]),
                    probe.list_probes(self.store, self.preparer, self.pid),
                    probe.project_report(self.store, self.preparer, self.pid)):
            self.assertTrue(out["not_a_purchase_recommendation"])
            self.assertIn("not a purchase recommendation", out["rule"])

    def test_the_per_link_counts_add_up(self):
        opened = self.complete_probe()
        self.record(opened["id"], label="FL-4", occurred_on="2026-11-09",
                    links=self.links(**{"DOCUMENTED_BASIS": {"state": "MISSING"}}))
        out = probe.report(self.store, self.preparer, opened["id"])
        for link, counts in out["by_link"].items():
            self.assertEqual(sum(counts.values()), 4, link)
        self.assertEqual(out["by_link"]["DOCUMENTED_BASIS"]["MISSING"], 1)
        self.assertEqual(out["by_link"]["PHYSICAL_SYSTEM"]["RECONSTRUCTED"], 4)

    def test_an_unmeasured_record_is_counted_rather_than_assumed(self):
        opened = self.open()
        self.record(opened["id"], minutes_spent=None)
        out = probe.report(self.store, self.preparer, opened["id"])
        self.assertIsNone(out["totals"]["minutes_total"])
        self.assertEqual(out["totals"]["minutes_unmeasured"], 1)

    def test_negative_or_fractional_minutes_are_refused(self):
        opened = self.open()
        for value in (-1, "twelve"):
            with self.assertRaises(ApiError):
                self.record(opened["id"], minutes_spent=value)


class TestClosing(ProbeFixture):
    def test_closing_returns_the_report_and_freezes_the_probe(self):
        opened = self.complete_probe()
        out = probe.close_probe(self.store, self.preparer, opened["id"])
        self.assertEqual(out["state"], "CLOSED")
        self.assertEqual(out["finding"], "NO_RECONSTRUCTION_DIFFICULTY")
        with self.assertRaises(ApiError) as caught:
            self.record(opened["id"], occurred_on="2026-11-20")
        self.assertEqual(caught.exception.code, "PROBE_CLOSED")

    def test_a_second_close_is_refused(self):
        opened = self.complete_probe()
        probe.close_probe(self.store, self.preparer, opened["id"])
        with self.assertRaises(ApiError) as caught:
            probe.close_probe(self.store, self.preparer, opened["id"])
        self.assertEqual(caught.exception.code, "PROBE_ALREADY_CLOSED")

    def test_a_probe_with_no_records_cannot_be_closed(self):
        opened = self.open()
        with self.assertRaises(ApiError) as caught:
            probe.close_probe(self.store, self.preparer, opened["id"])
        self.assertEqual(caught.exception.code, "PROBE_HAS_NO_RECORDS")

    def test_closing_is_audited(self):
        opened = self.complete_probe()
        probe.close_probe(self.store, self.preparer, opened["id"])
        rows = self.store.q("SELECT payload_json FROM audit_events WHERE "
                            "action='FLUSH_PROBE_CLOSED' AND entity_id=?",
                            (opened["id"],))
        self.assertEqual(len(rows), 1)
        self.assertIn("3", rows[0]["payload_json"])

    def test_an_unknown_probe_is_concealed(self):
        for fn in (lambda: probe.get_probe(self.store, self.preparer, "PRB-NOPE"),
                   lambda: probe.report(self.store, self.preparer, "PRB-NOPE")):
            with self.assertRaises(ApiError) as caught:
                fn()
            self.assertEqual(caught.exception.status, 404)


class TestListing(ProbeFixture):
    def test_the_listing_carries_each_probe_finding(self):
        self.complete_probe()
        out = probe.list_probes(self.store, self.preparer, self.pid)
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["by_finding"]["NO_RECONSTRUCTION_DIFFICULTY"], 1)
        self.assertEqual(out["probes"][0]["links_total"], 15)

    def test_the_listing_filters_by_state(self):
        opened = self.complete_probe()
        probe.close_probe(self.store, self.preparer, opened["id"])
        self.open(selection_basis="the last three before that")
        self.assertEqual(probe.list_probes(self.store, self.preparer, self.pid,
                                           state="OPEN")["count"], 1)
        self.assertEqual(probe.list_probes(self.store, self.preparer, self.pid,
                                           state="CLOSED")["count"], 1)
        with self.assertRaises(ApiError):
            probe.list_probes(self.store, self.preparer, self.pid, state="FINISHED")

    def test_the_project_report_rolls_the_probes_up(self):
        first = self.complete_probe()
        probe.close_probe(self.store, self.preparer, first["id"])
        second = self.open(selection_basis="the three before those")
        self.record(second["id"], links=self.links(
            **{"ACCEPTING_PARTY": {"state": "MISSING"}}))
        out = probe.project_report(self.store, self.preparer, self.pid)
        self.assertEqual(out["probes"], 2)
        self.assertEqual(out["by_finding"]["NO_RECONSTRUCTION_DIFFICULTY"], 1)
        self.assertEqual(out["links_total"], 20)
        self.assertEqual(out["links_resolved"], 19)

    def test_a_project_with_no_probes_is_zero_not_missing(self):
        out = probe.project_report(self.store, self.preparer, self.pid)
        self.assertEqual(out["probes"], 0)
        self.assertEqual(set(out["by_finding"].values()), {0})


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.preparer = actor(self.store, ASHA)
        self.pid = project_id(self.store)
        self.token = self.dev_token(ASHA, "ORG-EPC-DEMO")

    def _open(self, **kw):
        body = dict(selection_basis="the last three closed-loop flush records",
                    selection_on="2026-12-20",
                    commissioning_lead_ref="LEAD-CONTACT-1 (redacted)")
        body.update(kw)
        status, out = self.call("POST", f"/v1/projects/{self.pid}/flush-probes",
                                body, token=self.token)
        self.assertEqual(status, 201, out)
        return out

    def _links(self, **overrides):
        base = {
            "PHYSICAL_SYSTEM": {"state": "RECONSTRUCTED", "reference": "TANK-L2"},
            "IDENTIFIED_ROUTE": {"state": "RECONSTRUCTED", "reference": "ROUTE-A"},
            "DOCUMENTED_BASIS": {"state": "RECONSTRUCTED",
                                 "reference": "CTO/NAVI/124 (fictional)"},
            "ACCEPTING_PARTY": {"state": "RECONSTRUCTED",
                                "reference": "PARTY-TTP (redacted)"},
            "FINAL_QUANTITY": {"state": "RECONSTRUCTED", "quantity_raw": "12",
                               "quantity_unit": "kL"},
        }
        base.update(overrides)
        return base

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-64"))

    def test_open_record_and_read_back(self):
        opened = self._open()
        status, body = self.call(
            "POST", f"/v1/flush-probes/{opened['id']}/records",
            {"label": "FL-1", "occurred_on": "2026-11-02", "minutes_spent": 9,
             "links": self._links()}, token=self.token)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["records_supplied"], 1)
        status, one = self.call("GET", f"/v1/flush-probes/{opened['id']}",
                                token=self.token)
        self.assertEqual(status, 200, one)
        record = one["records"][0]
        self.assertTrue(record["chain_complete"])
        self.assertEqual(record["minutes_spent"], 9)

    def test_the_report_and_the_close_over_http(self):
        opened = self._open()
        for index in range(3):
            self.call("POST", f"/v1/flush-probes/{opened['id']}/records",
                      {"label": f"FL-{index}", "occurred_on": f"2026-11-0{index + 2}",
                       "minutes_spent": 4, "links": self._links()}, token=self.token)
        status, report = self.call("GET", f"/v1/flush-probes/{opened['id']}/report",
                                   token=self.token)
        self.assertEqual((status, report["finding"]),
                         (200, "NO_RECONSTRUCTION_DIFFICULTY"))
        status, closed = self.call("POST", f"/v1/flush-probes/{opened['id']}/close",
                                   {}, token=self.token)
        self.assertEqual((status, closed["state"]), (200, "CLOSED"))
        self.assertFalse(closed["not_a_purchase_recommendation"] is False)

    def test_a_rate_quantity_is_refused_over_http(self):
        opened = self._open()
        status, body = self.call(
            "POST", f"/v1/flush-probes/{opened['id']}/records",
            {"label": "FL-1", "occurred_on": "2026-11-02",
             "links": self._links(FINAL_QUANTITY={
                 "state": "RECONSTRUCTED", "quantity_raw": "600",
                 "quantity_unit": "KLD"})}, token=self.token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "QUANTITY_IS_A_RATE_NOT_A_VOLUME")

    def test_a_document_in_the_body_is_refused_over_http(self):
        opened = self._open()
        status, body = self.call(
            "POST", f"/v1/flush-probes/{opened['id']}/records",
            {"label": "FL-1", "occurred_on": "2026-11-02", "links": self._links(),
             "content": "…"}, token=self.token)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "PROBE_STORES_REFERENCES_NOT_DOCUMENTS")

    def test_the_listing_and_the_project_report_over_http(self):
        self._open()
        status, listing = self.call("GET", f"/v1/projects/{self.pid}/flush-probes",
                                    token=self.token)
        self.assertEqual((status, listing["count"]), (200, 1))
        status, report = self.call(
            "GET", f"/v1/projects/{self.pid}/flush-probes/report", token=self.token)
        self.assertEqual((status, report["probes"]), (200, 1))
        self.assertTrue(report["not_a_purchase_recommendation"])

    def test_an_unknown_probe_is_concealed_over_http(self):
        status, body = self.call("GET", "/v1/flush-probes/PRB-NOPE", token=self.token)
        self.assertEqual((status, body["code"]), (404, "NOT_FOUND"))

    def test_the_surface_needs_a_session(self):
        status, body = self.call("GET", f"/v1/projects/{self.pid}/flush-probes")
        self.assertEqual(status, 401, body)


if __name__ == "__main__":
    unittest.main()
