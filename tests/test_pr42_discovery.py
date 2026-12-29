"""PR-42, G1: the discovery record the gate is signed against.

The PRD's row says G1 needs a *record* — current holding entity, phase,
operative instruments **or** exemption basis, receiver mode and accepted
reporting route — and that the record belongs to the site EHS lead and the
authorised legal reviewer.  Three things follow, and each is under test here.

First, the six facts live in one versioned record, not in a signature's list of
item names: a record is superseded, never edited, and the gate cites it.

Second, "instruments **or** an exemption" is exclusive.  Both is ambiguous, and
neither is a basis of nothing; the branch the row excludes is not a gap either,
so a compliant record does not look incomplete.

Third, a signature that cites nothing, cites a superseded record, or cites a
record missing a fact is refused — the gate cannot assert what the record does
not say.
"""
import unittest

from app import decision_record as dr, discovery, projects
from app.errors import ApiError
from app.seed import DEV_ORG, EPC_ORG, FARAH, KABIR, MEERA, ROHAN, UTIL_ORG
from tests.support import actor, project_id, seeded_store

DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"
DR_G1_RULE = ("A discovery record states what the site is and which basis "
              "applies. It is not a consent and creates no permission.")


class DiscoveryFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.records = actor(self.store, KABIR)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        self.instrument_id = self.store.q1(
            "SELECT id FROM instruments WHERE instrument_status!='cancelled' AND "
            "superseded_by_instrument_id IS NULL ORDER BY id LIMIT 1")["id"]

    def sql(self, statement, params=()):
        with self.store.tx() as conn:
            conn.execute(statement, params)

    def channel(self, purpose="records"):
        return self.store.q1(
            "SELECT id FROM field_channels WHERE purpose=? ORDER BY id LIMIT 1",
            (purpose,))["id"]

    def record(self, **kw):
        args = {"project_id": self.pid, "phase": "PHASE-1",
                "holding_entity_org_id": DEV_ORG, "basis_kind": "INSTRUMENTS",
                "instrument_ids": [self.instrument_id],
                "receiver_mode": "RECEIVER_LETTER",
                "reporting_route": "INDUSTRIAL_NETWORK",
                "reporting_route_channel_id": self.channel()}
        args.update(kw)
        return discovery.record_discovery(self.store, self.reviewer, **args)

    def refusal(self, **kw):
        with self.assertRaises(ApiError) as caught:
            self.record(**kw)
        return caught.exception


class TestTheRecordCarriesTheSixFacts(DiscoveryFixture):
    def test_one_versioned_record_holds_every_fact_g1_asks_for(self):
        record = self.record()
        self.assertEqual(record["version"], 1)
        self.assertTrue(record["current"])
        self.assertIsNone(record["supersedes"])
        self.assertEqual(record["holding_entity"]["organisation_id"], DEV_ORG)
        self.assertEqual(record["phase"], "PHASE-1")
        self.assertEqual(record["basis_kind"], "INSTRUMENTS")
        self.assertEqual(record["items"]["operative_instruments"]["instrument_ids"],
                         [self.instrument_id])
        self.assertEqual(record["receiver_mode"], "RECEIVER_LETTER")
        self.assertEqual(record["reporting_route"]["route"], "INDUSTRIAL_NETWORK")
        self.assertEqual(record["reporting_route"]["channel_id"], self.channel())
        self.assertTrue(record["complete"])
        self.assertEqual(record["missing_items"], [])

    def test_the_branch_the_or_excludes_is_not_a_gap(self):
        record = self.record()
        self.assertIsNone(record["exemption"])
        self.assertIn("operative_instruments", record["applicable_items"])
        self.assertNotIn("exemption_basis", record["applicable_items"])

    def test_an_exemption_basis_records_the_other_branch(self):
        record = self.record(
            basis_kind="EXEMPTION", instrument_ids=[],
            exemption_ref="Exemption EX-77 (fictional)",
            exemption_basis="No industrial effluent is generated at this site "
                            "(fictional)")
        self.assertEqual(record["basis_kind"], "EXEMPTION")
        self.assertIsNone(record["instruments"])
        self.assertEqual(record["exemption"]["exemption_ref"],
                         "Exemption EX-77 (fictional)")
        self.assertTrue(record["complete"])
        self.assertNotIn("operative_instruments", record["applicable_items"])

    def test_a_second_record_supersedes_rather_than_edits_the_first(self):
        first = self.record()
        second = self.record(phase="PHASE-2")
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["supersedes"], first["record_id"])
        stale = self.store.q1("SELECT * FROM discovery_records WHERE id=?",
                              (first["record_id"],))
        self.assertEqual(stale["superseded_by"], second["record_id"])
        current = discovery.current_discovery(self.store, self.reviewer, self.pid)
        self.assertEqual(current["record_id"], second["record_id"])
        history = discovery.discovery_history(self.store, self.reviewer, self.pid)
        self.assertEqual([row["version"] for row in history], [2, 1])
        self.assertFalse([row for row in history if row["version"] == 1][0]
                         ["current"])
        self.assertTrue(history[0]["current"])

    def test_a_record_is_not_a_permission(self):
        record = self.record()
        self.assertIn("not a consent", record["never_grants_permission"])
        self.assertIn("creates no permission",
                      record["never_grants_permission"])
        self.assertEqual(record["never_grants_permission"], DR_G1_RULE)
        template = dr.structure_template(self.store, self.admin, self.pid)
        self.assertNotIn("discovery_records", template.get("reusable", []))

    def test_the_records_role_may_read_a_record_it_may_not_write(self):
        record = self.record()
        snapshot = discovery.discovery_snapshot(self.store, self.records, self.pid)
        self.assertEqual(snapshot["record"]["record_id"], record["record_id"])
        with self.assertRaises(ApiError) as caught:
            discovery.record_discovery(
                self.store, self.records, project_id=self.pid, phase="PHASE-2",
                holding_entity_org_id=DEV_ORG, basis_kind="INSTRUMENTS",
                instrument_ids=[self.instrument_id],
                receiver_mode="RECEIVER_LETTER",
                reporting_route="INDUSTRIAL_NETWORK",
                reporting_route_channel_id=self.channel())
        self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")
        self.assertEqual(len(discovery.discovery_history(
            self.store, self.records, self.pid)), 1)


