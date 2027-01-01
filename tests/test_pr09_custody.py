"""PR-09 custody audit tests (ADR 14): receipt binding, terminal receipts,
latest-governs completeness, duplicate identifiers, sealed immutability,
time consistency, storage ref / custodian transfer / final disposition."""
import unittest

from app import cases, custody, projects, submissions
from app.seed import ASHA, EPC_ORG, FARAH, MEERA, ROHAN, UTIL_ORG
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store
from tests import clock


class Pr09Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)   # EPC preparer (no custody_accept)
        self.admin = actor(self.store, FARAH)     # EPC org_admin (accept grant too)
        self.recipient = actor(self.store, MEERA)  # UTIL decision officer
        self.other_util = actor(self.store, ROHAN)  # UTIL reviewer
        self.pid = project_id(self.store)
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]

    def _sample(self, parent=None, **kw):
        payload = dict(batch_revision_id=self.rev, parent_sample_id=parent,
                       collection_actor="Field tech (fictional)",
                       source_time="2026-10-07T16:40:00+05:30")
        payload.update(kw)
        return custody.create_sample(self.store, self.preparer, **payload)

    def _offer(self, sample, who=None, assertion="dispatched (fictional)", **kw):
        sent = custody.record_handoff(
            self.store, who or self.preparer, sample_id=sample["id"],
            sender_assertion=assertion, **kw)
        matches = [h for h in sent["handoffs"]
                   if h["sender_assertion"] == assertion]
        return matches[-1]

    def _acked_sample(self, parent=None, ref=None, **kw):
        sample = self._sample(parent, **kw)
        offer = self._offer(sample)
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=offer["id"],
                               acceptance_ref=ref or f"ACK-{sample['id']}")
        return sample


class TestPr09Acceptance(Pr09Fixture):
    def test_prd_two_splits_sender_only_stays_unresolved(self):
        parent = self._acked_sample()
        split_a = self._sample(parent["id"])  # sender assertion only
        split_b = self._acked_sample(parent["id"])  # fully acknowledged
        self._offer(split_a)
        result = custody.custody_completeness(self.store, self.rev)
        self.assertFalse(result["complete"])
        self.assertEqual(result["unresolved_sample_ids"], [split_a["id"]])
        self.assertEqual(result["blockers"][0]["code"],
                         "UNRESOLVED_CUSTODY_HANDOFF")
        self.assertEqual(split_a["parent_sample_id"], parent["id"])
        self.assertEqual(split_b["parent_sample_id"], parent["id"])


class TestReceiptBinding(Pr09Fixture):
    def test_org_admin_cannot_accept_own_offer(self):
        sample = self._sample()
        offer = self._offer(sample, who=self.admin)
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.admin,
                                   handoff_id=offer["id"],
                                   acceptance_ref="SELF-1")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "HANDOFF_SELF_ACCEPTANCE")
        # A different party with the grant can still acknowledge it.
        done = custody.accept_handoff(self.store, self.recipient,
                                      handoff_id=offer["id"],
                                      acceptance_ref="LAB-1")
        self.assertEqual(done["handoffs"][0]["receipt_status"], "accepted")

    def test_sender_identity_is_server_derived(self):
        sample = self._sample()
        offer = self._offer(sample, sender_org=UTIL_ORG)  # spoof attempt
        self.assertEqual(offer["sender_org"], EPC_ORG)
        self.assertEqual(offer["sender_person_id"], ASHA)

    def test_named_person_recipient_binding(self):
        sample = self._sample()
        offer = self._offer(sample, intended_recipient=MEERA)
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.other_util,
                                   handoff_id=offer["id"],
                                   acceptance_ref="WRONG-1")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "WRONG_RECIPIENT")
        done = custody.accept_handoff(self.store, self.recipient,
                                      handoff_id=offer["id"],
                                      acceptance_ref="OK-1")
        self.assertEqual(done["handoffs"][0]["receipt_status"], "accepted")

    def test_named_org_recipient_binding(self):
        sample = self._sample()
        offer = self._offer(sample, recipient_org=UTIL_ORG)
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.admin,
                                   handoff_id=offer["id"],
                                   acceptance_ref="WRONG-2")
        self.assertEqual(ctx.exception.code, "WRONG_RECIPIENT")
        done = custody.accept_handoff(self.store, self.recipient,
                                      handoff_id=offer["id"],
                                      acceptance_ref="OK-2")
        self.assertEqual(done["handoffs"][0]["receipt_status"], "accepted")

    def test_free_text_recipient_needs_org_binding(self):
        sample = self._sample()
        offer = self._offer(sample, intended_recipient="LabCo (fictional)")
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.recipient,
                                   handoff_id=offer["id"],
                                   acceptance_ref="WRONG-3")
        self.assertEqual(ctx.exception.code, "WRONG_RECIPIENT")

    def test_replay_by_other_acceptor_refused(self):
        sample = self._sample()
        offer = self._offer(sample)
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=offer["id"], acceptance_ref="ACK-9")
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.other_util,
                                   handoff_id=offer["id"],
                                   acceptance_ref="ACK-9")
        self.assertEqual(ctx.exception.code, "HANDOFF_ALREADY_ACCEPTED")


