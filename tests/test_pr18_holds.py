"""PR-18 hold integrity (ADR 23): terminal holds refuse lifecycle
transitions, release linkage is scope-bound, named parties resolve,
scope defaults are unambiguous-only, uncertainty can be resolved by the
duty owner, date bounds are whole days (ADR 21), and listings are
insertion-ordered. Pins: immediate imposition by default, explicit
future-effective scheduling, field confirmations never lift a hold."""
from datetime import timedelta

from app import cases, holds, signing
from app.errors import ApiError
from app.seed import ASHA, ISSUER_ORG, MEERA
from app.util import now_dt
from tests.test_iteration6_status_holds import StatusFixture, iso
from tests import clock


class TestPr18Holds(StatusFixture):
    def _released_hold(self):
        self.make_decision()
        h = self.hold()
        holds.release_hold(self.store, self.officer, h["id"],
                           release_kind="mistaken_concern",
                           reason="Wrong batch (fictional)",
                           basis_ref="Utility review UR-18 (fictional)")
        return h

    # ---------------------------------------------------------- terminal --
    def test_confirm_released_hold_refused_and_stays_released(self):
        h = self._released_hold()
        self.assertEqual(self.status()["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        with self.assertRaises(ApiError) as ctx:
            holds.confirm_hold(self.store, self.officer, h["id"],
                               issuer_ref="Duty officer (fictional)")
        self.assertEqual(ctx.exception.code, "HOLD_ALREADY_RELEASED")
        after = holds.get_hold(self.store, self.officer, h["id"])
        self.assertEqual(after["status"], "cleared_mistaken")
        self.assertEqual(self.status()["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")

    def test_acknowledge_and_correct_released_hold_refused(self):
        h = self._released_hold()
        with self.assertRaises(ApiError) as ctx:
            holds.acknowledge_hold(self.store, self.preparer, h["id"])
        self.assertEqual(ctx.exception.code, "HOLD_ALREADY_RELEASED")
        with self.assertRaises(ApiError) as ctx:
            holds.correct_hold_scope(self.store, self.officer, h["id"],
                                     scope_type="POINT", scope_id="P-2")
        self.assertEqual(ctx.exception.code, "HOLD_ALREADY_RELEASED")

    def test_field_confirmation_on_released_hold_is_additive_fact(self):
        # Factual reports survive release; they never change lifecycle.
        h = self._released_hold()
        after = holds.record_field_confirmation(
            self.store, self.preparer, h["id"], cessation_status="ceased",
            source_ref="Late field log (fictional)")
        self.assertEqual(after["status"], "cleared_mistaken")
        self.assertEqual(after["field_confirmations"][0]["cessation_status"], "ceased")

    # ----------------------------------------------------- release linkage
    def test_release_with_other_batchs_decision_refused(self):
        self.make_decision()
        h = self.hold()
        other = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="1 kL", opening_state="measured",
                                   event_purpose="COMMISSIONING_DISCHARGE")
        orev = other["revisions"][0]["id"]
        dec = signing.record_decision(
            self.store, self.reviewer, revision_id=orev,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="OTHER-18 (fictional)",
            effective_from=iso(now_dt() - timedelta(hours=1)),
            effective_to=iso(now_dt() + timedelta(hours=1)),
            conditions=[{"code": "R", "description": "met (fictional)", "met": True}])
        dec = signing.verify_decision(self.store, self.officer, dec["id"])
        with self.assertRaises(ApiError) as ctx:
            holds.release_hold(self.store, self.officer, h["id"],
                               release_kind="revocation",
                               reason="Lifted elsewhere (fictional)",
                               linked_decision_id=dec["id"])
        self.assertEqual(ctx.exception.code, "LINKED_DECISION_SCOPE_MISMATCH")
        self.assertEqual(holds.get_hold(self.store, self.officer, h["id"])["status"],
                         "protective")

    # ------------------------------------------------------ named parties --
    def test_ghost_issuer_refs_refused_on_record(self):
        with self.assertRaises(ApiError) as ctx:
            holds.record_hold(self.store, self.preparer, batch_id=self.batch["id"],
                              revision_id=self.rev,
                              issuer_person_id="PER-GHOST-DEMO",
                              concern_text="ghost (fictional)")
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")
        with self.assertRaises(ApiError) as ctx:
            holds.record_hold(self.store, self.preparer, batch_id=self.batch["id"],
                              revision_id=self.rev, issuer_org_id="ORG-GHOST-DEMO",
                              concern_text="ghost (fictional)")
        self.assertEqual(ctx.exception.code, "ORG_UNKNOWN")

    def test_ghost_ack_refs_refused_on_confirm_and_acknowledge(self):
        h = self.hold()
        with self.assertRaises(ApiError) as ctx:
            holds.confirm_hold(self.store, self.officer, h["id"],
                               acknowledged_by_person="PER-GHOST-DEMO")
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")
        with self.assertRaises(ApiError) as ctx:
            holds.acknowledge_hold(self.store, self.preparer, h["id"],
                                   acknowledged_by_person="PER-GHOST-DEMO")
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")

    def test_ack_for_another_person_requires_hold_confirm(self):
        # PRD persona table: a field reporter may not assert receipt for a
        # different person; a duty officer (hold_confirm) may record it.
        h = self.hold()
        with self.assertRaises(ApiError) as ctx:
            holds.acknowledge_hold(self.store, self.preparer, h["id"],
                                   acknowledged_by_person=MEERA)
        self.assertEqual(ctx.exception.status, 403)
        # Self-acknowledgement by the reporter is fine.
        mine = holds.acknowledge_hold(self.store, self.preparer, h["id"])
        self.assertEqual(mine["acknowledged_by_person"], ASHA)
        # The officer records MEERA's acknowledgement.
        theirs = holds.acknowledge_hold(self.store, self.officer, h["id"],
                                        acknowledged_by_person=MEERA)
        self.assertEqual(theirs["acknowledged_by_person"], MEERA)

    # ------------------------------------------------------------- scope --
    def test_ambiguous_authority_default_refused(self):
        with self.assertRaises(ApiError) as ctx:
            holds.record_hold(self.store, self.officer, batch_id=self.batch["id"],
                              revision_id=self.rev, scope_type="AUTHORITY")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_single_candidate_point_default_allowed(self):
        h = holds.record_hold(self.store, self.preparer, batch_id=self.batch["id"],
                              revision_id=self.rev, scope_type="POINT")
        self.assertEqual((h["scope_type"], h["scope_id"]), ("POINT", "P-2"))

    # -------------------------------------------------------- uncertainty --
    def test_uncertainty_resolvable_by_officer_and_sibling_freed(self):
        h = self.hold(scope_uncertain=True)
        sibling = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                     opening_litres_raw="1 kL", opening_state="measured",
                                     event_purpose="COMMISSIONING_DISCHARGE")
        sib_before = statussvc_status(self, sibling["id"])
        self.assertEqual(sib_before["status"], "HELD")
        corrected = holds.correct_hold_scope(
            self.store, self.officer, h["id"], scope_type="BATCH",
            scope_id=self.batch["id"], scope_uncertain=False,
            reason="Scope resolved by duty owner (fictional)")
        self.assertEqual(corrected["scope_uncertain"], 0)
        self.assertEqual(corrected["programme_flagged"], 0)
        self.assertNotIn("SCOPE_UNCERTAIN", corrected["flags"])
        self.assertNotIn("PARENT_PROGRAMME_FLAGGED", corrected["flags"])
        # The hold itself still covers its own batch; the sibling is freed.
        self.assertEqual(self.status()["status"], "HELD")
        sib_after = statussvc_status(self, sibling["id"])
        self.assertNotEqual(sib_after["status"], "HELD")
        self.assertNotIn("PARENT_PROGRAMME_FLAGGED_FOR_SCOPE_REVIEW",
                         sib_after["reason_codes"])

    def test_uncertainty_kept_when_correction_omits_it(self):
        h = self.hold(scope_uncertain=True)
        corrected = holds.correct_hold_scope(
            self.store, self.officer, h["id"], scope_type="POINT", scope_id="P-2",
            reason="Moved to point, still resolving (fictional)")
        self.assertEqual(corrected["scope_uncertain"], 1)
        self.assertIn("SCOPE_UNCERTAIN", corrected["flags"])

    # ------------------------------------------------------------ bounds --
    def test_date_only_bounds_whole_day_semantics(self):
        self.make_decision()
        h = holds.record_hold(self.store, self.preparer, batch_id=self.batch["id"],
                              revision_id=self.rev, occurred_at="2020-01-01",
                              effective_from="2020-01-01", effective_to=clock.never_day(),
                              concern_text="date-bounded (fictional)")
        self.assertEqual(h["occurred_at"], "2020-01-01T00:00:00Z")
        self.assertEqual(self.status()["status"], "HELD")
        # A `to` date in the past is exclusive at that day's end: expired.
        holds.release_hold(self.store, self.officer, h["id"],
                           release_kind="mistaken_concern",
                           reason="Rescored (fictional)",
                           basis_ref="Utility review UR-18b (fictional)")
        stale = holds.record_hold(self.store, self.preparer, batch_id=self.batch["id"],
                                  revision_id=self.rev, occurred_at="2020-01-01",
                                  effective_from="2020-01-01", effective_to="2020-01-02",
                                  concern_text="already ended (fictional)")
        self.assertEqual(stale["effective_to"], "2020-01-03T00:00:00Z")
        self.assertEqual(self.status()["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")

    def test_future_effective_hold_scheduled_not_yet_covering(self):
        self.make_decision()
        holds.record_hold(self.store, self.preparer, batch_id=self.batch["id"],
                          revision_id=self.rev,
                          effective_from=iso(now_dt() + timedelta(days=1)),
                          concern_text="starts tomorrow (fictional)")
        self.assertEqual(self.status()["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        later = self.status(as_of=iso(now_dt() + timedelta(days=2)))
        self.assertEqual(later["status"], "HELD")

    # ----------------------------------------------------------- ordering --
    def test_hold_list_insertion_order_within_same_second(self):
        ids = [self.hold(concern_text=f"h{i} (fictional)")["id"] for i in range(4)]
        listed = [r["id"] for r in holds.list_holds(self.store, self.preparer,
                                                    self.batch["id"])]
        self.assertEqual(listed, ids)


def statussvc_status(fx, batch_id):
    from app import status as statussvc
    return statussvc.compute_status(fx.store, fx.preparer, batch_id)