class TestABasisIsInstrumentsOrAnExemption(DiscoveryFixture):
    def test_an_instruments_basis_naming_no_instrument_is_refused(self):
        error = self.refusal(instrument_ids=[])
        self.assertEqual(error.code, "BASIS_MISSING")
        self.assertEqual(error.status, 422)

    def test_an_instruments_basis_may_not_also_carry_an_exemption(self):
        error = self.refusal(exemption_ref="Exemption EX-77 (fictional)")
        self.assertEqual(error.code, "BASIS_AMBIGUOUS")
        self.assertIn("or", error.message)

    def test_an_exemption_basis_may_not_also_list_instruments(self):
        error = self.refusal(basis_kind="EXEMPTION",
                             exemption_ref="Exemption EX-77 (fictional)",
                             exemption_basis="No effluent is generated (fictional)")
        self.assertEqual(error.code, "BASIS_AMBIGUOUS")

    def test_an_exemption_without_its_reference_is_refused(self):
        error = self.refusal(basis_kind="EXEMPTION", instrument_ids=[],
                             exemption_basis="No effluent is generated (fictional)")
        self.assertEqual(error.code, "BASIS_MISSING")
        self.assertEqual(error.extra["missing_field"], "exemption_ref")

    def test_an_unrecognised_basis_kind_lists_the_two_that_exist(self):
        error = self.refusal(basis_kind="WAIVER")
        self.assertEqual(error.code, "BASIS_KIND_UNKNOWN")
        self.assertEqual(error.extra["allowed"], ["INSTRUMENTS", "EXEMPTION"])

    def test_a_cancelled_instrument_cannot_be_the_operative_basis(self):
        self.sql("UPDATE instruments SET instrument_status='cancelled' "
                           "WHERE id=?", (self.instrument_id,))
        error = self.refusal()
        self.assertEqual(error.code, "INSTRUMENT_NOT_CURRENT")
        self.assertEqual(error.extra["detail"], "cancelled")

    def test_a_superseded_instrument_cannot_be_the_operative_basis(self):
        self.sql(
            "UPDATE instruments SET superseded_by_instrument_id='INS-LATER' "
            "WHERE id=?", (self.instrument_id,))
        error = self.refusal()
        self.assertEqual(error.code, "INSTRUMENT_NOT_CURRENT")
        self.assertEqual(error.extra["detail"], "superseded")

    def test_an_unknown_instrument_does_not_resolve(self):
        error = self.refusal(instrument_ids=["INS-NOT-THERE"])
        self.assertEqual(error.code, "INSTRUMENT_UNKNOWN")