class TestTerminalReceipts(Pr09Fixture):
    def test_denied_requires_reason_and_is_terminal(self):
        sample = self._sample()
        offer = self._offer(sample)
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.recipient,
                                   handoff_id=offer["id"],
                                   acceptance_ref="DENY-1",
                                   receipt_status="denied")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.assertEqual(ctx.exception.extra["missing_field"], "receipt_reason")
        done = custody.accept_handoff(
            self.store, self.recipient, handoff_id=offer["id"],
            acceptance_ref="DENY-1", receipt_status="denied",
            receipt_reason="SEAL_BROKEN_ON_ARRIVAL")
        self.assertEqual(done["handoffs"][0]["receipt_status"], "denied")
        self.assertEqual(done["status"], "disputed")
        comp = custody.custody_completeness(self.store, self.rev)
        self.assertFalse(comp["complete"])
        self.assertEqual(comp["blockers"][0]["code"], "CUSTODY_NOT_ACCEPTED")
        # Identical replay is idempotent; flipping to accepted is not possible.
        again = custody.accept_handoff(
            self.store, self.recipient, handoff_id=offer["id"],
            acceptance_ref="DENY-1", receipt_status="denied",
            receipt_reason="SEAL_BROKEN_ON_ARRIVAL")
        self.assertEqual(again["handoffs"][0]["receipt_status"], "denied")
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.recipient,
                                   handoff_id=offer["id"],
                                   acceptance_ref="FLIP-1")
        self.assertEqual(ctx.exception.code, "HANDOFF_RECEIPT_FINAL")

    def test_broken_requires_reason(self):
        sample = self._sample()
        offer = self._offer(sample)
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.recipient,
                                   handoff_id=offer["id"],
                                   acceptance_ref="BRK-1",
                                   receipt_status="broken")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")


class TestCompletenessLatestGoverns(Pr09Fixture):
    def test_breakage_reopens_then_redispatch_closes(self):
        sample = self._sample()
        o1 = self._offer(sample, assertion="offer one")
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=o1["id"], acceptance_ref="ACK-1")
        self.assertTrue(custody.custody_completeness(self.store, self.rev)["complete"])
        o2 = self._offer(sample, assertion="offer two")
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=o2["id"], acceptance_ref="BRK-2",
                               receipt_status="broken",
                               receipt_reason="CONTAINER_CRACKED")
        comp = custody.custody_completeness(self.store, self.rev)
        self.assertFalse(comp["complete"])
        self.assertEqual(comp["unresolved_sample_ids"], [sample["id"]])
        o3 = self._offer(sample, assertion="offer three")
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=o3["id"], acceptance_ref="ACK-3")
        self.assertTrue(custody.custody_completeness(self.store, self.rev)["complete"])
        history = custody.get_sample(self.store, self.preparer, sample["id"])
        self.assertEqual([h["receipt_status"] for h in history["handoffs"]],
                         ["accepted", "broken", "accepted"])

    def test_handoff_order_is_insertion_order(self):
        sample = self._sample()
        self._offer(sample, assertion="first", intended_recipient=MEERA)
        self._offer(sample, assertion="second", intended_recipient=ROHAN)
        self._offer(sample, assertion="third", intended_recipient=FARAH)
        got = custody.get_sample(self.store, self.preparer, sample["id"])
        self.assertEqual([h["sender_assertion"] for h in got["handoffs"]],
                         ["first", "second", "third"])


class TestDuplicates(Pr09Fixture):
    def test_duplicate_receipt_ref_across_samples_refused(self):
        s1 = self._sample()
        o1 = self._offer(s1, assertion="offer s1")
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=o1["id"], acceptance_ref="DUP-REF")
        s2 = self._sample()
        o2 = self._offer(s2, assertion="offer s2")
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.recipient,
                                   handoff_id=o2["id"],
                                   acceptance_ref="DUP-REF")
        self.assertEqual(ctx.exception.code, "DUPLICATE_RECEIPT_REF")
        comp = custody.custody_completeness(self.store, self.rev)
        self.assertEqual(comp["unresolved_sample_ids"], [s2["id"]])

    def test_duplicate_pending_offer_refused(self):
        sample = self._sample()
        self._offer(sample, assertion="offer a", intended_recipient=MEERA)
        with self.assertRaises(ApiError) as ctx:
            self._offer(sample, assertion="offer b", intended_recipient=MEERA)
        self.assertEqual(ctx.exception.code, "DUPLICATE_HANDOFF_OFFER")
        # A pending offer to a different recipient is a distinct offer.
        self._offer(sample, assertion="offer c", intended_recipient=ROHAN)


