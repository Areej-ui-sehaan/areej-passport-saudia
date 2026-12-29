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
        # PRD 23: transfer, cost and successor responsibility exist before the
        # first live case, and the contract funds post-closure verification.
        self.plan = exit_delivery.define_exit_plan(
            self.store, self.records, project_id=self.pid,
            successor_org_id=UTIL_ORG,
            transfer_responsibility="Custodian keeps the verified copy (fictional)",
            cost_responsibility="Pilot contract bears exit and retrieval cost (fictional)",
            funding_ref="Contract schedule 9 funding (fictional)")
        self.delivery = exit_delivery.create_exit_delivery(
            self.store, self.records, project_id=self.pid,
            destinations=[CUSTODIAN, CONTRACTOR],
            verifier_ref="bp-verify/1.0 checksum-pinned (fictional)",
            successor_org_id=None,
            verifier_support_until="2035-12-31")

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
                destinations=[CUSTODIAN],
                verifier_support_until="2035-12-31")
        self.assertEqual(ctx.exception.code, "DESTINATIONS_REQUIRED")
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.create_exit_delivery(
                self.store, self.records, project_id=self.pid,
                destinations=[CUSTODIAN, {"organisation_id": UTIL_ORG,
                                          "role": "CONTRACTOR_RECORDS"}],
                verifier_support_until="2035-12-31")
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
                                          "role": "CONTRACTOR_RECORDS"}],
                verifier_support_until="2035-12-31")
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
            destinations=[CUSTODIAN, CONTRACTOR],
            verifier_support_until="2035-12-31")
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
                destinations=[CUSTODIAN, CONTRACTOR],
                verifier_support_until="2035-12-31")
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

    def test_a_retried_receipt_after_closure_does_not_reopen_the_account(self):
        """PR-51 (§30 negative): a provider retry is the same receipt, not a second.

        Closing the account is a recorded fact.  A repeated acceptance call from a
        destination must not put the delivery back to "accepted", must not overwrite
        the receipt that was already given, and must not claim a second acceptance
        in the journal.
        """
        self.accept_all()
        closed = exit_delivery.deactivate_account(
            self.store, self.records, self.delivery["id"],
            deactivation_ref="Billing closure (fictional)")
        receipt = next(d for d in closed["destinations"]
                       if d["destination_role"] == "UTILITY_CUSTODIAN")
        before = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_type='exit_delivery'")]
        retried = exit_delivery.record_acceptance(
            self.store, self.records, self.delivery["id"],
            acceptance_ref="Utility receipt, retried (fictional)",
            destination_role="UTILITY_CUSTODIAN")
        self.assertEqual(retried["status"], "account_closed")
        self.assertTrue(retried["deactivated_at"])
        held = next(d for d in retried["destinations"]
                    if d["destination_role"] == "UTILITY_CUSTODIAN")
        self.assertEqual(held["acceptance_ref"], receipt["acceptance_ref"])
        self.assertEqual(held["accepted_at"], receipt["accepted_at"])
        after = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_type='exit_delivery'")]
        self.assertEqual(after, before)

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

