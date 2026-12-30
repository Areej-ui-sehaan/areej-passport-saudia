"""PR-44, G3: the signed-history record — A19, a native document, an incomplete
package and a proof history that survives withdrawal.

Four claims are under test.

First, the record **examines** the archive: A19's inventory lists every artefact,
an external artefact's issuer is not its recorder, verification is by somebody
other than the recorder, and an unverified artefact fails rather than passing
quietly.

Second, a native document must be a real container with a certificate chain,
verified by an independent person — a "native document" line with nothing behind
it is what this row exists to stop.

Third, the deliberately incomplete package is a **negative control**: the archive
is built and verified, one file is removed, and the verifier must come back
`INCOMPLETE` naming the file. A check that cannot fail is not a check.

Fourth, a withdrawal is a **new record, not an edit**: the decision stays on file,
its verification stays `verified`, its reliance becomes `withdrawn`, the audit
trail keeps both events, and an archive built afterwards still carries the
decision and the withdrawal and still verifies.

An item that examined nothing blocks the gate (`G3_EVIDENCE_NOT_RUN`) — the
records reviewer cannot attest an archive they never looked at.
"""
import json
import unittest

from app import (cases, decision_record as dr, native_evidence, projects,
                 signed_history, signing, submissions)
from app.errors import ApiError
from app.seed import EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA, UTIL_ORG
from tests.support import (actor, complete_signed_history, project_id,
                           seeded_store)

DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


class SignedHistoryFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.records = actor(self.store, KABIR)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]
        self.revision_id = self.store.q1(
            "SELECT id FROM batch_revisions WHERE batch_id=? ORDER BY revision_no "
            "DESC LIMIT 1", (self.batch_id,))["id"]

    def examine(self, **kw):
        return signed_history.record_signed_history(
            self.store, self.records, project_id=self.pid,
            batch_id=self.batch_id, **kw)

    def repair(self):
        return complete_signed_history(self.store, self.pid, self.batch_id)


class TestA19DescribesTheArchive(SignedHistoryFixture):
    def test_the_inventory_lists_every_artefact_as_its_own_object(self):
        record = self.repair()
        a19 = record["by_item"]["a19_result"]
        self.assertEqual(a19["verdict"], "PASS", a19["failed"])
        self.assertEqual(len([check for check in a19["checks"]
                              if check["name"] == "the_inventory_lists_the_artefact"]),
                         len(a19["refs"]))

    def test_an_unverified_artefact_fails_rather_than_passing_quietly(self):
        record = self.examine()
        a19 = record["by_item"]["a19_result"]
        self.assertEqual(a19["verdict"], "FAIL")
        self.assertIn("every_artefact_is_verified_before_it_is_relied_on",
                      a19["failed"])
        detail = [check["detail"] for check in a19["checks"]
                  if check["name"] ==
                  "every_artefact_is_verified_before_it_is_relied_on"]
        self.assertEqual(detail, ["pending"])

    def test_an_external_artefact_keeps_the_recorder_out_of_the_issuer_seat(self):
        record = self.repair()
        a19 = record["by_item"]["a19_result"]
        external = [check for check in a19["checks"]
                    if check["name"] ==
                    "an_external_artefact_has_an_issuer_that_is_not_its_recorder"]
        self.assertTrue(external)
        self.assertTrue(all(check["ok"] for check in external), external)

    def test_verification_is_by_somebody_other_than_the_recorder(self):
        record = self.repair()
        a19 = record["by_item"]["a19_result"]
        independent = [check for check in a19["checks"]
                       if check["name"] ==
                       "verification_is_by_somebody_other_than_the_recorder"]
        self.assertTrue(independent)
        self.assertTrue(all(check["ok"] for check in independent))

    def test_a_case_with_no_artefact_is_not_a_pass(self):
        empty = projects.create_project(self.store, self.admin,
                                        name="No artefacts (fictional)")
        record = signed_history.record_signed_history(
            self.store, self.admin, project_id=empty["id"])
        self.assertEqual(record["by_item"]["a19_result"]["verdict"],
                         "NOTHING_TO_CHECK")
        self.assertIn("a19_result", record["not_run"])


