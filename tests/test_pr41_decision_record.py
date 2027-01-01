"""PR-41: the minimum production decision record, and gate evidence by owner.

Two claims are under test.

First, the record: one row per required decision carrying thirteen fields, each
row referencing the same current proposal or an explicitly applicable standing
determination, and a single mandatory row with unknown status withholding the
external summary.  The PRD's own example is the sharpest test — a current site
consent, a network agreement and a missing receiver obligation must sit beside
each other, and the next task must belong to the reviewer who can verify
*receiver* scope, not to whoever can upload the site consent again.

Second, the gates: G1–G5, each signed by the role accountable for it, with the
required record enumerated, one person unable to be two signatures, a new state
forcing A14–A21 again, and a new project inheriting structure but never a prior
site's discharge permissions.
"""
import unittest

from app import cases, decision_record as dr, discovery, projects, submissions
from app.errors import ApiError
from app.seed import (ASHA, DEV_ORG, EPC_ORG, FARAH, KABIR, MEERA, NIKHIL,
                      ROHAN, UTIL_ORG)
from tests import clock
from tests.support import (actor, complete_next_project,
                           complete_shadow_observation, complete_signed_history,
                           complete_workflow, project_id, seeded_store)

#: The decision record's whole point is that a row is CURRENT or it is not, so its window
#: must contain *now* — the one thing a literal date cannot promise (PR-70).
CURRENT_FROM, CURRENT_TO = clock.open_window()
EXPIRED_FROM, EXPIRED_TO = clock.expired_window()

DEST = "Utility review desk (fictional)"
DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


class RecordFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.records = actor(self.store, KABIR)
        self.officer = actor(self.store, MEERA)
        self.preparer = actor(self.store, ASHA)
        self.signatory = actor(self.store, NIKHIL)
        self.pid = project_id(self.store)
        self.batch_id = self.store.q1("SELECT id FROM batches LIMIT 1")["id"]
        self.proposal = dr.current_proposal(self.store, self.batch_id)["id"]
        self.verified_doc = self.store.q1(
            "SELECT id FROM evidence_docs WHERE verified=1 ORDER BY created_at, rowid"
        )["id"]

    def row(self, obligation="site", role="consent_holder", decision_type="CONSENT",
            **kw):
        args = {"batch_id": self.batch_id, "obligation": obligation,
                "legal_entity_org_id": DEV_ORG, "acting_role": role,
                "decision_type": decision_type, "source_kind": "evidence_doc",
                "source_id": self.verified_doc,
                "clause_ref": "Condition 4 (fictional)",
                "reporting_basis": "monthly kL, IST reporting window",
                "effective_from": CURRENT_FROM,
                "effective_to": CURRENT_TO,
                "receiver_evidence_mode": "NONE_RECORDED",
                "parcel_ref": "PARCEL-1 (fictional)",
                "revision_id": self.proposal}
        args.update(kw)
        return dr.record_row(self.store, self.reviewer, **args)

    def example(self):
        """The PRD's example: site consent and network agreement, no receiver."""
        self.row("site", "consent_holder", "CONSENT")
        self.row("network", "network_controller", "NETWORK_AGREEMENT",
                 legal_entity_org_id=UTIL_ORG)


