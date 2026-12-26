"""PR-14 review audit tests (ADR 19): assignee resolution + independence,
one active review, assignee-bound questioning, question completeness and
idempotency, resolver identity binding, preparer view + version compare."""
import unittest

from app import cases, projects, reviews, submissions
from app.seed import ASHA, EPC_ORG, FARAH, MEERA, ROHAN, UTIL_ORG
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store

Q = dict(category="missing_evidence",
         field_ref="quantity.measurement_source",
         clause_ref="Demo cl. 9 (fictional)",
         message="Source missing (fictional)",
         next_owner_person_id=ASHA)


class Pr14Fixture(unittest.TestCase):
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
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")

    def _assign(self, **kw):
        kw.setdefault("assignee_person_id", ROHAN)
        return reviews.assign_review(self.store, self.admin,
                                     revision_id=self.rev, **kw)

    def _review_with_question(self):
        review = self._assign()
        asked = reviews.add_question(
            self.store, self.reviewer, review_id=review["id"], **Q)
        return review, asked["questions"][-1]["id"]


class TestAssignIntegrity(Pr14Fixture):
    def test_ghost_assignee_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self._assign(assignee_person_id="PER-GHOST-DEMO")
        self.assertEqual(ctx.exception.code, "ASSIGNEE_UNRESOLVED")

    def test_assignee_org_must_match_membership(self):
        with self.assertRaises(ApiError) as ctx:
            self._assign(assignee_org_id=EPC_ORG)  # ROHAN sits in UTIL
        self.assertEqual(ctx.exception.code, "ASSIGNEE_ORG_MISMATCH")
        with self.assertRaises(ApiError) as ctx:
            self._assign(assignee_org_id="ORG-GHOST")
        self.assertEqual(ctx.exception.code, "ASSIGNEE_ORG_MISMATCH")
        ok = self._assign(assignee_org_id=UTIL_ORG)
        self.assertEqual(ok["assignee_org_id"], UTIL_ORG)

    def test_self_assignment_and_preparer_as_reviewer_refused(self):
        with self.assertRaises(ApiError) as ctx:
            reviews.assign_review(self.store, self.reviewer,
                                  revision_id=self.rev,
                                  assignee_person_id=ROHAN)
        self.assertEqual(ctx.exception.code, "REVIEW_SELF_ASSIGNMENT")
        with self.assertRaises(ApiError) as ctx:
            self._assign(assignee_person_id=ASHA)  # the preparer
        self.assertEqual(ctx.exception.code, "REVIEWER_IS_PREPARER")

    def test_due_at_validated_and_normalised(self):
        for bad in ("next week-ish", "2026-10-09"):
            with self.subTest(bad=bad):
                with self.assertRaises(ApiError) as ctx:
                    self._assign(due_at=bad)
                self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        ok = self._assign(due_at="2026-10-09T10:00:00+05:30")
        self.assertEqual(ok["due_at"], "2026-10-09T04:30:00Z")

    def test_one_active_review_retry_and_conflict(self):
        first = self._assign()
        retry = self._assign()
        self.assertTrue(retry["duplicate"])
        self.assertEqual(retry["id"], first["id"])
        n = self.store.q1("SELECT COUNT(*) AS n FROM reviews "
                          "WHERE revision_id=?", (self.rev,))["n"]
        self.assertEqual(n, 1)
        with self.assertRaises(ApiError) as ctx:
            self._assign(assignee_person_id=MEERA)
        self.assertEqual(ctx.exception.code, "REVIEW_ALREADY_ACTIVE")

    def test_superseded_revision_refused(self):
        cases.add_revision(self.store, self.preparer,
                           batch_id=self.batch["id"], kind="material",
                           change_reason="successor (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self._assign()
        self.assertEqual(ctx.exception.code, "REVISION_SUPERSEDED")
        self.assertEqual(ctx.exception.status, 409)

    def test_reassignment_after_completion_allowed(self):
        review, qid = self._review_with_question()
        reviews.resolve_question(self.store, self.preparer, question_id=qid,
                                 resolution_text="Gauge log (fictional)")
        again = self._assign(assignee_person_id=MEERA)
        self.assertNotEqual(again["id"], review["id"])
        self.assertEqual(again["status"], "assigned")


class TestQuestionIntegrity(Pr14Fixture):
    def test_only_assignee_asks(self):
        review = self._assign()
        with self.assertRaises(ApiError) as ctx:
            reviews.add_question(self.store, self.admin,
                                 review_id=review["id"], **Q)
        self.assertEqual(ctx.exception.code, "NOT_REVIEW_ASSIGNEE")

    def test_question_completeness_required(self):
        review = self._assign()
        cases_missing = [
            ({k: v for k, v in Q.items() if k != "field_ref"}, "field_ref"),
            ({k: v for k, v in Q.items() if k != "clause_ref"}, "clause_ref"),
            ({k: v for k, v in Q.items()
              if k != "next_owner_person_id"}, "next_owner"),
        ]
        for kw, field in cases_missing:
            with self.subTest(field=field):
                with self.assertRaises(ApiError) as ctx:
                    reviews.add_question(
                        self.store, self.reviewer,
                        review_id=review["id"], **kw)
                self.assertEqual(ctx.exception.code, "MISSING_BASIS")
                self.assertEqual(ctx.exception.extra["missing_field"], field)
        with self.assertRaises(ApiError) as ctx:
            reviews.add_question(
                self.store, self.reviewer, review_id=review["id"],
                **{**Q, "next_owner_person_id": "PER-GHOST-DEMO"})
        self.assertEqual(ctx.exception.code, "NEXT_OWNER_UNRESOLVED")
        with self.assertRaises(ApiError) as ctx:
            reviews.add_question(
                self.store, self.reviewer, review_id=review["id"],
                **{k: v for k, v in Q.items()
                   if k != "next_owner_person_id"},
                next_owner_org_id="ORG-GHOST")
        self.assertEqual(ctx.exception.code, "NEXT_OWNER_ORG_UNKNOWN")

    def test_identical_question_retry_idempotent(self):
        review = self._assign()
        first = reviews.add_question(
            self.store, self.reviewer, review_id=review["id"], **Q)
        qid = first["questions"][0]["id"]
        retry = reviews.add_question(
            self.store, self.reviewer, review_id=review["id"], **Q)
        self.assertTrue(retry["duplicate"])
        self.assertEqual(retry["duplicate_question_id"], qid)
        n = self.store.q1("SELECT COUNT(*) AS n FROM review_questions "
                          "WHERE review_id=?", (review["id"],))["n"]
        self.assertEqual(n, 1)
        other = reviews.add_question(
            self.store, self.reviewer, review_id=review["id"],
            **{**Q, "message": "And the calibration cert? (fictional)"})
        self.assertEqual(len(other["questions"]), 2)

    def test_completed_review_refuses_new_questions(self):
        review, qid = self._review_with_question()
        reviews.resolve_question(self.store, self.preparer, question_id=qid,
                                 resolution_text="Gauge log (fictional)")
        with self.assertRaises(ApiError) as ctx:
            reviews.add_question(self.store, self.reviewer,
                                 review_id=review["id"], **Q)
        self.assertEqual(ctx.exception.code, "REVIEW_COMPLETED")
        row = self.store.q1("SELECT status FROM reviews WHERE id=?",
                            (review["id"],))
        self.assertEqual(row["status"], "completed")


class TestResolutionIntegrity(Pr14Fixture):
    def test_asker_cannot_resolve_and_only_next_owner(self):
        _, qid = self._review_with_question()
        with self.assertRaises(ApiError) as ctx:
            reviews.resolve_question(self.store, self.reviewer,
                                     question_id=qid,
                                     resolution_text="Self (fictional)")
        self.assertEqual(ctx.exception.code, "QUESTION_ASKER_CANNOT_RESOLVE")
        with self.assertRaises(ApiError) as ctx:
            reviews.resolve_question(self.store, self.admin, question_id=qid,
                                     resolution_text="Not mine (fictional)")
        self.assertEqual(ctx.exception.code, "NOT_NEXT_OWNER")
        done = reviews.resolve_question(
            self.store, self.preparer, question_id=qid,
            resolution_text="Gauge log on record (fictional)",
            resolution_evidence_ref="EVD-GAUGE-1")
        item = done["questions"][0]
        self.assertEqual(item["resolved_by_person"], ASHA)
        self.assertIsNotNone(item["resolved_at"])
        self.assertEqual(done["status"], "completed")

    def test_resolution_terminal_and_preserved(self):
        review, qid = self._review_with_question()
        reviews.resolve_question(self.store, self.preparer, question_id=qid,
                                 resolution_text="Gauge log (fictional)")
        with self.assertRaises(ApiError) as ctx:
            reviews.resolve_question(self.store, self.preparer,
                                     question_id=qid,
                                     resolution_text="Rewrite (fictional)")
        self.assertEqual(ctx.exception.code, "QUESTION_ALREADY_RESOLVED")
        item = reviews.get_review(self.store, self.preparer,
                                  review["id"])["questions"][0]
        self.assertEqual(item["resolution_text"], "Gauge log (fictional)")

    def test_preparer_view_and_version_comparison(self):
        review = self._assign()
        reviews.add_question(self.store, self.reviewer,
                             review_id=review["id"], **Q)
        reviews.add_question(
            self.store, self.reviewer, review_id=review["id"],
            **{**Q, "category": "substantive_objection",
               "field_ref": "quantity.raw",
               "message": "Basis disputed (fictional)"})
        view = reviews.list_questions_for_revision(
            self.store, self.preparer, self.rev)
        self.assertEqual([v["next_action"] for v in view],
                         ["SUPPLY_EVIDENCE", "RESPOND_TO_OBJECTION"])
        self.assertEqual(view[0]["clause_ref"], "Demo cl. 9 (fictional)")
        self.assertEqual(view[0]["next_owner_person_id"], ASHA)
        # Resubmission: successor revision; reviewer compares versions.
        rev2 = cases.add_revision(self.store, self.preparer,
                                  batch_id=self.batch["id"], kind="material",
                                  change_reason="address review (fictional)")
        cases.set_quantity(self.store, self.preparer,
                           revision_id=rev2["id"], raw="11 kL",
                           state="measured",
                           measurement_source="Tank gauge (fictional)")
        diff = submissions.compare_revisions(
            self.store, self.reviewer, self.rev, rev2["id"])
        self.assertTrue(diff["changed"])
        self.assertIn("quantity",
                      {d["area"] for d in diff["diffs"]})
        # v1 questions survive resubmission untouched.
        view_after = reviews.list_questions_for_revision(
            self.store, self.preparer, self.rev)
        self.assertEqual(len(view_after), 2)


if __name__ == "__main__":
    unittest.main()
