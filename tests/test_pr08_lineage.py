"""PR-08 / Lineage audit tests (PRD §04 PR-08 row).

Acceptance under test:
* split the fictional batch; child volumes reserved once; a second child
  allocation exceeding the parent remainder is rejected (PR-2, retained);
* coherence: allocation equals a recorded child opening, no self-splits,
  one split-parent per child, no lineage cycles, no splits from closed
  batches - all race-safe inside the write transaction;
* merges are linked explicitly with a reason (never automatic), the
  merged batch closes, and lineage shows the edge from both sides;
* administrative revisions are tracked separately from physical change:
  comparison flags physical edits hiding under an administrative kind.
"""
import threading
import unittest

from app import cases, projects, submissions
from app.errors import ApiError
from app.seed import ASHA, FARAH
from tests.support import actor, project_id, seeded_store

# Imported inside the class that needs a second project (pattern from
# test_iteration6_status_holds).


class LineageFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.pid = project_id(self.store)

    def mk(self, opening="12 kL", **kw):
        return cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                  opening_litres_raw=opening,
                                  opening_state="measured", **kw)

    def split(self, parent, child, amt):
        return cases.split_batch(self.store, self.preparer,
                                 parent_batch_id=parent["id"],
                                 child_batch_id=child["id"],
                                 allocated_litres_raw=amt)