class TestOneRowPerRequiredDecision(RecordFixture):
    def test_the_required_decisions_are_site_network_and_destination(self):
        self.assertEqual(dr.REQUIRED_DECISIONS, ("site", "network", "destination"))

    def test_an_empty_case_still_produces_one_row_per_decision(self):
        record = dr.minimum_record(self.store, self.admin, self.batch_id)
        self.assertEqual(len(record["rows"]), 3)
        self.assertEqual([row["obligation"] for row in record["rows"]],
                         ["site", "network", "destination"])
        self.assertTrue(all(row["status"] == "UNKNOWN" for row in record["rows"]))
        self.assertEqual(record["missing"], ["site", "network", "destination"])
        self.assertFalse(record["complete"])

    def test_every_row_carries_the_thirteen_fields(self):
        self.assertEqual(len(dr.RECORD_FIELDS), 13)
        row = self.row()
        for field in dr.RECORD_FIELDS:
            self.assertIn(field, row, field)
        self.assertEqual(row["fields_recorded"], 13)
        self.assertEqual(row["legal_entity"]["organisation_id"], DEV_ORG)
        self.assertEqual(row["acting_role"], "consent_holder")
        self.assertEqual(row["decision_type"], "CONSENT")
        self.assertEqual(row["verified_source"]["id"], self.verified_doc)
        self.assertTrue(row["verified_source"]["verified"])
        self.assertEqual(row["controlling_clause"], "Condition 4 (fictional)")
        self.assertEqual(row["physical_scope"]["parcel_ref"], "PARCEL-1 (fictional)")
        self.assertEqual(row["reporting_basis"], "monthly kL, IST reporting window")
        self.assertEqual(row["effective_time"]["from"], CURRENT_FROM)
        self.assertEqual(row["current_validity"], "CURRENT")
        self.assertEqual(row["open_conditions"], [])
        self.assertEqual(row["receiver_evidence_mode"], "NONE_RECORDED")
        self.assertEqual(row["status_reason"], "EVIDENCE_ON_FILE_AND_CURRENT")
        self.assertEqual(row["next_reviewer"], "ehs_lead")

    def test_a_row_needs_a_reference_to_the_proposal_or_a_standing_basis(self):
        with self.assertRaises(ApiError) as ctx:
            self.row(revision_id=None)
        self.assertEqual(ctx.exception.code, "REFERENCE_REQUIRED")
        self.assertEqual(ctx.exception.extra["current_proposal"], self.proposal)

    def test_a_row_against_an_older_revision_is_refused_as_not_current(self):
        with self.assertRaises(ApiError) as ctx:
            self.row(revision_id="REV-OLD")
        self.assertEqual(ctx.exception.code, "PROPOSAL_NOT_CURRENT")

    def test_a_row_citing_both_a_proposal_and_a_standing_basis_is_refused(self):
        determination = dr.declare_standing_determination(
            self.store, self.admin, project_id=self.pid, obligation="site",
            issuer_org_id=EPC_ORG, reference="Standing site basis (fictional)",
            clause_ref="Clause 3 (fictional)", decision_type="CONSENT",
            valid_from=CURRENT_FROM, valid_to=CURRENT_TO,
            parcel_ref="PARCEL-1 (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self.row(standing_determination_id=determination["determination_id"])
        self.assertEqual(ctx.exception.code, "REFERENCE_AMBIGUOUS")

    def test_an_unverified_source_proves_a_claim_not_a_decision(self):
        unverified = self.store.q1(
            "SELECT id FROM evidence_docs WHERE verified=0 LIMIT 1")["id"]
        with self.assertRaises(ApiError) as ctx:
            self.row(source_id=unverified)
        self.assertEqual(ctx.exception.code, "SOURCE_NOT_VERIFIED")
        self.assertEqual(ctx.exception.extra["detail"], "unverified")

    def test_a_row_must_name_its_physical_scope(self):
        with self.assertRaises(ApiError) as ctx:
            self.row(parcel_ref="")
        self.assertEqual(ctx.exception.code, "PHYSICAL_SCOPE_MISSING")

    def test_unknown_vocabulary_is_refused_with_the_allowed_list(self):
        for kw, code in (({"obligation": "transport"}, "OBLIGATION_UNKNOWN"),
                         ({"decision_type": "VIBES"}, "DECISION_TYPE_UNKNOWN"),
                         ({"receiver_evidence_mode": "TELEPATHY"},
                          "RECEIVER_MODE_UNKNOWN"),
                         ({"acting_role": "wizard"}, "ACTING_ROLE_UNKNOWN"),
                         ({"legal_entity_org_id": "ORG-GHOST"},
                          "LEGAL_ENTITY_UNKNOWN"),
                         ({"source_kind": "scroll"}, "SOURCE_KIND_UNKNOWN")):
            with self.subTest(code=code):
                with self.assertRaises(ApiError) as ctx:
                    self.row(**kw)
                self.assertEqual(ctx.exception.code, code)

    def test_open_conditions_make_a_row_conditional_not_approved(self):
        row = self.row(conditions=[{"code": "FLOW_METER", "met": False,
                                    "detail": "Meter to be installed (fictional)"}])
        self.assertEqual(row["status"], "CONDITIONAL")
        self.assertEqual(row["status_reason"], "OPEN_CONDITIONS")
        self.assertEqual(len(row["open_conditions"]), 1)

    def test_a_row_whose_window_has_passed_is_not_current(self):
        row = self.row(effective_from=EXPIRED_FROM,
                       effective_to=EXPIRED_TO)
        self.assertEqual(row["current_validity"], "EXPIRED")
        self.assertEqual(row["status"], "NOT_CURRENT")

    def test_a_later_row_supersedes_the_earlier_one_and_both_are_kept(self):
        first = self.row()
        second = self.row(clause_ref="Condition 9 (fictional)")
        rows = dr.rows(self.store, self.admin, self.batch_id,
                       include_superseded=True)
        by_id = {row["row_id"]: row for row in rows}
        self.assertEqual(by_id[first["row_id"]]["superseded_by"], second["row_id"])
        current = dr.rows(self.store, self.admin, self.batch_id)
        self.assertEqual([row["row_id"] for row in current], [second["row_id"]])


class TestTheExternalSummary(RecordFixture):
    def test_the_example_shows_approvals_beside_the_missing_receiver(self):
        self.example()
        summary = dr.external_summary(self.store, self.admin, self.batch_id)
        self.assertFalse(summary["positive"])
        self.assertEqual(summary["verdict"], "EXTERNAL_SUMMARY_WITHHELD")
        self.assertEqual(set(summary["approved_rows"]), {"site", "network"})
        self.assertEqual([row["obligation"] for row in summary["blocking_rows"]],
                         ["destination"])
        text = summary["summary"]
        self.assertIn("Site: approved on record", text)
        self.assertIn("Network: approved on record", text)
        self.assertIn("Destination: no record", text)
        self.assertTrue(summary["one_unknown_row_blocks_a_positive_summary"])

    def test_the_next_task_belongs_to_the_receiver_reviewer(self):
        self.example()
        summary = dr.external_summary(self.store, self.admin, self.batch_id)
        destination = [task for task in summary["next_tasks"]
                       if task["obligation"] == "destination"][0]
        self.assertEqual(destination["owner_role"], "destination_operator")
        self.assertEqual(destination["action"], "VERIFY_RECEIVER_SCOPE")
        self.assertIn("a receiver acceptance for this receiving point",
                      destination["satisfied_by"])

    def test_uploading_the_site_consent_again_does_not_close_the_receiver_gap(self):
        self.example()
        before = dr.external_summary(self.store, self.admin, self.batch_id)
        self.row("site", "consent_holder", "CONSENT",
                 clause_ref="Condition 4 restated (fictional)")
        after = dr.external_summary(self.store, self.admin, self.batch_id)
        self.assertEqual(after["approved_rows"], before["approved_rows"])
        self.assertEqual([row["obligation"] for row in after["blocking_rows"]],
                         ["destination"])
        destination = [task for task in after["next_tasks"]
                       if task["obligation"] == "destination"][0]
        self.assertIn("another upload of the site consent",
                      destination["not_satisfied_by"])

    def test_a_receiver_row_is_what_makes_the_summary_positive(self):
        self.example()
        self.row("destination", "destination_operator", "RECEIVER_ACCEPTANCE",
                 legal_entity_org_id=UTIL_ORG,
                 receiver_evidence_mode="RECEIVER_LETTER")
        summary = dr.external_summary(self.store, self.admin, self.batch_id)
        self.assertTrue(summary["positive"])
        self.assertEqual(summary["verdict"], "ALL_REQUIRED_DECISIONS_ON_RECORD")
        self.assertEqual(summary["blocking_rows"], [])
        self.assertEqual(summary["next_tasks"], [])

    def test_a_superseded_approval_does_not_stand_in_for_the_current_one(self):
        self.example()
        self.store.tx().__enter__().execute(
            "UPDATE decision_record_rows SET proposal_revision_id='REV-OLD' "
            "WHERE obligation='site'")
        summary = dr.external_summary(self.store, self.admin, self.batch_id)
        self.assertFalse(summary["positive"])
        self.assertEqual([row["obligation"] for row in summary["blocking_rows"]],
                         ["site", "destination"])
        record = dr.minimum_record(self.store, self.admin, self.batch_id)
        self.assertEqual([row["excluded_reason"] for row in record["excluded_rows"]],
                         ["PROPOSAL_NOT_CURRENT"])

    def test_the_summary_never_becomes_a_permission(self):
        self.example()
        self.row("destination", "destination_operator", "RECEIVER_ACCEPTANCE",
                 legal_entity_org_id=UTIL_ORG)
        summary = dr.external_summary(self.store, self.admin, self.batch_id)
        self.assertIn("not a consent", summary["never_grants_permission"])


class TestTheStandingBasis(RecordFixture):
    def declare(self, **kw):
        args = {"project_id": self.pid, "obligation": "network",
                "issuer_org_id": EPC_ORG,
                "reference": "Standing network basis (fictional)",
                "clause_ref": "Clause 7 (fictional)",
                "decision_type": "NETWORK_AGREEMENT",
                "valid_from": CURRENT_FROM,
                "valid_to": CURRENT_TO,
                "parcel_ref": "PARCEL-1 (fictional)"}
        args.update(kw)
        return dr.declare_standing_determination(self.store, self.admin, **args)

    def test_a_row_may_lean_on_a_standing_basis_that_covers_it(self):
        determination = self.declare()
        row = self.row("network", "network_controller", "NETWORK_AGREEMENT",
                       legal_entity_org_id=EPC_ORG, revision_id=None,
                       standing_determination_id=determination["determination_id"])
        self.assertEqual(row["reference"], "STANDING_DETERMINATION")
        self.assertEqual(row["status"], "APPROVED_ON_RECORD")
        record = dr.minimum_record(self.store, self.admin, self.batch_id)
        self.assertNotIn("network", record["missing"])

    def test_a_standing_basis_that_does_not_cover_the_scope_is_refused(self):
        determination = self.declare()
        with self.assertRaises(ApiError) as ctx:
            self.row("network", "network_controller", "NETWORK_AGREEMENT",
                     legal_entity_org_id=EPC_ORG, revision_id=None,
                     parcel_ref="PARCEL-OTHER (fictional)",
                     standing_determination_id=determination["determination_id"])
        self.assertEqual(ctx.exception.code, "STANDING_NOT_APPLICABLE")
        self.assertIn("STANDING_SCOPE_MISMATCH_PARCEL_REF",
                      ctx.exception.extra["reasons"])

    def test_out_of_window_or_wrong_obligation_are_both_not_applicable(self):
        expired = self.declare(valid_from=EXPIRED_FROM,
                               valid_to=EXPIRED_TO)
        with self.assertRaises(ApiError) as ctx:
            self.row("network", "network_controller", "NETWORK_AGREEMENT",
                     legal_entity_org_id=EPC_ORG, revision_id=None,
                     standing_determination_id=expired["determination_id"])
        self.assertIn("STANDING_OUT_OF_WINDOW", ctx.exception.extra["reasons"])
        wrong = self.declare(obligation="site")
        with self.assertRaises(ApiError) as ctx:
            self.row("network", "network_controller", "NETWORK_AGREEMENT",
                     legal_entity_org_id=EPC_ORG, revision_id=None,
                     standing_determination_id=wrong["determination_id"])
        self.assertIn("STANDING_OBLIGATION_MISMATCH",
                      ctx.exception.extra["reasons"])

    def test_a_determination_needs_a_reference_a_clause_and_an_issuer(self):
        for kw, code in (({"reference": " "}, "MISSING_BASIS"),
                         ({"clause_ref": ""}, "MISSING_BASIS"),
                         ({"issuer_org_id": "ORG-GHOST"}, "LEGAL_ENTITY_UNKNOWN"),
                         ({"decision_type": "VIBES"}, "DECISION_TYPE_UNKNOWN")):
            with self.subTest(code=code):
                with self.assertRaises(ApiError) as ctx:
                    self.declare(**kw)
                self.assertEqual(ctx.exception.code, code)

    def test_determinations_are_listed_per_project(self):
        self.declare()
        items = dr.standing_determinations(self.store, self.admin, self.pid)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["obligation"], "network")


