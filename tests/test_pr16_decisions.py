"""PR-16 decision audit tests (ADR 21): issuer resolution, submission
linkage, conditions shape, window-aware reliance, verifier condition
re-attestation, verifier independence, duplicate external refs, ordering."""
import unittest

from app import cases, projects, signing, submissions
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, MEERA, ROHAN, UTIL_ORG
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store
from tests import clock

DEST = "Utility review desk (fictional)"
MET = [{"code": "RETEST", "description": "Retest (fictional)", "met": True}]
UNMET = [{"code": "RETEST", "description": "Retest (fictional)", "met": False}]


class Pr16Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid,
                           "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        self.batch, self.rev, self.sub = self._sealed_batch()

    def _sealed_batch(self):
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        rev = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=rev, assertion="none")
        sub = submissions.seal_revision(self.store, self.preparer,
                                        revision_id=rev, destination=DEST)
        return batch, rev, sub

    def _record(self, actor_obj=None, **kw):
        kw.setdefault("intent", "RECEIPT")
        kw.setdefault("issuer_org_id", UTIL_ORG)
        return signing.record_decision(
            self.store, actor_obj or self.reviewer,
            revision_id=self.rev, **kw)

    def _external(self, actor_obj=None, **kw):
        kw.setdefault("intent", "EXTERNAL_AUTHORISATION")
        kw.setdefault("issuer_org_id", ISSUER_ORG)
        kw.setdefault("external_ref", "EXT-16 (fictional)")
        return signing.record_decision(
            self.store, actor_obj or self.preparer,
            revision_id=self.rev, **kw)


class TestIssuerAndLinkage(Pr16Fixture):
    def test_issuer_org_and_person_resolve(self):
        with self.assertRaises(ApiError) as ctx:
            self._record(issuer_org_id="ORG-GHOST")
        self.assertEqual(ctx.exception.code, "ISSUER_ORG_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            self._record(issuer_person_id="PER-GHOST-DEMO")
        self.assertEqual(ctx.exception.code, "ISSUER_PERSON_UNRESOLVED")
        with self.assertRaises(ApiError) as ctx:
            self._record(issuer_person_id=ASHA)  # EPC person, UTIL issuer
        self.assertEqual(ctx.exception.code, "ISSUER_PERSON_ORG_MISMATCH")
        ok = self._record(issuer_person_id=MEERA)  # UTIL member
        self.assertEqual(ok["issuer_person_id"], MEERA)

    def test_submission_linkage_coherence(self):
        with self.assertRaises(ApiError) as ctx:
            self._record(submission_id="SUB-GHOST")
        self.assertEqual(ctx.exception.code, "NOT_FOUND")
        _, rev2, sub2 = self._sealed_batch()
        with self.assertRaises(ApiError) as ctx:
            self._record(submission_id=sub2["id"])
        self.assertEqual(ctx.exception.code, "SUBMISSION_REVISION_MISMATCH")
        auto = self._record()
        self.assertEqual(auto["submission_id"], self.sub["id"])
        explicit = self._record(submission_id=self.sub["id"])
        self.assertEqual(explicit["submission_id"], self.sub["id"])

    def test_unsealed_recording_allowed_unlinked(self):
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=self.pid,
                                   opening_litres_raw="1 kL",
                                   opening_state="measured")
        dec = signing.record_decision(
            self.store, self.reviewer,
            revision_id=batch["revisions"][0]["id"], intent="RECEIPT",
            issuer_org_id=UTIL_ORG)
        self.assertIsNone(dec["submission_id"])

    def test_conditions_shape_validated(self):
        bad_sets = [
            "abc",
            [123],
            [{"code": " ", "description": "x"}],
            [{"code": "RETEST", "description": " "}],
            [{"code": "RETEST", "description": "a"},
             {"code": "RETEST", "description": "b"}],
            [{"description": "no code"}],
        ]
        for conds in bad_sets:
            with self.subTest(conds=repr(conds)[:40]):
                with self.assertRaises(ApiError) as ctx:
                    self._external(conditions=conds)
                self.assertEqual(ctx.exception.code, "CONDITIONS_INVALID")
        ok = self._external(conditions=MET)
        self.assertEqual(ok["conditions"], MET)