class TestTheNativeDocumentIsReal(SignedHistoryFixture):
    def test_a_native_container_with_a_chain_verified_independently_passes(self):
        record = self.repair()
        native = record["by_item"]["verified_native_document"]
        self.assertEqual(native["verdict"], "PASS", native["failed"])
        self.assertEqual(native["checked"], 4)

    def test_a_native_document_verified_by_its_recorder_is_refused(self):
        artefact = native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="NATIVE_SIGNED_DOCUMENT",
            issuer_org_id=ISSUER_ORG, issuer_ref="Signed notice (fictional)",
            raw_content=b"native container (fictional) recorder-verified",
            certificate_chain_digest="chain-digest-x",
            media_type="application/pkcs7", batch_revision_id=self.revision_id)
        with self.assertRaises(ApiError) as caught:
            native_evidence.verify_signed_artefact(self.store, self.officer,
                                                   artefact["id"])
        self.assertEqual(caught.exception.code, "VERIFIER_MUST_DIFFER")
        record = self.examine()
        native = record["by_item"]["verified_native_document"]
        self.assertEqual(native["verdict"], "FAIL")
        self.assertIn("an_independent_person_verified_it", native["failed"])

    def test_a_document_without_a_chain_is_not_a_native_container(self):
        artefact = native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="NATIVE_SIGNED_DOCUMENT",
            issuer_org_id=ISSUER_ORG, issuer_ref="Signed notice (fictional)",
            raw_content=b"native container (fictional) no chain",
            media_type="application/pkcs7", batch_revision_id=self.revision_id)
        native_evidence.verify_signed_artefact(self.store, self.records,
                                               artefact["id"])
        record = self.examine()
        native = record["by_item"]["verified_native_document"]
        self.assertEqual(native["verdict"], "FAIL")
        self.assertIn("the_signature_carries_a_certificate_chain",
                      native["failed"])


class TestTheIncompletePackageIsANegativeControl(SignedHistoryFixture):
    def test_the_intact_archive_verifies_and_the_incomplete_one_does_not(self):
        record = self.repair()
        package = record["by_item"]["deliberately_incomplete_package"]
        self.assertEqual(package["verdict"], "PASS", package["failed"])
        self.assertEqual(package["detail"]["intact_outcome"],
                         "VERIFIED_WITHIN_SCOPE")
        self.assertEqual(package["detail"]["tampered_outcome"], "INCOMPLETE")
        self.assertNotEqual(package["detail"]["intact_outcome"],
                            package["detail"]["tampered_outcome"])

    def test_the_missing_file_is_named(self):
        record = self.repair()
        package = record["by_item"]["deliberately_incomplete_package"]
        self.assertTrue(package["detail"]["removed_path"])
        self.assertIn("MISSING_REQUIRED_FILE", package["detail"]["codes"])
        named = [check for check in package["checks"]
                 if check["name"] == "the_missing_file_is_named"][0]
        self.assertTrue(named["ok"], named)

    def test_the_record_keeps_both_outcomes_not_only_the_pass(self):
        record = self.repair()
        package = record["by_item"]["deliberately_incomplete_package"]
        names = {check["name"] for check in package["checks"]}
        self.assertIn("the_complete_archive_verifies", names)
        self.assertIn("the_deliberately_incomplete_archive_does_not_verify_clean",
                      names)
        self.assertEqual(package["ref"], record["package_id"])


class TestTheProofHistorySurvivesWithdrawal(SignedHistoryFixture):
    def test_a_withdrawal_that_was_never_exercised_is_not_a_pass(self):
        record = self.examine()
        item = record["by_item"]["proof_history_survives_withdrawal"]
        self.assertEqual(item["verdict"], "NOTHING_TO_CHECK")
        self.assertIn("a_withdrawal_has_been_exercised", [check["name"]
                                                          for check in item["checks"]])

    def test_the_decision_stays_on_file_with_its_verification_intact(self):
        record = self.repair()
        item = record["by_item"]["proof_history_survives_withdrawal"]
        self.assertEqual(item["verdict"], "PASS", item["failed"])
        decision = self.store.q1("SELECT * FROM decisions WHERE id=?", (
            self.store.q1("SELECT decision_id FROM decision_withdrawals")["decision_id"],))
        self.assertEqual(decision["verification_status"], "verified")
        self.assertEqual(decision["reliance_status"], "withdrawn")

    def test_the_audit_trail_keeps_both_events(self):
        record = self.repair()
        withdrawal_id = record["withdrawal_id"]
        actions = {row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_id IN (?,?)",
            (withdrawal_id, self.store.q1(
                "SELECT decision_id FROM decision_withdrawals")["decision_id"]))}
        self.assertIn("DECISION_WITHDRAWN", actions)
        self.assertIn("DECISION_WITHDRAWAL_VERIFIED", actions)

    def test_the_archive_built_after_the_withdrawal_still_carries_it(self):
        record = self.repair()
        item = record["by_item"]["proof_history_survives_withdrawal"]
        archive = {check["name"]: check for check in item["checks"]}
        self.assertTrue(archive["the_archive_still_carries_the_withdrawn_decision"]
                        ["ok"])
        self.assertTrue(archive["the_archive_shows_the_withdrawal_as_its_own_event"]
                        ["ok"])
        self.assertTrue(archive["the_archive_still_verifies_after_the_withdrawal"]
                        ["ok"])

    def test_a_pending_withdrawal_is_reported_as_unverified(self):
        decision = self.store.q1("SELECT * FROM decisions WHERE is_authorisation=1")
        signing.withdraw_decision(
            self.store, self.officer, decision["id"],
            withdrawal_ref="WD-PENDING (fictional)",
            issuer_org_id=decision["issuer_org_id"],
            reason="Pending verification (fictional)")
        record = self.examine()
        item = record["by_item"]["proof_history_survives_withdrawal"]
        self.assertEqual(item["verdict"], "FAIL")
        self.assertIn("the_withdrawal_is_verified", item["failed"])