class TestGateEvidenceByOwner(RecordFixture):
    def setUp(self):
        super().setUp()
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG, "delegation_ref": DELEGATION})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": UTIL_ORG,
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": DELEGATION})

    def discovery_record(self, **kw):
        """A discovery record for G1 to cite (PR-42 made that citation mandatory)."""
        if getattr(self, "_discovery", None) is None:
            args = {"project_id": self.pid, "phase": "PHASE-1",
                    "holding_entity_org_id": DEV_ORG, "basis_kind": "INSTRUMENTS",
                    "instrument_ids": [self.store.q1(
                        "SELECT id FROM instruments WHERE "
                        "instrument_status!='cancelled' AND "
                        "superseded_by_instrument_id IS NULL ORDER BY id LIMIT 1"
                    )["id"]],
                    "receiver_mode": "RECEIVER_LETTER",
                    "reporting_route": "INDUSTRIAL_NETWORK",
                    "reporting_route_channel_id": self.store.q1(
                        "SELECT id FROM field_channels WHERE purpose='records' "
                        "ORDER BY id LIMIT 1")["id"]}
            args.update(kw)
            self._discovery = discovery.record_discovery(
                self.store, self.reviewer, **args)
        return self._discovery

    def workflow_record(self):
        """A complete G2 core workflow record to cite (PR-43)."""
        if getattr(self, "_workflow", None) is None:
            self._workflow = complete_workflow(self.store, self.pid, self.batch_id)
        return self._workflow

    def signed_history_record(self):
        """A complete G3 signed-history record to cite (PR-44)."""
        if getattr(self, "_signed_history", None) is None:
            self._signed_history = complete_signed_history(
                self.store, self.pid, self.batch_id)
        return self._signed_history

    def shadow_observation_record(self):
        """A complete G4 shadow-observation record to cite (PR-45)."""
        if getattr(self, "_observation", None) is None:
            self._observation = complete_shadow_observation(
                self.store, self.pid, self.batch_id)
        return self._observation

    def next_project_record(self):
        """A complete G5 next-project record to cite (PR-46)."""
        if getattr(self, "_next_project", None) is None:
            self._next_project = complete_next_project(self.store, self.pid)
        return self._next_project

    def sign(self, gate, who, role=None, items=None, ref=None, release="REL-1",
             evidence_items=None):
        if gate == "G5" and evidence_items is None:
            record = self.next_project_record()
            evidence_items = [{"item": item, "ref": record["record_id"],
                               "kind": "next_project_record"}
                              for item in dr.GATES["G5"]["items"]]
        if gate == "G4" and evidence_items is None:
            record = self.shadow_observation_record()
            evidence_items = [{"item": item, "ref": record["record_id"],
                               "kind": "shadow_observation_record"}
                              for item in dr.GATES["G4"]["items"]]
        if gate == "G3" and evidence_items is None:
            record = self.signed_history_record()
            evidence_items = [{"item": item, "ref": record["record_id"],
                               "kind": "signed_history_record"}
                              for item in dr.GATES["G3"]["items"]]
        if gate == "G2" and evidence_items is None:
            record = self.workflow_record()
            evidence_items = [{"item": item, "ref": record["record_id"],
                               "kind": "workflow_record"}
                              for item in dr.GATES["G2"]["items"]]
        if gate == "G1" and evidence_items is None:
            record = self.discovery_record()
            evidence_items = [{"item": item, "ref": record["record_id"],
                               "kind": "discovery_record"}
                              for item in dr.GATES["G1"]["items"]]
        return dr.record_gate_evidence(
            self.store, who, release_ref=release, gate=gate,
            items=items if items is not None else list(dr.GATES[gate]["items"]),
            evidence_items=evidence_items,
            evidence_ref=ref or f"{gate}-evidence (fictional)",
            signer_role=role, project_id=self.pid)

    def sign_all(self, release="REL-1"):
        self.sign("G1", self.admin, "ehs_lead", release=release)
        self.sign("G1", self.records, "consent_holder", release=release)
        self.sign("G2", self.signatory, "contractor_signatory", release=release)
        self.sign("G2", self.preparer, "contractor_preparer", release=release)
        self.sign("G3", self.records, "records_officer", release=release)
        self.sign("G4", self.admin, "org_admin", release=release)
        self.sign("G4", self.officer, "utility_decision_officer", release=release)
        self.sign("G5", self.officer, "utility_decision_officer", release=release)
        self.sign("G5", self.records, "records_officer", release=release)

    def test_the_five_gates_name_their_reviewers_and_their_records(self):
        definitions = dr.gate_definitions()
        self.assertEqual(list(definitions), ["G1", "G2", "G3", "G4", "G5"])
        self.assertEqual(definitions["G1"]["signers"],
                         ("ehs_lead", "consent_holder"))
        self.assertIn("operative_instruments", definitions["G1"]["items"])
        self.assertIn("a19_result", definitions["G3"]["items"])
        self.assertIn("a20_result", definitions["G4"]["items"])
        self.assertIn("case_counts_by_participation_mode",
                      definitions["G5"]["items"])
        for gate, definition in definitions.items():
            with self.subTest(gate=gate):
                self.assertTrue(definition["accountable"])
                self.assertGreaterEqual(len(definition["items"]), 4)

    def test_a_role_that_is_not_accountable_cannot_sign(self):
        with self.assertRaises(ApiError) as ctx:
            self.sign("G2", self.reviewer)
        self.assertEqual(ctx.exception.code, "GATE_REVIEWER_NOT_ACCOUNTABLE")
        self.assertEqual(ctx.exception.extra["accountable_roles"],
                         ["contractor_signatory", "contractor_preparer"])

    def test_a_gate_cannot_pass_on_a_partial_record(self):
        with self.assertRaises(ApiError) as ctx:
            self.sign("G2", self.signatory, items=["a14_result", "a15_result"])
        self.assertEqual(ctx.exception.code, "GATE_EVIDENCE_INCOMPLETE")
        self.assertIn("field_mappings", ctx.exception.extra["missing"])

    def test_evidence_the_gate_does_not_require_is_refused(self):
        items = list(dr.GATES["G3"]["items"]) + ["vibes"]
        with self.assertRaises(ApiError) as ctx:
            self.sign("G3", self.records, items=items)
        self.assertEqual(ctx.exception.code, "GATE_EVIDENCE_UNRECOGNISED")

    def test_one_person_cannot_be_two_signatures_on_one_gate(self):
        self.sign("G4", self.officer, "utility_decision_officer")
        with self.assertRaises(ApiError) as ctx:
            self.sign("G4", self.officer, "org_admin")
        self.assertEqual(ctx.exception.code, "SAME_PERSON_CANNOT_HOLD_TWO_ROLES")

    def test_a_role_signs_once_and_a_second_person_in_it_is_not_a_second_check(self):
        self.sign("G3", self.records, "records_officer")
        # A second person who also holds the records role signs the same gate:
        # two people in one role are not the control the gate asks for.
        with self.store.tx() as conn:
            from app.util import new_id
            conn.execute(
                "INSERT INTO memberships(id,person_id,organisation_id,role,"
                "created_at) VALUES(?,?,?,?,?)",
                (new_id("MEM"), FARAH, EPC_ORG, "records_officer",
                 "2026-12-27T00:00:00Z"))
        second = actor(self.store, FARAH)
        with self.assertRaises(ApiError) as ctx:
            self.sign("G3", second, "records_officer")
        self.assertEqual(ctx.exception.code, "GATE_ROLE_ALREADY_SIGNED")
        self.assertEqual(ctx.exception.extra["signed_by"], KABIR)
        # And a signer who already signed one role cannot add a second: Meera
        # holds both G4 roles, and one person is not two signatures.
        self.sign("G4", self.officer, "utility_decision_officer")
        with self.assertRaises(ApiError) as ctx:
            self.sign("G4", self.officer, "org_admin")
        self.assertEqual(ctx.exception.code, "SAME_PERSON_CANNOT_HOLD_TWO_ROLES")
        self.assertEqual(ctx.exception.extra["roles"],
                         ["org_admin", "utility_decision_officer"])

    def test_an_independent_records_reviewer_cannot_have_sealed_the_case(self):
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG, "delegation_ref": DELEGATION})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": DELEGATION})
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        revision_id = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=revision_id,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=revision_id, assertion="none")
        submissions.seal_revision(self.store, self.preparer,
                                  revision_id=revision_id, destination=DEST)
        sealed_by = self.store.q1(
            "SELECT sealed_by_person FROM submissions WHERE revision_id=?",
            (revision_id,))["sealed_by_person"]
        # The preparer holds no records role, so the refusal must come from the
        # independence rule itself, not from the role check.
        with self.store.tx() as conn:
            from app.util import new_id
            conn.execute(
                "INSERT INTO memberships(id,person_id,organisation_id,role,"
                "created_at) VALUES(?,?,?,?,?)",
                (new_id("MEM"), sealed_by, EPC_ORG, "records_officer",
                 "2026-12-27T00:00:00Z"))
        sealer = actor(self.store, sealed_by)
        self.assertIn("records_officer", sealer.roles)
        with self.assertRaises(ApiError) as ctx:
            dr.record_gate_evidence(
                self.store, sealer, release_ref="REL-1", gate="G3",
                items=list(dr.GATES["G3"]["items"]),
                evidence_items=[
                    {"item": item, "ref": self.signed_history_record()["record_id"],
                     "kind": "signed_history_record"}
                    for item in dr.GATES["G3"]["items"]],
                evidence_ref="x",
                signer_role="records_officer", project_id=self.pid,
                case_batch_id=batch["id"])
        self.assertEqual(ctx.exception.code, "GATE_SIGNER_IS_RECORDER")

    def test_every_gate_signed_by_its_owner_makes_the_release_ready(self):
        self.sign_all()
        state = dr.release_state(self.store, self.admin, "REL-1")
        self.assertEqual(state["state"], "READY_FOR_RELEASE", state)
        self.assertEqual(state["missing_gates"], [])
        for gate, entry in state["gates"].items():
            with self.subTest(gate=gate):
                self.assertTrue(entry["satisfied"])
                self.assertEqual(entry["unsigned_roles"], [])
                self.assertEqual(entry["missing_items"], [])

    def test_one_unsigned_gate_holds_the_release(self):
        self.sign("G1", self.admin, "ehs_lead")
        state = dr.release_state(self.store, self.admin, "REL-1")
        self.assertEqual(state["state"], "HOLD")
        self.assertIn("G1", state["missing_gates"])
        self.assertEqual(state["gates"]["G1"]["unsigned_roles"],
                         ["consent_holder"])
        self.assertIn("G1", state["summary"])

    def test_a_new_state_stales_the_evidence_and_demands_a14_to_a21(self):
        self.sign_all()
        self.assertEqual(dr.release_state(self.store, self.admin,
                                          "REL-1")["state"],
                         "READY_FOR_RELEASE")
        after = dr.record_release_trigger(
            self.store, self.admin, release_ref="REL-1", trigger="NEW_STATE",
            reason="Activating a second state (fictional)")
        self.assertEqual(after["state"], "HOLD")
        self.assertEqual(sorted(after["missing_gates"]),
                         ["G1", "G2", "G3", "G4", "G5"])
        self.assertTrue(all(entry["stale"] for entry in after["gates"].values()))
        self.assertEqual([item["acceptance"] for item in after["rerun_required"]],
                         ["A14", "A15", "A16", "A17", "A18", "A19", "A20", "A21"])

    def test_a_trigger_needs_a_recognised_kind_and_a_reason(self):
        with self.assertRaises(ApiError) as ctx:
            dr.record_release_trigger(self.store, self.admin,
                                      release_ref="REL-1", trigger="VIBES",
                                      reason="x")
        self.assertEqual(ctx.exception.code, "TRIGGER_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            dr.record_release_trigger(self.store, self.admin,
                                      release_ref="REL-1", trigger="NEW_STATE",
                                      reason=" ")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_an_unknown_gate_is_refused(self):
        with self.assertRaises(ApiError) as ctx:
            dr.record_gate_evidence(self.store, self.admin, release_ref="REL-1",
                                    gate="G9", items=[], evidence_ref="x")
        self.assertEqual(ctx.exception.code, "GATE_UNKNOWN")


