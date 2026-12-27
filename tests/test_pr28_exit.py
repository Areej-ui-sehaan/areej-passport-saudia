"""PR-28 exit delivery (ADR 32, acceptance A09).

Acceptance: after the billed account closes, a designated utility custodian
independently verifies the retained package.
"""
from app import exit_delivery, export_package, projects, retention
from app.errors import ApiError
from app.seed import FARAH, KABIR, UTIL_ORG
from tests.test_pr24_export import ExportFixture

CUSTODIAN = {"organisation_id": UTIL_ORG, "role": "UTILITY_CUSTODIAN"}
CONTRACTOR = {"organisation_id": "ORG-EPC-DEMO", "role": "CONTRACTOR_RECORDS"}


class ExitFixture(ExportFixture):
    def setUp(self):
        super().setUp()
        projects.set_party(self.store, self.admin, self.pid, "records_custodian", {
            "organisation_id": UTIL_ORG, "person_id": KABIR,
            "delegation_ref": "Utility records custody (fictional)"})
        self.delivery = exit_delivery.create_exit_delivery(
            self.store, self.records, project_id=self.pid,
            destinations=[CUSTODIAN, CONTRACTOR],
            verifier_ref="bp-verify/1.0 checksum-pinned (fictional)",
            successor_org_id=None)

    def accept_all(self):
        exit_delivery.record_acceptance(
            self.store, self.records, self.delivery["id"],
            acceptance_ref="Utility custodian receipt (fictional)",
            destination_role="UTILITY_CUSTODIAN")
        exit_delivery.record_acceptance(
            self.store, self.admin, self.delivery["id"],
            acceptance_ref="Contractor receipt (fictional)",
            destination_role="CONTRACTOR_RECORDS")
        return exit_delivery.get_exit_delivery(self.store, self.records,
                                               self.delivery["id"])

    def retained_policy(self, package_id):
        package = export_package.get_package(self.store, self.records, package_id)
        tsa_key_id = self.store.q1(
            "SELECT tsa_key_id FROM archive_timestamps WHERE package_id=?",
            (package_id,))["tsa_key_id"]
        return ({package["signer_key_id"], tsa_key_id}), package