class TestTheRecordIsVersioned(SignedHistoryFixture):
    def test_every_item_is_present_in_the_gates_order(self):
        record = self.examine()
        self.assertEqual([entry["item"] for entry in record["items"]],
                         list(dr.GATES["G3"]["items"]))
        self.assertEqual(list(dr.GATES["G3"]["items"]),
                         list(signed_history.G3_ITEMS))

    def test_an_item_that_examined_nothing_blocks_the_gate(self):
        record = self.examine()
        self.assertFalse(record["complete"])
        self.assertEqual(sorted(record["not_run"]),
                         ["proof_history_survives_withdrawal",
                          "verified_native_document"])
        with self.assertRaises(ApiError) as caught:
            signed_history.g3_evidence(self.store, self.records, self.pid)
        self.assertEqual(caught.exception.code, "G3_EVIDENCE_NOT_RUN")
        self.assertIn("verified_native_document",
                      caught.exception.extra["not_run"])

    def test_a_second_record_supersedes_the_first(self):
        first = self.examine()
        second = self.examine()
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["supersedes"], first["record_id"])
        history = signed_history.signed_history_history(self.store, self.records,
                                                        self.pid)
        self.assertEqual([row["version"] for row in history], [2, 1])

    def test_the_records_role_may_record_and_read(self):
        record = self.examine()
        snapshot = signed_history.signed_history_snapshot(
            self.store, self.records, self.pid)
        self.assertEqual(snapshot["record"]["record_id"], record["record_id"])
        self.assertEqual(snapshot["next_reviewer"], "records_officer")

    def test_an_actor_without_the_export_grant_cannot_record(self):
        outsider = actor(self.store, "PER-ASHA-DEMO")
        with self.assertRaises(ApiError) as caught:
            signed_history.record_signed_history(
                self.store, outsider, project_id=self.pid, batch_id=self.batch_id)
        self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")

    def test_a_signed_history_record_is_not_a_permission(self):
        record = self.examine()
        self.assertIn("not a consent", record["never_grants_permission"])
        self.assertIn("discharge permission", record["never_grants_permission"])

    def test_an_unknown_project_is_not_found_rather_than_empty(self):
        with self.assertRaises(ApiError) as caught:
            signed_history.signed_history_snapshot(self.store, self.records,
                                                   "PRJ-NOT-THERE")
        self.assertEqual(caught.exception.code, "NOT_FOUND")