class TestTheOtherFourFactsResolve(DiscoveryFixture):
    def test_an_unknown_holding_entity_is_refused(self):
        error = self.refusal(holding_entity_org_id="ORG-NOT-THERE")
        self.assertEqual(error.code, "HOLDING_ENTITY_UNKNOWN")

    def test_a_missing_phase_is_refused_with_the_field_named(self):
        error = self.refusal(phase="   ")
        self.assertEqual(error.code, "MISSING_BASIS")
        self.assertEqual(error.extra["missing_field"], "phase")

    def test_an_unrecognised_receiver_mode_lists_the_allowed_modes(self):
        error = self.refusal(receiver_mode="ASSUMED")
        self.assertEqual(error.code, "RECEIVER_MODE_UNKNOWN")
        self.assertIn("RECEIVER_LETTER", error.extra["allowed"])

    def test_an_unrecognised_route_lists_the_seven_routes(self):
        error = self.refusal(reporting_route="TRUCKED")
        self.assertEqual(error.code, "REPORTING_ROUTE_UNKNOWN")
        self.assertEqual(len(error.extra["allowed"]), 7)

    def test_a_grievance_mailbox_cannot_carry_the_accepted_route(self):
        error = self.refusal(
            reporting_route_channel_id=self.channel("grievance"))
        self.assertEqual(error.code, "REPORTING_ROUTE_CHANNEL_UNSUITABLE")
        self.assertEqual(error.extra["purpose"], "grievance")
        self.assertEqual(error.extra["allowed"],
                         ["records", "decision", "notification"])

    def test_a_stale_channel_is_not_an_accepted_route(self):
        self.sql(
            "UPDATE field_channels SET checked_at='2020-01-01T00:00:00Z' WHERE id=?",
            (self.channel(),))
        error = self.refusal()
        self.assertEqual(error.code, "REPORTING_ROUTE_STALE")
        self.assertGreater(error.extra["age_days"], 365)

    def test_an_unknown_channel_does_not_resolve(self):
        error = self.refusal(reporting_route_channel_id="FCH-NOT-THERE")
        self.assertEqual(error.code, "REPORTING_ROUTE_CHANNEL_UNKNOWN")


class TestG1SignsTheRecordNotTheItemList(DiscoveryFixture):
    def setUp(self):
        super().setUp()
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG, "delegation_ref": DELEGATION})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": UTIL_ORG,
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": DELEGATION})

    def sign_g1(self, who, role, **kw):
        args = {"release_ref": "REL-G1", "gate": "G1",
                "items": list(dr.GATES["G1"]["items"]),
                "evidence_ref": "G1 evidence (fictional)", "signer_role": role,
                "project_id": self.pid}
        args.update(kw)
        return dr.record_gate_evidence(self.store, who, **args)

    def cite(self, record_id, items=None):
        return [{"item": item, "ref": record_id, "kind": "discovery_record"}
                for item in (items or dr.GATES["G1"]["items"])]

    def test_g1_cannot_be_signed_on_item_names_alone(self):
        with self.assertRaises(ApiError) as caught:
            self.sign_g1(self.admin, "ehs_lead")
        error = caught.exception
        self.assertEqual(error.code, "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(error.extra["required_items"],
                         list(dr.GATES["G1"]["items"]))

    def test_g1_signed_against_the_current_record_carries_its_refs(self):
        record = self.record()
        signed = self.sign_g1(self.admin, "ehs_lead",
                              evidence_items=self.cite(record["record_id"]))
        self.assertEqual(signed["state"], "RECORDED")
        self.assertEqual({entry["ref"] for entry in signed["evidence_items"]},
                         {record["record_id"]})
        self.assertEqual(len(signed["evidence_items"]), 6)
        state = dr.release_state(self.store, self.admin, "REL-G1")
        self.assertEqual({entry["ref"] for entry in state["gates"]["G1"]
                          ["evidence_items"]}, {record["record_id"]})

    def test_g1_citing_a_superseded_record_is_stale(self):
        first = self.record()
        second = self.record(phase="PHASE-2")
        with self.assertRaises(ApiError) as caught:
            self.sign_g1(self.admin, "ehs_lead",
                         evidence_items=self.cite(first["record_id"]))
        error = caught.exception
        self.assertEqual(error.code, "GATE_EVIDENCE_STALE")
        self.assertEqual(error.extra["current_record_id"], second["record_id"])
        self.assertEqual(error.extra["superseded_by"], second["record_id"])

    def test_g1_citing_an_unrecorded_item_is_refused(self):
        record = self.record()
        with self.assertRaises(ApiError) as caught:
            self.sign_g1(self.admin, "ehs_lead",
                         evidence_items=self.cite(record["record_id"],
                                                  ["phase", "receiver_mode"]))
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_INCOMPLETE")
        self.assertIn("current_holding_entity",
                      caught.exception.extra["missing"])

    def test_g1_citing_a_record_that_does_not_exist_is_unresolved(self):
        with self.assertRaises(ApiError) as caught:
            self.sign_g1(self.admin, "ehs_lead",
                         evidence_items=self.cite("DSC-NOT-THERE"))
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_UNRESOLVED")

    def test_g1_citing_an_item_the_gate_does_not_require_is_refused(self):
        record = self.record()
        with self.assertRaises(ApiError) as caught:
            self.sign_g1(self.admin, "ehs_lead",
                         evidence_items=self.cite(record["record_id"],
                                                  ["a20_result"]))
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_UNRECOGNISED")

    def test_an_incomplete_record_cannot_be_signed_for(self):
        # An instruments record whose instruments were cancelled after the fact.
        record = self.record()
        self.sql("UPDATE instruments SET instrument_status='cancelled' "
                           "WHERE id=?", (self.instrument_id,))
        with self.assertRaises(ApiError) as caught:
            self.sign_g1(self.admin, "ehs_lead",
                         evidence_items=self.cite(record["record_id"]))
        self.assertEqual(caught.exception.code, "G1_EVIDENCE_INCOMPLETE_FIELDS")
        self.assertIn("operative_instruments",
                      caught.exception.extra["missing"])

    def test_both_accountable_roles_must_sign(self):
        record = self.record()
        self.sign_g1(self.admin, "ehs_lead",
                     evidence_items=self.cite(record["record_id"]))
        state = dr.release_state(self.store, self.admin, "REL-G1")
        self.assertIn("G1", state["missing_gates"])
        self.assertEqual(state["gates"]["G1"]["unsigned_roles"],
                         ["consent_holder"])
        signed = self.sign_g1(self.records, "consent_holder",
                              evidence_items=self.cite(record["record_id"]))
        self.assertEqual(signed["signer_role"], "consent_holder")
        state = dr.release_state(self.store, self.admin, "REL-G1")
        self.assertNotIn("G1", state["missing_gates"])

    def test_a_records_officer_cannot_record_the_discovery(self):
        with self.assertRaises(ApiError) as caught:
            discovery.record_discovery(
                self.store, self.records, project_id=self.pid, phase="PHASE-1",
                holding_entity_org_id=DEV_ORG, basis_kind="INSTRUMENTS",
                instrument_ids=[self.instrument_id],
                receiver_mode="RECEIVER_LETTER",
                reporting_route="INDUSTRIAL_NETWORK",
                reporting_route_channel_id=self.channel())
        self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")