class TestSplitCoherence(LineageFixture):
    def test_child_opening_must_match_allocation(self):
        parent, child = self.mk("12 kL"), self.mk("50 kL")
        with self.assertRaises(ApiError) as ctx:
            self.split(parent, child, "1 kL")
        self.assertEqual(ctx.exception.code, "SPLIT_ALLOCATION_MISMATCH")
        self.assertEqual(ctx.exception.extra["allocated_litres"], "1000")
        self.assertEqual(ctx.exception.extra["child_opening_litres"], "50000")
        # Nothing was reserved by the refused attempt.
        self.assertEqual(cases.remaining_parent_volume(self.store, parent["id"]),
                         "12000")

    def test_unknown_opening_child_may_be_allocated(self):
        parent = self.mk("9 kL")
        child = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_state="unknown")
        out = self.split(parent, child, "2 kL")
        self.assertEqual(out["remaining_parent_litres"], "7000")

    def test_self_split_refused(self):
        parent = self.mk("12 kL")
        with self.assertRaises(ApiError) as ctx:
            self.split(parent, parent, "1 kL")
        self.assertEqual(ctx.exception.code, "SPLIT_SELF")

    def test_child_has_only_one_split_parent(self):
        p1, p2, child = self.mk("12 kL"), self.mk("12 kL"), self.mk("3 kL")
        self.split(p1, child, "3 kL")
        with self.assertRaises(ApiError) as ctx:
            self.split(p2, child, "3 kL")
        self.assertEqual(ctx.exception.code, "CHILD_ALREADY_HAS_PARENT")

    def test_lineage_cycle_refused(self):
        # Equal openings isolate the cycle check from the mismatch check.
        a, b = self.mk("4 kL"), self.mk("4 kL")
        self.split(a, b, "4 kL")
        with self.assertRaises(ApiError) as ctx:
            self.split(b, a, "4 kL")
        self.assertEqual(ctx.exception.code, "SPLIT_CYCLE")

    def test_concurrent_splits_of_same_child_exactly_one_wins(self):
        # Failure injection: two parents race to adopt the same child;
        # the single-parent invariant must survive the race inside tx.
        p1, p2, child = self.mk("12 kL"), self.mk("12 kL"), self.mk("7 kL")
        barrier = threading.Barrier(2)
        outcomes = []

        def adopt(parent):
            barrier.wait(timeout=10)
            try:
                self.split(parent, child, "7 kL")
                outcomes.append("ok")
            except ApiError as exc:
                outcomes.append(exc.code)

        threads = [threading.Thread(target=adopt, args=(p,))
                   for p in (p1, p2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(sorted(outcomes), ["CHILD_ALREADY_HAS_PARENT", "ok"])
        self.assertTrue(self.store.verify_chain())


class TestMerge(LineageFixture):
    def test_merge_links_lineage_and_closes_merged_batch(self):
        survivor, merged = self.mk("8 kL"), self.mk("4 kL")
        out = cases.merge_batches(
            self.store, self.preparer, surviving_batch_id=survivor["id"],
            merged_batch_id=merged["id"],
            reason="two tanks combined after maintenance (fictional)")
        self.assertTrue(out["merge_id"])
        fwd = cases.batch_lineage(self.store, self.preparer, survivor["id"])
        self.assertEqual(fwd["prior_batches"][0]["relation"], "merge")
        self.assertEqual(fwd["prior_batches"][0]["prior_batch_id"], merged["id"])
        back = cases.batch_lineage(self.store, self.preparer, merged["id"])
        self.assertEqual(back["child_batches"][0]["relation"], "merge")
        self.assertEqual(back["child_batches"][0]["child_batch_id"], survivor["id"])
        # The merged batch is closed for new assertions but stays readable.
        closed = cases.get_batch(self.store, self.preparer, merged["id"])
        self.assertEqual(closed["status"], "closed")
        self.assertIsNotNone(closed["closed_at"])
        with self.assertRaises(ApiError) as ctx:
            cases.add_revision(self.store, self.preparer, batch_id=merged["id"],
                               kind="material", change_reason="post-merge edit")
        self.assertEqual(ctx.exception.code, "BATCH_CLOSED")
        with self.assertRaises(ApiError) as ctx:
            self.split(merged, self.mk("1 kL"), "1 kL")
        self.assertEqual(ctx.exception.code, "BATCH_CLOSED")
        # Openings and remainders are history: merge does not rewrite them.
        self.assertEqual(closed["opening_litres"], "4000")
        self.assertTrue(self.store.verify_chain())

    def test_merge_guards(self):
        a, b, c = self.mk("5 kL"), self.mk("5 kL"), self.mk("5 kL")
        with self.assertRaises(ApiError) as ctx:
            cases.merge_batches(self.store, self.preparer,
                                surviving_batch_id=a["id"], merged_batch_id=b["id"],
                                reason="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            cases.merge_batches(self.store, self.preparer,
                                surviving_batch_id=a["id"], merged_batch_id=a["id"],
                                reason="self merge (fictional)")
        self.assertEqual(ctx.exception.code, "MERGE_SELF")
        cases.merge_batches(self.store, self.preparer,
                            surviving_batch_id=a["id"], merged_batch_id=b["id"],
                            reason="consolidation (fictional)")
        with self.assertRaises(ApiError) as ctx:
            cases.merge_batches(self.store, self.preparer,
                                surviving_batch_id=c["id"], merged_batch_id=b["id"],
                                reason="second adoption (fictional)")
        self.assertEqual(ctx.exception.code, "BATCH_ALREADY_MERGED")
        with self.assertRaises(ApiError) as ctx:
            cases.merge_batches(self.store, self.preparer,
                                surviving_batch_id=b["id"], merged_batch_id=c["id"],
                                reason="into merged-away batch (fictional)")
        self.assertEqual(ctx.exception.code, "SURVIVOR_MERGED_AWAY")

    def test_merge_cycle_refused_but_upward_consolidation_allowed(self):
        parent, child = self.mk("10 kL"), self.mk("4 kL")
        self.split(parent, child, "4 kL")
        with self.assertRaises(ApiError) as ctx:
            cases.merge_batches(self.store, self.preparer,
                                surviving_batch_id=child["id"],
                                merged_batch_id=parent["id"],
                                reason="fold parent into its child (fictional)")
        self.assertEqual(ctx.exception.code, "MERGE_CYCLE")
        out = cases.merge_batches(
            self.store, self.preparer, surviving_batch_id=parent["id"],
            merged_batch_id=child["id"],
            reason="recombine split child (fictional)")
        self.assertTrue(out["merge_id"])

    def test_merge_cross_project_refused(self):
        other_project = projects.create_project(
            self.store, self.preparer, name="Second site (fictional)",
            programme="SECOND-DEMO")
        foreign = cases.create_batch(self.store, self.preparer,
                                     project_id=other_project["id"],
                                     opening_litres_raw="1 kL",
                                     opening_state="measured")
        local = self.mk("5 kL")
        with self.assertRaises(ApiError) as ctx:
            cases.merge_batches(self.store, self.preparer,
                                surviving_batch_id=local["id"],
                                merged_batch_id=foreign["id"],
                                reason="cross project (fictional)")
        self.assertEqual(ctx.exception.code, "MERGE_CROSS_PROJECT")


class TestAdministrativeTracking(LineageFixture):
    def test_compare_flags_physical_change_under_administrative_kind(self):
        batch = self.mk("12 kL")
        rev1 = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=rev1,
                           raw="12 kL", state="measured")
        rev2 = cases.add_revision(self.store, self.preparer, batch_id=batch["id"],
                                  kind="administrative",
                                  change_reason="typo fix (fictional)")
        cases.set_quantity(self.store, self.preparer, revision_id=rev2["id"],
                           raw="11 kL", state="measured")
        diff = submissions.compare_revisions(self.store, self.preparer,
                                             rev1, rev2["id"])
        self.assertTrue(diff["administrative_with_physical_change"])
        self.assertIn("quantity", diff["physical_areas_changed"])
        # The same edit honestly labelled material does not trip the flag.
        rev3 = cases.add_revision(self.store, self.preparer, batch_id=batch["id"],
                                  kind="material",
                                  change_reason="quantity correction (fictional)")
        cases.set_quantity(self.store, self.preparer, revision_id=rev3["id"],
                           raw="10 kL", state="measured")
        diff = submissions.compare_revisions(self.store, self.preparer,
                                             rev2["id"], rev3["id"])
        self.assertFalse(diff["administrative_with_physical_change"])
        self.assertIn("quantity", diff["physical_areas_changed"])


if __name__ == "__main__":
    unittest.main()
