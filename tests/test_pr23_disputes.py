"""PR-23 dispute integrity (ADR 28): actor-bound challenger identity,
resolved parties, two-sided reviewer independence, batch-bound linkage,
challenger withdrawal, typed/deduped evidence, append-only
counterstatements, insertion-ordered listings."""
from app import disputes
from app.errors import ApiError
from app.seed import ASHA, FARAH, KABIR, MEERA, UTIL_ORG
from tests.test_iteration6_actuals import CloseoutFixture

GHOST = "PER-GHOST-DEMO"
GHO = "ORG-GHOST-DEMO"


class TestPr23Disputes(CloseoutFixture):
    _counter = 0

    def _dispute(self, actor=None, **kw):
        actor = actor or self.preparer
        kw.setdefault("target_type", "execution_report")
        if "target_id" not in kw:
            type(self)._counter += 1
            kw["target_id"] = self.execution(
                source=f"EXE-PR23-{type(self)._counter}")["id"]
        kw.setdefault("counterstatement", "I dispute this (fictional)")
        return disputes.create_dispute(self.store, actor,
                                       batch_id=self.batch["id"], **kw)

    # ---------------------------------------------------------------- parties
    def test_ghost_parties_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self._dispute(independent_reviewer_person_id=GHOST)
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")
        with self.assertRaises(ApiError) as ctx:
            self._dispute(independent_reviewer_org_id=GHO)
        self.assertEqual(ctx.exception.code, "ORG_UNKNOWN")
        d = self._dispute()
        with self.assertRaises(ApiError) as ctx:
            disputes.assign_reviewer(self.store, self.officer, d["id"],
                                     independent_reviewer_person_id=GHOST)
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")

    def test_challenger_identity_is_actor_bound(self):
        with self.assertRaises(ApiError) as ctx:
            self._dispute(challenger_person_id=FARAH)  # actor is ASHA
        self.assertEqual(ctx.exception.code, "CHALLENGER_MISMATCH")
        with self.assertRaises(ApiError) as ctx:
            self._dispute(challenger_org_id=UTIL_ORG)  # actor acts for EPC
        self.assertEqual(ctx.exception.code, "CHALLENGER_MISMATCH")
        ok = self._dispute(challenger_person_id=ASHA)
        self.assertEqual(ok["challenger_person_id"], ASHA)

    # --------------------------------------------------------------- linkage
    def test_ghost_revision_and_foreign_closeout_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self._dispute(revision_id="REV-GHOST-DEMO")
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(ApiError) as ctx:
            self._dispute(closeout_run_id="CLS-GHOST-DEMO")
        self.assertEqual(ctx.exception.status, 404)

    def test_reopen_requires_latest_closed_link(self):
        first = self._complete_closeout()
        second = self._complete_closeout()
        older = self._dispute(target_type="closeout_run", target_id=first["id"])
        self.assertFalse(older["reopened_closeout"])
        via_param = self._dispute(closeout_run_id=first["id"])
        self.assertFalse(via_param["reopened_closeout"])
        self.assertEqual(via_param["closeout_run_id"], first["id"])
        latest = self._dispute(target_type="closeout_run", target_id=second["id"])
        self.assertTrue(latest["reopened_closeout"])

    def test_blocked_closeout_does_not_reopen(self):
        from app import closeout as closeout_svc
        blocked = closeout_svc.create_closeout(
            self.store, self.officer, self.batch["id"], revision_id=self.rev,
            tolerance_litres_raw="0 L",
            tolerance_basis_ref="Demo (fictional)")
        self.assertEqual(blocked["outcome"], "BLOCKED")
        d = self._dispute(target_type="closeout_run", target_id=blocked["id"])
        self.assertFalse(d["reopened_closeout"])

    # ------------------------------------------------------------ independence
    def test_reviewer_cannot_be_target_owner(self):
        # Officer challenges ASHA's execution report; ASHA (its reporter)
        # must not review it.
        with self.assertRaises(ApiError) as ctx:
            self._dispute(actor=self.officer, independent_reviewer_person_id=ASHA)
        self.assertEqual(ctx.exception.code, "REVIEWER_MUST_BE_INDEPENDENT")
        d = self._dispute(actor=self.officer)
        with self.assertRaises(ApiError) as ctx:
            disputes.assign_reviewer(self.store, self.officer, d["id"],
                                     independent_reviewer_person_id=ASHA)
        self.assertEqual(ctx.exception.code, "REVIEWER_MUST_BE_INDEPENDENT")

    def test_challenger_can_withdraw_own_dispute(self):
        d = self._dispute()  # challenger ASHA holds dispute_open only
        out = disputes.resolve_dispute(
            self.store, self.preparer, d["id"], outcome="withdrawn",
            resolution_text="Withdrawing my challenge (fictional)")
        self.assertEqual(out["status"], "withdrawn")
        with self.assertRaises(ApiError) as ctx:
            disputes.add_evidence(self.store, self.preparer, d["id"],
                                  evidence_ref="EV-LATE-23")
        self.assertEqual(ctx.exception.code, "DISPUTE_ALREADY_RESOLVED")

    # ---------------------------------------------------------------- evidence
    def test_evidence_lists_typed_and_deduped(self):
        with self.assertRaises(ApiError) as ctx:
            self._dispute(evidence_refs=["EV-23"], evidence_kinds="receipt")
        self.assertEqual(ctx.exception.status, 422)
        with self.assertRaises(ApiError) as ctx:
            self._dispute(evidence_refs="EV-23")
        self.assertEqual(ctx.exception.status, 422)
        d = self._dispute(evidence_refs=["EV-23"], evidence_kinds=["receipt"])
        self.assertEqual(d["evidence"][0]["evidence_kind"], "receipt")
        with self.assertRaises(ApiError) as ctx:
            disputes.add_evidence(self.store, self.preparer, d["id"],
                                  evidence_ref="EV-23")
        self.assertEqual(ctx.exception.code, "DUPLICATE_EVIDENCE")
        with self.assertRaises(ApiError) as ctx:
            self._dispute(evidence_refs=["EV-DUP", "EV-DUP"])
        self.assertEqual(ctx.exception.code, "DUPLICATE_EVIDENCE")

    # --------------------------------------------------------- counterstatement
    def test_counterstatement_appends_never_overwrites(self):
        d = self._dispute(counterstatement="FIRST statement (fictional)")
        upd = disputes.record_counterstatement(
            self.store, self.officer, d["id"],
            counterstatement="SECOND statement (fictional)")
        self.assertIn("FIRST statement (fictional)", upd["counterstatement"])
        self.assertIn("SECOND statement (fictional)", upd["counterstatement"])

    # ---------------------------------------------------------------- ordering
    def test_listing_insertion_order(self):
        rid = self.execution()["id"]
        ids = [self._dispute(target_id=rid,
                             counterstatement=f"stmt {i} (fictional)")["id"]
               for i in range(3)]
        listed = [x["id"] for x in disputes.list_disputes(
            self.store, self.officer, self.batch["id"])]
        self.assertEqual(listed, ids)
        d = self._dispute()
        for ref in ("EV-A23", "EV-B23", "EV-C23"):
            disputes.add_evidence(self.store, self.preparer, d["id"],
                                  evidence_ref=ref)
        got = disputes.get_dispute(self.store, self.officer, d["id"])
        self.assertEqual([e["evidence_ref"] for e in got["evidence"]],
                         ["EV-A23", "EV-B23", "EV-C23"])