class TestTheSnapshotNamesTheNextReviewer(DiscoveryFixture):
    def test_with_no_record_the_snapshot_asks_for_one_and_names_the_owner(self):
        snapshot = discovery.discovery_snapshot(self.store, self.reviewer, self.pid)
        self.assertIsNone(snapshot["record"])
        self.assertFalse(snapshot["complete"])
        self.assertEqual(snapshot["missing_items"], list(discovery.G1_ITEM_FIELDS))
        self.assertEqual(snapshot["next_reviewer"], "ehs_lead")
        self.assertEqual(snapshot["next_task"]["action"], "RECORD_THE_DISCOVERY")
        self.assertEqual(snapshot["next_task"]["owner_roles"],
                         ["ehs_lead", "consent_holder"])

    def test_g1_evidence_refuses_while_no_record_exists(self):
        with self.assertRaises(ApiError) as caught:
            discovery.g1_evidence(self.store, self.reviewer, self.pid)
        error = caught.exception
        self.assertEqual(error.code, "G1_RECORD_MISSING")
        self.assertEqual(error.extra["required_items"],
                         list(discovery.G1_ITEM_FIELDS))

    def test_the_snapshot_resolves_each_item_to_the_record(self):
        record = self.record()
        snapshot = discovery.discovery_snapshot(self.store, self.reviewer, self.pid)
        self.assertTrue(snapshot["complete"])
        self.assertIsNone(snapshot["next_reviewer"])
        self.assertIsNone(snapshot["next_task"])
        for item, entry in snapshot["g1_items"].items():
            self.assertTrue(entry["resolved"], item)
            if entry["applicable"]:
                self.assertEqual(entry["ref"], record["record_id"])
            else:
                self.assertIsNone(entry["ref"])
        evidence = discovery.g1_evidence(self.store, self.reviewer, self.pid)
        self.assertEqual(evidence["record_id"], record["record_id"])
        self.assertEqual([item["item"] for item in evidence["items"]],
                         list(discovery.G1_ITEM_FIELDS))
        self.assertEqual(evidence["signers"], ["ehs_lead", "consent_holder"])

    def test_an_unknown_project_is_not_found_rather_than_empty(self):
        with self.assertRaises(ApiError) as caught:
            discovery.discovery_snapshot(self.store, self.reviewer,
                                         "PRJ-NOT-THERE")
        self.assertEqual(caught.exception.code, "NOT_FOUND")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