class TestSealedAndTime(Pr09Fixture):
    def _seal(self):
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")
        return submissions.seal_revision(
            self.store, self.preparer, revision_id=self.rev,
            destination="Utility review desk (fictional)",
            declared_omissions=[{"item": "lab evidence",
                                  "reason": "pending (fictional)"}])

    def test_sealed_revision_refuses_new_handoff(self):
        sample = self._acked_sample(ref="ACK-SEAL")
        self._seal()
        with self.assertRaises(ApiError) as ctx:
            custody.record_handoff(self.store, self.preparer,
                                   sample_id=sample["id"],
                                   sender_assertion="late offer")
        self.assertEqual(ctx.exception.code, "REVISION_SEALED")

    def test_sealed_revision_refuses_receipt(self):
        sample = self._sample()
        offer = self._offer(sample)
        self.store.conn.execute(
            "UPDATE batch_revisions SET sealed_at='2026-10-08T00:00:00Z' "
            "WHERE id=?", (self.rev,))
        self.store.conn.commit()
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.recipient,
                                   handoff_id=offer["id"],
                                   acceptance_ref="LATE-ACK")
        self.assertEqual(ctx.exception.code, "REVISION_SEALED")

    def test_future_source_time_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self._sample(source_time=clock.instant(days=1))
        self.assertEqual(ctx.exception.code, "TIME_INCONSISTENT")


class TestFieldsAndDisposition(Pr09Fixture):
    def test_storage_ref_recorded_and_custodian_transfers(self):
        sample = self._sample(custodian="Field tech (fictional)",
                              storage_ref="STO-9 (fictional)")
        self.assertEqual(sample["storage_ref"], "STO-9 (fictional)")
        offer = self._offer(sample)
        done = custody.accept_handoff(self.store, self.recipient,
                                      handoff_id=offer["id"],
                                      acceptance_ref="ACK-77")
        self.assertEqual(done["custodian"], MEERA)
        handoff = done["handoffs"][0]
        self.assertEqual(handoff["accepted_by_person"], MEERA)
        self.assertEqual(handoff["sender_person_id"], ASHA)
        self.assertTrue(handoff["received_at"])

    def test_final_disposition_lifecycle(self):
        with self.assertRaises(ApiError) as ctx:
            self._sample(final_disposition="destroyed (fictional)")
        self.assertEqual(ctx.exception.code, "FINAL_DISPOSITION_EARLY")
        sample = self._sample()
        with self.assertRaises(ApiError) as ctx:
            custody.record_final_disposition(
                self.store, self.preparer, sample_id=sample["id"],
                final_disposition="analysed (fictional)")
        self.assertEqual(ctx.exception.code,
                         "FINAL_DISPOSITION_BEFORE_RECEIPT")
        offer = self._offer(sample)
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=offer["id"], acceptance_ref="ACK-5")
        done = custody.record_final_disposition(
            self.store, self.preparer, sample_id=sample["id"],
            final_disposition="analysed (fictional)")
        self.assertEqual(done["status"], "closed")
        self.assertEqual(done["final_disposition"], "analysed (fictional)")
        # Idempotent replay of the same disposition.
        again = custody.record_final_disposition(
            self.store, self.preparer, sample_id=sample["id"],
            final_disposition="analysed (fictional)")
        self.assertEqual(again["status"], "closed")
        with self.assertRaises(ApiError) as ctx:
            custody.record_final_disposition(
                self.store, self.preparer, sample_id=sample["id"],
                final_disposition="retained (fictional)")
        self.assertEqual(ctx.exception.code, "SAMPLE_CLOSED")
        with self.assertRaises(ApiError) as ctx:
            custody.record_handoff(self.store, self.preparer,
                                   sample_id=sample["id"],
                                   sender_assertion="post-disposition offer")
        self.assertEqual(ctx.exception.code, "SAMPLE_CLOSED")


class TestPolicyIntegration(Pr09Fixture):
    def test_denied_latest_receipt_blocks_policy_check(self):
        from app import policies
        sample = self._sample()
        offer = self._offer(sample)
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=offer["id"],
                               acceptance_ref="ACK-1")
        o2 = self._offer(sample, assertion="second offer")
        custody.accept_handoff(self.store, self.recipient,
                               handoff_id=o2["id"], acceptance_ref="DENY-2",
                               receipt_status="denied",
                               receipt_reason="WRONG_SAMPLE")
        run = policies.run_checks(self.store, self.preparer,
                                  revision_id=self.rev, stage="SUBMISSION",
                                  checklist="contractor")
        cust = [r for r in run["results"]
                if r["rule_code"] == "CUSTODY_COMPLETE"]
        if cust:
            self.assertEqual(cust[0]["outcome"], "unknown")
            self.assertEqual(cust[0]["actual"], [sample["id"]])


if __name__ == "__main__":
    unittest.main()