class TestWindowReliance(Pr16Fixture):
    def test_inverted_window_refused_equal_dates_valid(self):
        with self.assertRaises(ApiError) as ctx:
            self._external(effective_from="2026-02-01",
                           effective_to="2026-01-01")
        self.assertEqual(ctx.exception.code, "EFFECTIVE_WINDOW_INVALID")
        ok = self._external(external_ref="EXT-EQ (fictional)",
                            effective_from="2026-01-01",
                            effective_to="2026-01-01")
        self.assertEqual(ok["effective_from"], "2026-01-01")

    def test_expired_window_never_relies(self):
        dec = self._external(effective_to="2020-01-01", conditions=MET)
        self.assertEqual(dec["reliance_status"], "blocked_expired")
        verified = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(verified["verification_status"], "verified")
        self.assertEqual(verified["reliance_status"], "blocked_expired")

    def test_future_window_withheld_then_verify_after_open(self):
        dec = self._external(effective_from=clock.never_day(), conditions=MET)
        self.assertEqual(dec["reliance_status"], "pending_verification")
        verified = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(verified["verification_status"], "verified")
        self.assertEqual(verified["reliance_status"], "pending_verification")
        # Window has since opened (row updated as a clock would); only a
        # fresh verification act completes reliance — no timer upgrade.
        self.store.conn.execute(
            "UPDATE decisions SET effective_from=? WHERE id=?",
            ("2020-01-01", dec["id"]))
        self.store.conn.commit()
        again = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(again["reliance_status"],
                         "verified_external_authorisation")

    def test_unmet_blocks_then_verifier_reattests(self):
        dec = self._external(conditions=UNMET)
        self.assertEqual(dec["reliance_status"], "blocked_conditions")
        # Both parties have now acted (record + verify) — still blocked.
        verified = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(verified["reliance_status"], "blocked_conditions")
        with self.assertRaises(ApiError) as ctx:
            signing.verify_decision(self.store, self.officer, dec["id"],
                                    conditions=[{"code": "OTHER",
                                                 "met": True}])
        self.assertEqual(ctx.exception.code, "CONDITIONS_MISMATCH")
        # The recorder re-attesting their own conditions: use an officer-
        # recorded decision so the recorder also holds decision_verify
        # (the preparer lacks the mandate and is refused earlier).
        dec2 = self._external(actor_obj=self.officer,
                              external_ref="EXT-RECORDER (fictional)",
                              conditions=UNMET)
        with self.assertRaises(ApiError) as ctx:
            signing.verify_decision(self.store, self.officer, dec2["id"],
                                    conditions=[{"code": "RETEST",
                                                 "met": True}])
        self.assertEqual(ctx.exception.code, "VERIFIER_MUST_DIFFER")
        done = signing.verify_decision(
            self.store, self.officer, dec["id"],
            conditions=[{"code": "RETEST", "met": True}])
        self.assertEqual(done["reliance_status"],
                         "verified_external_authorisation")
        self.assertTrue(done["conditions"][0]["met"])

    def test_verifier_must_not_be_issuer(self):
        dec = self._external(issuer_org_id=UTIL_ORG, issuer_person_id=MEERA,
                             external_ref="EXT-ISSUER (fictional)",
                             conditions=[])
        with self.assertRaises(ApiError) as ctx:
            signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(ctx.exception.code, "VERIFIER_IS_ISSUER")


class TestIntentIntegrity(Pr16Fixture):
    def test_receipt_never_authorisation(self):
        dec = self._record()
        self.assertFalse(dec["is_authorisation"])
        verified = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertFalse(verified["is_authorisation"])
        self.assertEqual(verified["reliance_status"], "recorded_receipt_only")

    def test_external_ref_and_recorder_separation_required(self):
        with self.assertRaises(ApiError) as ctx:
            self._external(external_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self._external(issuer_org_id=EPC_ORG,
                           external_ref="EXT-SELF (fictional)")
        self.assertEqual(ctx.exception.code, "RECORDER_CANNOT_BE_ISSUER")

    def test_duplicate_external_ref_per_revision_idempotent(self):
        first = self._external(external_ref="EXT-DUP16 (fictional)",
                               conditions=[])
        retry = self._external(external_ref="EXT-DUP16 (fictional)",
                               conditions=[])
        self.assertTrue(retry["duplicate"])
        self.assertEqual(retry["id"], first["id"])
        n = self.store.q1("SELECT COUNT(*) AS n FROM decisions WHERE "
                          "external_ref=?", ("EXT-DUP16 (fictional)",))["n"]
        self.assertEqual(n, 1)
        _, rev2, _ = self._sealed_batch()
        other = signing.record_decision(
            self.store, self.preparer, revision_id=rev2,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-DUP16 (fictional)", conditions=[])
        self.assertNotEqual(other["id"], first["id"])

    def test_decision_history_insertion_order(self):
        self._record(note="first (fictional)")
        self._record(note="second (fictional)")
        listed = signing.list_decisions(self.store, self.preparer, self.rev)
        notes = [d["note"] for d in listed if d["note"]]
        self.assertEqual(notes, ["first (fictional)", "second (fictional)"])


if __name__ == "__main__":
    unittest.main()