class TestExitPlan(ExitFixture):
    def test_both_approved_destinations_are_required(self):
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.create_exit_delivery(
                self.store, self.records, project_id=self.pid,
                destinations=[CUSTODIAN])
        self.assertEqual(ctx.exception.code, "DESTINATIONS_REQUIRED")
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.create_exit_delivery(
                self.store, self.records, project_id=self.pid,
                destinations=[CUSTODIAN, {"organisation_id": UTIL_ORG,
                                          "role": "CONTRACTOR_RECORDS"}])
        self.assertEqual(ctx.exception.code, "DESTINATIONS_NOT_DISTINCT")
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.create_exit_delivery(
                self.store, self.records, project_id=self.pid,
                destinations=[CONTRACTOR, {**CONTRACTOR, "organisation_id":
                                           "ORG-DEV-DEMO"}])
        self.assertEqual(ctx.exception.code, "UTILITY_CUSTODIAN_REQUIRED")
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.create_exit_delivery(
                self.store, self.records, project_id=self.pid,
                destinations=[CUSTODIAN, {"organisation_id": "ORG-GHOST",
                                          "role": "CONTRACTOR_RECORDS"}])
        self.assertEqual(ctx.exception.code, "ORG_UNKNOWN")

    def test_delivery_records_package_verifier_and_residual_obligations(self):
        retention.define_schedule(
            self.store, self.records, project_id=self.pid,
            record_class="CASE_RECORD", trigger_kind="CASE_CLOSED",
            minimum_days=365,
            instrument="Pilot contract clause 7 (fictional)",
            basis_ref="Contract retention (fictional)")
        delivery = exit_delivery.create_exit_delivery(
            self.store, self.records, project_id=self.pid,
            destinations=[CUSTODIAN, CONTRACTOR])
        self.assertEqual(len(delivery["destinations"]), 2)
        self.assertTrue(delivery["verifier_ref"])
        self.assertTrue(delivery["package_content_digest"])
        self.assertIn("CASE_RECORD",
                      {o["record_class"] for o in delivery["residual_obligations"]})
        roles = {d["destination_role"]: d for d in delivery["destinations"]}
        self.assertEqual(roles["UTILITY_CUSTODIAN"]["destination_org_id"], UTIL_ORG)
        self.assertEqual(roles["UTILITY_CUSTODIAN"]["package_content_digest"],
                         delivery["package_content_digest"])

    def test_exit_administration_requires_mfa(self):
        from tests.support import actor
        weak = actor(self.store, FARAH, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.create_exit_delivery(
                self.store, weak, project_id=self.pid,
                destinations=[CUSTODIAN, CONTRACTOR])
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")


class TestAcceptanceAndClosure(ExitFixture):
    def test_only_a_destination_can_accept_its_copy(self):
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.record_acceptance(
                self.store, self.admin, self.delivery["id"],
                acceptance_ref="Contractor accepting the utility copy",
                destination_role="UTILITY_CUSTODIAN")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "NOT_A_DESTINATION")
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.record_acceptance(
                self.store, self.records, self.delivery["id"], acceptance_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_deactivation_waits_for_both_acceptances(self):
        exit_delivery.record_acceptance(
            self.store, self.records, self.delivery["id"],
            acceptance_ref="Utility receipt (fictional)",
            destination_role="UTILITY_CUSTODIAN")
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.deactivate_account(
                self.store, self.records, self.delivery["id"],
                deactivation_ref="Billing closure (fictional)")
        self.assertEqual(ctx.exception.code, "DELIVERY_NOT_ACCEPTED")
        accepted = self.accept_all()
        self.assertEqual(accepted["status"], "accepted")
        closed = exit_delivery.deactivate_account(
            self.store, self.records, self.delivery["id"],
            deactivation_ref="Billing closure (fictional)")
        self.assertEqual(closed["status"], "account_closed")
        self.assertTrue(closed["deactivated_at"])
        self.assertTrue(closed["deactivation_ref"])
        # The billed organisation can no longer open sessions or use grants.
        self.assertFalse(self.store.q(
            "SELECT id FROM sessions WHERE acting_organisation_id='ORG-EPC-DEMO' "
            "AND revoked_at IS NULL"))
        self.assertFalse(self.store.q(
            "SELECT id FROM grants WHERE organisation_id='ORG-EPC-DEMO' "
            "AND revoked_at IS NULL"))

    def test_custodian_verifies_after_the_billed_account_closes(self):
        self.accept_all()
        exit_delivery.deactivate_account(
            self.store, self.records, self.delivery["id"],
            deactivation_ref="Billing closure (fictional)")
        key_ids, _package = self.retained_policy(self.delivery["package_id"])
        policy = export_package.trust_policy(self.store, key_ids)
        result = exit_delivery.verify_retained(
            self.store, self.records, self.delivery["id"], trust_policy=policy)
        self.assertTrue(result["account_closed"])
        self.assertEqual(result["outcome"], "VERIFIED_WITHIN_SCOPE", result)
        self.assertEqual(result["destination_verified_from"], UTIL_ORG)
        # The verification is recorded and the case record still exists.
        rows = exit_delivery.latest_verifications(self.store, self.records,
                                                 self.delivery["package_id"])
        self.assertEqual(rows[0]["outcome"], "VERIFIED_WITHIN_SCOPE")
        self.assertTrue(self.store.q1("SELECT id FROM evidence_files WHERE id=?",
                                      (self.evidence["id"],)))

    def test_retained_verification_needs_external_trust_material(self):
        self.accept_all()
        exit_delivery.deactivate_account(
            self.store, self.records, self.delivery["id"],
            deactivation_ref="Billing closure (fictional)")
        result = exit_delivery.verify_retained(
            self.store, self.records, self.delivery["id"], trust_policy=None)
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("SIGNER_ROOT_NOT_TRUSTED",
                      {r["code"] for r in result["reasons"]})

    def test_records_remain_retrievable_after_closure(self):
        self.accept_all()
        exit_delivery.deactivate_account(
            self.store, self.records, self.delivery["id"],
            deactivation_ref="Billing closure (fictional)")
        retrieval = retention.retrieve_records(self.store, self.records,
                                               batch_id=self.batch["id"])
        self.assertTrue(retrieval["retrievable"])
        self.assertEqual(retrieval["records"]["EVIDENCE_ORIGINALS"]
                         ["original_bytes_retained"], 1)
        listed = exit_delivery.list_exit_deliveries(self.store, self.records,
                                                   self.pid)
        self.assertEqual(listed[0]["status"], "account_closed")