class TestA14ToA21AndStructureReuse(RecordFixture):
    def test_the_rerun_matrix_names_eight_acceptances_and_three_triggers(self):
        matrix = dr.rerun_matrix()
        self.assertEqual(sorted(matrix["acceptances"]),
                         ["A14", "A15", "A16", "A17", "A18", "A19", "A20", "A21"])
        self.assertEqual(sorted(matrix["triggers"]),
                         ["MATERIALLY_DIFFERENT_RECEIVER", "NEW_STATE",
                          "RELEASE_CHANGE"])
        self.assertIn("may not inherit a prior site's discharge permissions",
                      matrix["rule"])
        self.assertTrue(all(entry["replay"].startswith("python3 -m app.")
                            for entry in matrix["acceptances"].values()))

    def test_a_new_project_reuses_structure_and_inherits_no_permission(self):
        self.example()
        template = dr.structure_template(self.store, self.admin, self.pid)
        self.assertIn("consent_holder", template["party_roles"])
        self.assertIn("instruments", template["never_reusable"])
        made = dr.create_from_template(self.store, self.admin, template=template,
                                       name="Second site (fictional)",
                                       programme="IN-MH-TTC-DEMO-2")
        self.assertFalse(made["permissions_inherited"])
        self.assertEqual(made["inherited_counts"],
                         {"instruments": 0, "standing_determinations": 0,
                          "decision_record_rows": 0})
        self.assertEqual(made["carried_over"], template["reusable"])

    def test_a_new_project_starts_with_every_decision_missing(self):
        template = dr.structure_template(self.store, self.admin, self.pid)
        made = dr.create_from_template(self.store, self.admin, template=template,
                                       name="Third site (fictional)")
        new_project = made["project"]["id"]
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=new_project,
                                   opening_litres_raw="5 kL",
                                   opening_state="measured")
        record = dr.minimum_record(self.store, self.admin, batch["id"])
        self.assertEqual(record["missing"], ["site", "network", "destination"])
        self.assertFalse(record["complete"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
