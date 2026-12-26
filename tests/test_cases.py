"""PR-05..08 service tests: identity, assets, quantity, declaration, lineage."""
import unittest

from app import auth, cases
from app.seed import ASHA
from app.util import new_id, now_iso
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store


class CaseFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.pid = project_id(self.store)

    def make_batch(self, opening="12 kL", **kw):
        return cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                  opening_litres_raw=opening,
                                  opening_state="measured", **kw)

    def first_revision(self, batch):
        return batch["revisions"][0]["id"]


class TestCaseIdentity(CaseFixture):
    def test_server_ids_and_opening_normalised(self):
        batch = self.make_batch("1,20,000 L")
        self.assertTrue(batch["id"].startswith("BAT-"))
        self.assertEqual(batch["opening_litres"], "120000")
        self.assertEqual(batch["current_revision_no"], 1)
        self.assertTrue(batch["revisions"][0]["id"].startswith("REV-"))

    def test_rate_opening_rejected(self):
        with self.assertRaises(ApiError):
            self.make_batch("120 KLD")

    def test_tank_name_reuse_on_another_facility_resolves_in_verified_context(self):
        # PR-05 audit (docs/pr-5.md): asset identity is facility-scoped, so
        # the same tank label at another site binds when that site is the
        # pinned verified context; ambiguity only blocks resolution when no
        # facility is pinned (see tests/test_pr05_case_identity.py).
        b1, b2 = self.make_batch(), self.make_batch()
        cases.set_assets(self.store, self.preparer,
                         revision_id=self.first_revision(b1), facility_id="FAC-A",
                         assets=[{"asset_type": "TANK", "external_id": "T-77"}])
        out = cases.set_assets(self.store, self.preparer,
                               revision_id=self.first_revision(b2), facility_id="FAC-B",
                               assets=[{"asset_type": "TANK", "external_id": "T-77"}])
        self.assertEqual(out["assets"][0]["facility_id"], "FAC-B")
        with self.assertRaises(ApiError) as ctx:
            cases.resolve_asset(self.store, self.preparer, project_id=self.pid,
                                asset_type="TANK", external_id="T-77")
        self.assertEqual(ctx.exception.code, "AMBIGUOUS_ASSET_BINDING")

    def test_revisions_are_append_only_and_numbered(self):
        batch = self.make_batch()
        rev2 = cases.add_revision(self.store, self.preparer, batch_id=batch["id"],
                                  kind="administrative", change_reason="typo fix")
        self.assertEqual(rev2["revision_no"], 2)
        self.assertEqual(rev2["parent_revision_id"], self.first_revision(batch))
        self.assertEqual(rev2["kind"], "administrative")

    def test_batch_invisible_to_outsider_and_concealed(self):
        batch = self.make_batch()
        org = auth.create_organisation(self.store, legal_name="OutsiderCo",
                                       display_name="Outsider", org_type="other")
        person_id = new_id("PER")
        with self.store.tx() as conn:
            conn.execute("INSERT INTO persons(id,email,display_name,mfa_enrolled,created_at)"
                         " VALUES(?,?,?,1,?)",
                         (person_id, "outsider@example.com", "Outsider", now_iso()))
            conn.execute("INSERT INTO memberships(id,person_id,organisation_id,role,created_at)"
                         " VALUES(?,?,?,?,?)",
                         (new_id("MEM"), person_id, org["id"], "auditor", now_iso()))
        outsider = actor(self.store, person_id)
        with self.assertRaises(ApiError) as foreign:
            cases.get_batch(self.store, outsider, batch["id"])
        with self.assertRaises(ApiError) as missing:
            cases.get_batch(self.store, outsider, "BAT-DOESNOTEXIST")
        self.assertEqual((foreign.exception.status, foreign.exception.code),
                         (404, "NOT_FOUND"))
        self.assertEqual((foreign.exception.status, foreign.exception.code),
                         (missing.exception.status, missing.exception.code))