class TestExitPlanAmendment(ExportFixture):
    """PRD 23 amendment: the plan, the support window and the custodian's
    independence are recorded before the first live case and checked at exit."""

    def plan(self, **kw):
        kw.setdefault("successor_org_id", UTIL_ORG)
        kw.setdefault("transfer_responsibility",
                      "Custodian keeps the verified copy (fictional)")
        kw.setdefault("cost_responsibility",
                      "Pilot contract bears exit and retrieval cost (fictional)")
        kw.setdefault("funding_ref", "Contract schedule 9 funding (fictional)")
        return exit_delivery.define_exit_plan(self.store, self.records,
                                              project_id=self.pid, **kw)

    def deliver(self, **kw):
        kw.setdefault("destinations", [CUSTODIAN, CONTRACTOR])
        kw.setdefault("verifier_support_until", "2035-12-31")
        return exit_delivery.create_exit_delivery(self.store, self.records,
                                                  project_id=self.pid, **kw)

    def test_a_delivery_needs_a_recorded_exit_plan(self):
        with self.assertRaises(ApiError) as ctx:
            self.deliver()
        self.assertEqual(ctx.exception.code, "EXIT_PLAN_REQUIRED")
        self.assertEqual(ctx.exception.status, 422)
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.get_exit_plan(self.store, self.records, self.pid)
        self.assertEqual(ctx.exception.code, "EXIT_PLAN_REQUIRED")
        plan = self.plan()
        self.assertEqual(plan["status"], "active")
        self.assertEqual(plan["successor_org_id"], UTIL_ORG)
        fetched = exit_delivery.get_exit_plan(self.store, self.records, self.pid)
        self.assertEqual(fetched["id"], plan["id"])
        self.assertIsNone(fetched["supersedes"])

    def test_the_plan_names_transfer_cost_and_funding(self):
        for missing, kw in [
            ("transfer_responsibility (who hands over what)",
             {"transfer_responsibility": ""}),
            ("cost_responsibility (who bears the exit cost)",
             {"cost_responsibility": "  "}),
            ("funding_ref (the commitment that funds post-closure verification "
             "and retrieval)", {"funding_ref": ""}),
        ]:
            with self.assertRaises(ApiError) as ctx:
                self.plan(**kw)
            self.assertEqual(ctx.exception.code, "MISSING_BASIS")
            self.assertIn(missing, ctx.exception.message)
        with self.assertRaises(ApiError) as ctx:
            self.plan(successor_org_id="ORG-GHOST")
        self.assertEqual(ctx.exception.code, "ORG_UNKNOWN")
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO organisations(id,legal_name,display_name,org_type,"
                "status,verified_by,verified_at,created_at) VALUES(?,?,?,?,?,?,?,?)",
                ("ORG-OUTSIDER", "Outsider Ltd (fictional)", "Outsider",
                 "vendor", "verified", FARAH, "2026-01-01T00:00:00Z",
                 "2026-01-01T00:00:00Z"))
        with self.assertRaises(ApiError) as ctx:
            self.plan(successor_org_id="ORG-OUTSIDER")
        self.assertEqual(ctx.exception.code, "SUCCESSOR_NOT_APPROVED")

    def test_a_revised_plan_supersedes_without_deleting(self):
        first = self.plan()
        second = self.plan(transfer_responsibility="Revised hand-over (fictional)")
        self.assertEqual(second["supersedes_id"], first["id"])
        old = self.store.q1("SELECT * FROM exit_plans WHERE id=?", (first["id"],))
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(exit_delivery.get_exit_plan(
            self.store, self.records, self.pid)["id"], second["id"])
        delivery = self.deliver()
        self.assertEqual(delivery["plan_id"], second["id"])
        self.assertEqual(delivery["exit_plan"]["id"], second["id"])

    def test_verifier_support_must_outlive_the_retention_horizon(self):
        with self.assertRaises(ApiError) as ctx:
            self.deliver()
        self.assertEqual(ctx.exception.code, "EXIT_PLAN_REQUIRED")
        self.plan()
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.create_exit_delivery(
                self.store, self.records, project_id=self.pid,
                destinations=[CUSTODIAN, CONTRACTOR])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        retention.define_schedule(
            self.store, self.records, project_id=self.pid,
            record_class="CASE_RECORD", trigger_kind="CASE_CLOSED",
            minimum_days=3650,
            instrument="Pilot contract clause 7 (fictional)",
            basis_ref="Contract retention (fictional)")
        horizon = exit_delivery.retention_horizon(self.store, self.records,
                                                  self.pid)
        self.assertTrue(horizon["at"], horizon)
        with self.assertRaises(ApiError) as ctx:
            self.deliver(verifier_support_until="2027-06-30")
        self.assertEqual(ctx.exception.code, "VERIFIER_OUTLIVED_BY_RETENTION")
        self.assertEqual(ctx.exception.extra["retention_horizon_at"],
                         horizon["at"])
        self.assertEqual(ctx.exception.next_actions,
                         ["PIN_VERIFIER_RELEASE_FOR_RETENTION_WINDOW"])
        delivery = self.deliver(verifier_support_until=horizon["at"])
        self.assertEqual(delivery["retention_horizon_at"], horizon["at"])
        self.assertEqual(delivery["retention_horizon"]["basis"],
                         "LONGEST_DATED_OBLIGATION")
        self.assertEqual(delivery["verifier_support"], "VALID")

    def test_successor_is_the_one_the_plan_names(self):
        self.plan(successor_org_id=UTIL_ORG)
        with self.assertRaises(ApiError) as ctx:
            self.deliver(successor_org_id="ORG-EPC-DEMO")
        self.assertEqual(ctx.exception.code, "SUCCESSOR_MISMATCH")
        self.assertEqual(ctx.exception.extra["planned_successor_org_id"], UTIL_ORG)
        delivery = self.deliver()
        self.assertEqual(delivery["successor_org_id"], UTIL_ORG)
        self.assertEqual(delivery["custodian_org_id"], UTIL_ORG)

    def test_the_exit_verifier_must_be_a_supported_release(self):
        from app import verifier_release
        self.plan()
        with self.assertRaises(ApiError) as ctx:
            self.deliver(verifier_release_id="VRL-GHOST")
        self.assertEqual(ctx.exception.code, "VERIFIER_RELEASE_UNKNOWN")
        release = verifier_release.register_release(
            self.store, self.admin, verifier_version="bp-verify/1.1 (fictional)",
            release_ref="Verifier 1.1 pinned bundle (fictional)")
        pinned = self.deliver(verifier_release_id=release["id"])
        self.assertEqual(pinned["verifier_release_id"], release["id"])
        self.assertEqual(pinned["verifier_ref"], release["release_ref"])
        with self.store.tx() as conn:
            conn.execute("UPDATE verifier_releases SET status='retired', "
                         "retired_at=? WHERE id=?",
                         ("2026-12-01T00:00:00Z", release["id"]))
        with self.assertRaises(ApiError) as ctx:
            self.deliver(verifier_release_id=release["id"])
        self.assertEqual(ctx.exception.code, "VERIFIER_RELEASE_RETIRED")
        self.assertEqual(ctx.exception.extra["retired_at"],
                         "2026-12-01T00:00:00Z")

    def test_closure_snapshots_protective_holds_and_support_window(self):
        self.plan()
        delivery = self.deliver()
        retention.place_preservation_hold(
            self.store, self.records, project_id=self.pid,
            scope_ref=self.batch["id"], record_class="CASE_RECORD",
            reason="Late preservation request (fictional)")
        self.accept_plan_delivery(delivery)
        closed = exit_delivery.deactivate_account(
            self.store, self.records, delivery["id"],
            deactivation_ref="Billing closure (fictional)")
        self.assertEqual(closed["status"], "account_closed")
        holds = {h["kind"] for h in closed["holds_at_closure"]}
        self.assertIn("preservation", holds)
        self.assertTrue(all(h.get("record_class") == "CASE_RECORD"
                            for h in closed["holds_at_closure"]
                            if h["kind"] == "preservation"))
        self.assertEqual(closed["verifier_support_until"], "2035-12-31T00:00:00Z")
        self.assertEqual(closed["verifier_support"], "VALID")
        event = self.store.q1(
            "SELECT payload_json FROM audit_events WHERE action='BILLED_ACCOUNT_CLOSED'")
        import json as _json
        payload = _json.loads(event["payload_json"])
        self.assertGreaterEqual(payload["proof_under_holds"], 1)
        self.assertTrue(payload["records_retained"])

    def test_only_the_designated_custodian_verifies_after_closure(self):
        self.plan()
        delivery = self.deliver()
        self.accept_plan_delivery(delivery)
        exit_delivery.deactivate_account(
            self.store, self.records, delivery["id"],
            deactivation_ref="Billing closure (fictional)")
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.verify_retained(self.store, self.admin, delivery["id"],
                                          trust_policy=None)
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "NOT_A_CUSTODIAN")
        self.assertEqual(ctx.exception.extra["custodian_org_id"], UTIL_ORG)
        result = exit_delivery.verify_retained(
            self.store, self.records, delivery["id"], trust_policy=None)
        self.assertTrue(result["independence"]["designated_custodian"])
        self.assertTrue(result["independence"]["vendor_account_closed"])
        self.assertEqual(result["independence"]["post_closure_funding_ref"],
                         "Contract schedule 9 funding (fictional)")
        self.assertEqual(result["independence"]["post_closure_retrieval_ref"],
                         "Contract schedule 9 funding (fictional)")
        self.assertEqual(result["independence"]["verified_from_org"], UTIL_ORG)
        self.assertEqual(result["retention_horizon_at"], delivery["retention_horizon_at"])

    def test_a_lapsed_support_window_is_reported_not_hidden(self):
        self.plan()
        delivery = self.deliver()
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE exit_deliveries SET verifier_support_until=? WHERE id=?",
                ("2020-01-01T00:00:00Z", delivery["id"]))
        again = exit_delivery.get_exit_delivery(self.store, self.records,
                                                delivery["id"])
        self.assertEqual(again["verifier_support"], "LAPSED")
        result = exit_delivery.verify_retained(
            self.store, self.records, delivery["id"], trust_policy=None)
        self.assertEqual(result["verifier_support"], "LAPSED")
        self.assertEqual(result["verifier_support_until"], "2020-01-01T00:00:00Z")

    def test_the_custodian_copy_must_be_the_retained_package(self):
        self.plan()
        delivery = self.deliver()
        self.accept_plan_delivery(delivery)
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE exit_delivery_destinations SET package_content_digest=? "
                "WHERE delivery_id=? AND destination_role='UTILITY_CUSTODIAN'",
                ("0" * 64, delivery["id"]))
        with self.assertRaises(ApiError) as ctx:
            exit_delivery.deactivate_account(
                self.store, self.records, delivery["id"],
                deactivation_ref="Billing closure (fictional)")
        self.assertEqual(ctx.exception.code, "CUSTODIAN_COPY_MISMATCH")
        self.assertEqual(ctx.exception.extra["custodian_org_id"], UTIL_ORG)

    def accept_plan_delivery(self, delivery):
        exit_delivery.record_acceptance(
            self.store, self.records, delivery["id"],
            acceptance_ref="Utility custodian receipt (fictional)",
            destination_role="UTILITY_CUSTODIAN")
        exit_delivery.record_acceptance(
            self.store, self.admin, delivery["id"],
            acceptance_ref="Contractor receipt (fictional)",
            destination_role="CONTRACTOR_RECORDS")
        return exit_delivery.get_exit_delivery(self.store, self.records,
                                               delivery["id"])
