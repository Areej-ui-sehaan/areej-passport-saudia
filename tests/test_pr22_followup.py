"""PR-22 follow-up integrity (ADR 27): definition bounds bind assignments,
corrections are explicit, derivation never overrides a report nor
manufactures NO_IMPACT, positive claims need coverage+source, parties
resolve, window_days is strict, definition replay is honest, bounds are
whole-day and never future."""
from datetime import timedelta

from app import followups, signing
from app.errors import ApiError
from app.seed import UTIL_ORG
from app.util import now_dt
from tests.test_iteration6_status_holds import StatusFixture, iso

GHOST = "PER-GHOST-DEMO"


class TestPr22Followup(StatusFixture):
    def _definition(self, code="FU-22", **kw):
        kw.setdefault("window_days", 7)
        return followups.create_definition(self.store, self.officer,
                                           project_id=self.pid, code=code, **kw)

    def _assignment(self, definition_id=None, **kw):
        definition_id = definition_id or self._definition()["id"]
        kw.setdefault("revision_id", self.rev)
        return followups.assign_followup(self.store, self.officer,
                                         batch_id=self.batch["id"],
                                         definition_id=definition_id, **kw)

    # ----------------------------------------------------------- window_days --
    def test_window_days_strict(self):
        for bad in (True, 2.5):
            with self.assertRaises(ApiError) as ctx:
                self._definition(code=f"FU-BAD-{bad}", window_days=bad)
            self.assertEqual(ctx.exception.status, 422)
        ok = self._definition(code="FU-STR7", window_days="7")
        self.assertEqual(ok["window_days"], 7)

    # ---------------------------------------------------------------- parties --
    def test_ghost_parties_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self._definition(code="FU-GH1", approved_by_person=GHOST)
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")
        with self.assertRaises(ApiError) as ctx:
            self._assignment(assignee_person_id=GHOST)
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")
        a = self._assignment()
        with self.assertRaises(ApiError) as ctx:
            followups.record_outcome(self.store, self.preparer, a["id"],
                                     outcome_code="UNKNOWN",
                                     reviewer_person_id=GHOST)
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")

    # ------------------------------------------------------------ window bounds
    def test_assignment_span_capped_by_definition_days(self):
        d = self._definition(code="FU-SPAN")
        with self.assertRaises(ApiError) as ctx:
            self._assignment(d["id"], window_end=iso(now_dt() + timedelta(days=30)))
        self.assertEqual(ctx.exception.code, "WINDOW_EXCEEDS_DEFINITION")
        ok = self._assignment(d["id"], window_end=iso(now_dt() + timedelta(days=3)))
        self.assertEqual(ok["derived_outcome_code"], "UNKNOWN")

    def test_fixed_definition_bounds_and_default_start(self):
        d = self._definition(code="FU-FIXED22", window_days=None,
                             window_start="2020-01-01T00:00:00Z",
                             window_end="2020-01-08T00:00:00Z")
        a = self._assignment(d["id"])
        self.assertEqual(a["window_start"], "2020-01-01T00:00:00Z")
        self.assertEqual(a["window_end"], "2020-01-08T00:00:00Z")
        with self.assertRaises(ApiError) as ctx:
            self._assignment(d["id"], window_start="2019-12-31T00:00:00Z")
        self.assertEqual(ctx.exception.code, "WINDOW_OUTSIDE_DEFINITION")

    def test_ghost_revision_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self._assignment(revision_id="REV-GHOST-DEMO")
        self.assertEqual(ctx.exception.status, 404)

    # ------------------------------------------------------------- corrections
    def test_second_outcome_requires_correction_link(self):
        a = self._assignment()
        first = followups.record_outcome(
            self.store, self.preparer, a["id"], outcome_code="NO_IMPACT",
            coverage_text="covered (fictional)", source_ref="OBS-22")
        with self.assertRaises(ApiError) as ctx:
            followups.record_outcome(
                self.store, self.preparer, a["id"], outcome_code="IMPACT_OBSERVED",
                coverage_text="plume (fictional)", source_ref="OBS-22B")
        self.assertEqual(ctx.exception.code, "CORRECTION_REQUIRED")
        corrected = followups.record_outcome(
            self.store, self.preparer, a["id"], outcome_code="IMPACT_OBSERVED",
            coverage_text="plume (fictional)", source_ref="OBS-22B",
            correction_of_id=first["outcomes"][0]["id"])
        self.assertEqual(corrected["derived_outcome_code"], "IMPACT_OBSERVED")

    # ------------------------------------------------------------ basis claims
    def test_positive_claims_require_coverage_and_source(self):
        a = self._assignment()
        with self.assertRaises(ApiError) as ctx:
            followups.record_outcome(self.store, self.preparer, a["id"],
                                     outcome_code="NO_IMPACT")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        ok = followups.record_outcome(
            self.store, self.preparer, a["id"], outcome_code="NO_IMPACT",
            coverage_text="full window (fictional)", source_ref="OBS-22C")
        self.assertEqual(ok["derived_outcome_code"], "NO_IMPACT")

    # -------------------------------------------------------------- derivation
    def test_reported_outcome_wins_over_no_exposure_derivation(self):
        dec = signing.record_decision(
            self.store, self.reviewer, revision_id=self.rev, intent="REFUSAL",
            issuer_org_id=UTIL_ORG, external_ref="REF-22 (fictional)")
        signing.verify_decision(self.store, self.officer, dec["id"])
        a = self._assignment()
        self.assertEqual(a["derived_outcome_code"], "NO_EXPOSURE")
        recorded = followups.record_outcome(
            self.store, self.preparer, a["id"], outcome_code="IMPACT_OBSERVED",
            coverage_text="seen (fictional)", source_ref="OBS-22D")
        self.assertEqual(recorded["derived_outcome_code"], "IMPACT_OBSERVED")
        self.assertEqual(recorded["derived_outcome"]["basis"],
                         "latest_reported_outcome")

    def test_missing_report_unknown_never_no_impact(self):
        a = self._assignment()
        self.assertEqual(a["derived_outcome_code"], "UNKNOWN")
        self.assertEqual(a["derived_outcome_label"], "Unknown")

    # ------------------------------------------------------------- definition
    def test_definition_replay_conflict_and_idempotent(self):
        d1 = self._definition(code="FU-REPLAY", window_days=7)
        again = self._definition(code="FU-REPLAY", window_days=7)
        self.assertEqual(again["id"], d1["id"])
        with self.assertRaises(ApiError) as ctx:
            self._definition(code="FU-REPLAY", window_days=30)
        self.assertEqual(ctx.exception.code, "DEFINITION_CODE_CONFLICT")

    # ------------------------------------------------------------------- time
    def test_reported_at_future_and_date_only(self):
        a = self._assignment()
        with self.assertRaises(ApiError) as ctx:
            followups.record_outcome(
                self.store, self.preparer, a["id"], outcome_code="UNKNOWN",
                reported_at=iso(now_dt() + timedelta(days=3)))
        self.assertEqual(ctx.exception.code, "OUTCOME_IN_FUTURE")
        ok = followups.record_outcome(
            self.store, self.preparer, a["id"], outcome_code="UNKNOWN",
            reported_at="2026-12-20")
        self.assertEqual(ok["outcomes"][0]["reported_at"], "2026-12-20T00:00:00Z")