class TestQuantityCapture(CaseFixture):
    def test_states_preserved_distinctly(self):
        batch = self.make_batch()
        rev = self.first_revision(batch)
        for state, raw in (("missing", None), ("zero", "0 L"),
                           ("estimated", "11 kL"), ("measured", "12 kL")):
            out = cases.set_quantity(self.store, self.preparer, revision_id=rev,
                                     raw=raw, state=state)
            self.assertEqual(out["quantity"]["state"], state)
        out = cases.set_quantity(self.store, self.preparer, revision_id=rev,
                                 raw="12,000 L", state="measured",
                                 basis_of_estimate="tank gauge", precision="100 L")
        self.assertEqual(out["quantity"]["requested_litres"], "12000")

    def test_rate_rejected_without_interval_derived_with_one(self):
        rev = self.first_revision(self.make_batch())
        with self.assertRaises(ApiError):
            cases.set_quantity(self.store, self.preparer, revision_id=rev,
                               raw="120 KLD")
        out = cases.set_quantity(
            self.store, self.preparer, revision_id=rev, raw="120 KLD",
            # PR-06 audit (ADR 11): deriving from a rate also requires the
            # recorded instrument rate basis, retained on the row.
            rate_basis="daily meter basis (fictional)",
            interval_start="2026-10-07T00:00:00+05:30",
            interval_end="2026-10-08T00:00:00+05:30")
        self.assertEqual(out["quantity"]["requested_litres"], "120000")
        self.assertEqual(out["quantity"]["rate_unit"], "KLD")
        self.assertEqual(out["quantity"]["rate_value"], "120")
        self.assertEqual(out["quantity"]["unit"], "KLD")


class TestDeclarations(CaseFixture):
    def test_unknown_component_visible_and_blocks(self):
        rev = self.first_revision(self.make_batch())
        cases.add_declaration(self.store, self.preparer, revision_id=rev,
                              additive_name="Mystery additive", status="unknown")
        result = cases.declaration_completeness(self.store, rev)
        self.assertFalse(result["complete"])
        self.assertEqual(result["blockers"][0]["code"], "UNKNOWN_COMPONENT")

    def test_restricted_disclosure_requires_reviewer_access(self):
        rev = self.first_revision(self.make_batch())
        cases.add_declaration(
            self.store, self.preparer, revision_id=rev,
            additive_name="Proprietary inhibitor", supplier="ChemCo (fictional)",
            sds_version="SDS-7", reported_amount="5", unit="L",
            restricted_ref="RESTRICTED-DISCLOSURE-1")
        denied = cases.declaration_completeness(self.store, rev)
        self.assertFalse(denied["complete"])
        self.assertEqual(denied["blockers"][0]["code"],
                         "RESTRICTED_DISCLOSURE_INACCESSIBLE")
        allowed = cases.declaration_completeness(
            self.store, rev, reviewer_can_access_restricted=True)
        self.assertTrue(allowed["complete"])


class TestLineageSplits(CaseFixture):
    def test_split_reserves_once_and_remainder_enforced(self):
        parent = self.make_batch("12 kL")
        child_a = self.make_batch("7 kL")
        child_b = self.make_batch("6 kL")
        out = cases.split_batch(self.store, self.preparer,
                                parent_batch_id=parent["id"],
                                child_batch_id=child_a["id"],
                                allocated_litres_raw="7 kL")
        self.assertEqual(out["remaining_parent_litres"], "5000")
        # The same child cannot be reserved twice.
        with self.assertRaises(ApiError) as dup:
            cases.split_batch(self.store, self.preparer,
                              parent_batch_id=parent["id"],
                              child_batch_id=child_a["id"],
                              allocated_litres_raw="1 kL")
        self.assertEqual(dup.exception.code, "CHILD_ALREADY_RESERVED")
        # A second child exceeding the 5 kL remainder is rejected.
        with self.assertRaises(ApiError) as over:
            cases.split_batch(self.store, self.preparer,
                              parent_batch_id=parent["id"],
                              child_batch_id=child_b["id"],
                              allocated_litres_raw="6 kL")
        self.assertEqual(over.exception.code, "REMAINDER_EXCEEDED")
        self.assertTrue(self.store.verify_chain())

    def test_concurrent_splits_cannot_both_reserve_remainder(self):
        # PRD 18 failure injection: two racing 7 kL child reservations against
        # a 12 kL parent must serialise so exactly one wins.
        import threading

        parent = self.make_batch("12 kL")
        child_a = self.make_batch("7 kL")
        child_b = self.make_batch("7 kL")
        barrier = threading.Barrier(2)
        outcomes = []

        def reserve(child_id):
            barrier.wait(timeout=10)
            try:
                cases.split_batch(self.store, self.preparer,
                                  parent_batch_id=parent["id"],
                                  child_batch_id=child_id,
                                  allocated_litres_raw="7 kL")
                outcomes.append("ok")
            except ApiError as exc:
                outcomes.append(exc.code)

        threads = [threading.Thread(target=reserve, args=(c["id"],))
                   for c in (child_a, child_b)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(sorted(outcomes), ["REMAINDER_EXCEEDED", "ok"])
        self.assertEqual(
            cases.remaining_parent_volume(self.store, parent["id"]), "5000")
        self.assertTrue(self.store.verify_chain())


if __name__ == "__main__":
    unittest.main()