class TestG3SignsTheRecordNotTheItemList(SignedHistoryFixture):
    def setUp(self):
        super().setUp()
        projects.set_party(
            self.store, self.admin, self.pid, "designated_reviewer",
            {"organisation_id": UTIL_ORG, "person_id": KABIR,
             "delegation_ref": DELEGATION})
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead",
                           {"organisation_id": EPC_ORG,
                            "delegation_ref": DELEGATION})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder",
                           {"organisation_id": UTIL_ORG,
                            "delegation_ref": DELEGATION})

    def sign_g3(self, record_id=None, *, who=None, role="records_officer",
                release="REL-G3", case_batch_id=None):
        body = {"release_ref": release, "gate": "G3",
                "items": list(dr.GATES["G3"]["items"]),
                "evidence_ref": "G3 evidence (fictional)", "signer_role": role,
                "project_id": self.pid, "case_batch_id": case_batch_id}
        if record_id is not None:
            body["evidence_items"] = [
                {"item": item, "ref": record_id, "kind": "signed_history_record"}
                for item in dr.GATES["G3"]["items"]]
        return dr.record_gate_evidence(self.store, who or self.records, **body)

    def test_g3_requires_the_records_officer(self):
        record = self.repair()
        with self.assertRaises(ApiError) as caught:
            self.sign_g3(record["record_id"], who=self.admin, role="org_admin")
        self.assertEqual(caught.exception.code, "GATE_REVIEWER_NOT_ACCOUNTABLE")
        self.assertEqual(caught.exception.extra["accountable_roles"],
                         ["records_officer"])

    def test_g3_cannot_be_signed_on_item_names_alone(self):
        with self.assertRaises(ApiError) as caught:
            self.sign_g3(None)
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(caught.exception.extra["required_items"],
                         list(dr.GATES["G3"]["items"]))

    def test_a_record_that_examined_nothing_cannot_be_cited(self):
        record = self.examine()
        with self.assertRaises(ApiError) as caught:
            self.sign_g3(record["record_id"])
        self.assertEqual(caught.exception.code, "G3_EVIDENCE_NOT_RUN")
        self.assertEqual(caught.exception.extra["owners"], ["records_officer"])

    def test_a_failing_record_cannot_be_cited(self):
        native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="NATIVE_SIGNED_DOCUMENT",
            issuer_org_id=ISSUER_ORG, issuer_ref="Signed notice (fictional)",
            raw_content=b"native container (fictional) failing",
            media_type="application/pkcs7", batch_revision_id=self.revision_id)
        record = self.repair()
        with self.assertRaises(ApiError) as caught:
            self.sign_g3(record["record_id"])
        self.assertEqual(caught.exception.code, "G3_EVIDENCE_INCOMPLETE")
        self.assertIn("verified_native_document",
                      caught.exception.extra["failing_items"])

    def test_a_complete_record_is_signed_and_the_release_moves(self):
        record = self.repair()
        signed = self.sign_g3(record["record_id"])
        self.assertEqual(signed["signer_role"], "records_officer")
        self.assertEqual({entry["ref"] for entry in signed["evidence_items"]},
                         {record["record_id"]})
        self.assertEqual(len(signed["evidence_items"]), 4)
        state = dr.release_state(self.store, self.admin, "REL-G3")
        self.assertNotIn("G3", state["missing_gates"])
        self.assertEqual({entry["ref"] for entry in state["gates"]["G3"]
                          ["evidence_items"]}, {record["record_id"]})

    def test_a_superseded_record_is_refused_with_the_current_one_named(self):
        first = self.repair()
        second = self.examine()
        with self.assertRaises(ApiError) as caught:
            self.sign_g3(first["record_id"])
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_STALE")
        self.assertEqual(caught.exception.extra["current_record_id"],
                         second["record_id"])

    def test_the_records_officer_cannot_be_the_person_who_sealed_the_case(self):
        record = self.repair()
        preparer = actor(self.store, "PER-ASHA-DEMO")
        batch = cases.create_batch(self.store, preparer, project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        revision_id = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, preparer, revision_id=revision_id,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, preparer,
                                        revision_id=revision_id,
                                        assertion="none")
        submissions.seal_revision(self.store, preparer, revision_id=revision_id,
                                  destination="Utility review desk (fictional)")
        # The case was sealed by a records officer; the independence rule, not
        # the role check, must refuse the signature.
        with self.store.tx() as conn:
            conn.execute("UPDATE submissions SET sealed_by_person=? WHERE "
                         "revision_id=?", (KABIR, revision_id))
        with self.assertRaises(ApiError) as caught:
            self.sign_g3(record["record_id"], case_batch_id=batch["id"])
        self.assertEqual(caught.exception.code, "GATE_SIGNER_IS_RECORDER")

    def test_the_evidence_sheet_names_the_archive_object(self):
        record = self.repair()
        sheet = signed_history.g3_evidence(self.store, self.records, self.pid)
        self.assertEqual(sheet["record_id"], record["record_id"])
        self.assertEqual(sheet["package_id"], record["package_id"])
        self.assertEqual(sheet["withdrawal_id"], record["withdrawal_id"])
        self.assertEqual(sheet["signers"], ["records_officer"])
        self.assertEqual([item["item"] for item in sheet["items"]],
                         list(signed_history.G3_ITEMS))
        for item in sheet["items"]:
            self.assertEqual(item["ref"], record["record_id"])
            self.assertGreater(item["checked"], 0)

    def test_the_package_detail_is_readable_from_the_record(self):
        record = self.repair()
        detail = record["by_item"]["deliberately_incomplete_package"]["detail"]
        self.assertIn("intact_outcome", detail)
        self.assertIn("tampered_outcome", detail)
        self.assertIn("removed_path", detail)
        self.assertEqual(json.loads(json.dumps(detail)), detail)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
