"""PR-05 / Case audit tests (PRD 04, PR-05 row + field-level contract).

Acceptance under test:
* server-generated batch/revision IDs (covered in test_cases);
* project, system/tank/valve/point IDs, source, physical boundary, event
  purpose, responsible person and prior lineage are stored and readable;
* a tank name may be reused on another site - a scan or typed ID resolves
  only inside the verified (facility) context;
* ambiguity blocks binding/resolution;
* physical change -> a new related batch linked to its predecessor, a
  transcription fix -> a new revision carrying a reason, and the signed
  predecessor is retained either way;
* possible duplicates are warned about with a side-by-side view, are never
  merged automatically, and the basis for keeping similar cases distinct is
  logged against a person.
"""
import unittest

from app import auth, cases
from app.errors import ApiError
from app.seed import ASHA
from app.util import new_id, now_iso
from tests.support import actor, project_id, seeded_store


class Pr05Fixture(unittest.TestCase):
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

    def bind_tank(self, batch, facility_id, external_id="T-77"):
        return cases.set_assets(
            self.store, self.preparer, revision_id=self.first_revision(batch),
            facility_id=facility_id,
            assets=[{"asset_type": "TANK", "external_id": external_id}])


class TestStoredCaseFields(Pr05Fixture):
    def test_every_pr05_field_is_stored_and_read_back(self):
        batch = self.make_batch(
            event_purpose="Commissioning water disposition (fictional)",
            responsible_person_id=ASHA,
            source="Tank T-9 gauge (fictional)",
            physical_boundary="TTC-DC1 commissioning loop (fictional)")
        rev = cases.set_assets(
            self.store, self.preparer, revision_id=self.first_revision(batch),
            facility_id="TTC-DC1",
            assets=[
                {"asset_type": "SYSTEM", "external_id": "SYS-1", "alias": "Loop SYS-1"},
                {"asset_type": "TANK", "external_id": "T-9", "alias": "Tank T-9"},
                {"asset_type": "VALVE", "external_id": "V-9", "alias": "Valve V-9"},
                {"asset_type": "POINT", "external_id": "P-2", "alias": "Point P-2"},
                {"asset_type": "SOURCE", "external_id": "SRC-1", "alias": "Source SRC-1"},
            ])
        self.assertEqual(batch["project_id"], self.pid)
        self.assertEqual(batch["event_purpose"],
                         "Commissioning water disposition (fictional)")
        self.assertEqual(batch["responsible_person_id"], ASHA)
        self.assertEqual(rev["source"], "Tank T-9 gauge (fictional)")
        self.assertEqual(rev["physical_boundary"],
                         "TTC-DC1 commissioning loop (fictional)")
        by_type = {a["asset_type"]: a for a in rev["assets"]}
        self.assertEqual(set(by_type), {"SYSTEM", "TANK", "VALVE", "POINT", "SOURCE"})
        self.assertEqual(by_type["VALVE"]["alias"], "Valve V-9")
        self.assertTrue(all(a["facility_id"] == "TTC-DC1" for a in rev["assets"]))

    def test_responsible_person_must_resolve_to_verified_membership(self):
        with self.assertRaises(ApiError) as ctx:
            self.make_batch(responsible_person_id="PER-NOBODY-404")
        self.assertEqual(ctx.exception.code, "RESPONSIBLE_PERSON_UNRESOLVED")
        # A real person row with no active membership is equally unresolved:
        # client-supplied ownership is insufficient (draft.case_id contract).
        person_id = new_id("PER")
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO persons(id,email,display_name,mfa_enrolled,created_at)"
                " VALUES(?,?,?,1,?)",
                (person_id, "unattached@example.com", "Unattached", now_iso()))
        with self.assertRaises(ApiError) as ctx:
            self.make_batch(responsible_person_id=person_id)
        self.assertEqual(ctx.exception.code, "RESPONSIBLE_PERSON_UNRESOLVED")
        # A seeded member resolves.
        ok = self.make_batch(responsible_person_id=ASHA)
        self.assertEqual(ok["responsible_person_id"], ASHA)


class TestVerifiedContextResolution(Pr05Fixture):
    def test_tank_name_reused_on_another_site_inside_verified_context(self):
        b1, b2 = self.make_batch(), self.make_batch()
        self.bind_tank(b1, "FAC-A")
        # The same label at another site is a different facility-scoped
        # asset; with the facility pinned (verified context) it binds.
        out = self.bind_tank(b2, "FAC-B")
        self.assertEqual(out["assets"][0]["facility_id"], "FAC-B")
        self.assertEqual(out["assets"][0]["external_id"], "T-77")

    def test_scan_without_verified_context_is_ambiguous_and_blocks(self):
        self.bind_tank(self.make_batch(), "FAC-A")
        self.bind_tank(self.make_batch(), "FAC-B")
        with self.assertRaises(ApiError) as ctx:
            cases.resolve_asset(self.store, self.preparer, project_id=self.pid,
                                asset_type="TANK", external_id="T-77")
        self.assertEqual(ctx.exception.code, "AMBIGUOUS_ASSET_BINDING")
        self.assertEqual(sorted(ctx.exception.extra["candidate_facilities"]),
                         ["FAC-A", "FAC-B"])

    def test_typed_id_resolves_only_inside_the_verified_context(self):
        self.bind_tank(self.make_batch(), "FAC-A")
        self.bind_tank(self.make_batch(), "FAC-B")
        inside = cases.resolve_asset(self.store, self.preparer, project_id=self.pid,
                                     facility_id="FAC-B", asset_type="TANK",
                                     external_id="T-77")
        self.assertTrue(inside["resolved"])
        self.assertEqual(inside["facility_id"], "FAC-B")
        self.assertEqual({c["facility_id"] for c in inside["candidates"]}, {"FAC-B"})
        # Pinned to a third site, the label does not resolve there even
        # though it exists elsewhere in the project.
        outside = cases.resolve_asset(self.store, self.preparer, project_id=self.pid,
                                      facility_id="FAC-C", asset_type="TANK",
                                      external_id="T-77")
        self.assertFalse(outside["resolved"])
        self.assertEqual(outside["candidates"], [])

    def test_binding_requires_a_verified_facility_context(self):
        batch = self.make_batch()
        for facility_id in (None, "", "   "):
            with self.assertRaises(ApiError) as ctx:
                cases.set_assets(self.store, self.preparer,
                                 revision_id=self.first_revision(batch),
                                 facility_id=facility_id,
                                 assets=[{"asset_type": "TANK", "external_id": "T-1"}])
            self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        # Nothing was silently dropped or stored under a blank facility.
        rev = cases.get_revision(self.store, self.preparer, self.first_revision(batch))
        self.assertEqual(rev["assets"], [])

    def test_whitespace_and_case_variants_are_the_same_asset(self):
        b1 = self.make_batch()
        out = cases.set_assets(self.store, self.preparer,
                               revision_id=self.first_revision(b1),
                               facility_id="FAC-A",
                               assets=[{"asset_type": " tank ",
                                        "external_id": "  T-77  "}])
        self.assertEqual(out["assets"][0]["asset_type"], "TANK")
        self.assertEqual(out["assets"][0]["external_id"], "T-77")
        found = cases.resolve_asset(self.store, self.preparer, project_id=self.pid,
                                    facility_id="FAC-A", asset_type="Tank",
                                    external_id="t-77")
        self.assertTrue(found["resolved"])
        # The same asset twice in one binding (variant spellings) is refused
        # rather than silently de-duplicated (possibly conflicting aliases).
        b2 = self.make_batch()
        with self.assertRaises(ApiError) as ctx:
            cases.set_assets(self.store, self.preparer,
                             revision_id=self.first_revision(b2),
                             facility_id="FAC-A",
                             assets=[{"asset_type": "TANK", "external_id": "T-9"},
                                     {"asset_type": "TANK", "external_id": " t-9 "}])
        self.assertEqual(ctx.exception.code, "DUPLICATE_ASSET_BINDING")

    def test_resolution_is_concealed_outside_the_project(self):
        org = auth.create_organisation(self.store, legal_name="OutsiderCo",
                                       display_name="Outsider", org_type="other")
        person_id = new_id("PER")
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO persons(id,email,display_name,mfa_enrolled,created_at)"
                " VALUES(?,?,?,1,?)",
                (person_id, "outsider2@example.com", "Outsider", now_iso()))
            conn.execute(
                "INSERT INTO memberships(id,person_id,organisation_id,role,created_at)"
                " VALUES(?,?,?,?,?)",
                (new_id("MEM"), person_id, org["id"], "auditor", now_iso()))
        outsider = actor(self.store, person_id)
        with self.assertRaises(ApiError) as foreign:
            cases.resolve_asset(self.store, outsider, project_id=self.pid,
                                asset_type="TANK", external_id="T-77")
        with self.assertRaises(ApiError) as missing:
            cases.resolve_asset(self.store, outsider, project_id="PRJ-DOESNOTEXIST",
                                asset_type="TANK", external_id="T-77")
        self.assertEqual((foreign.exception.status, foreign.exception.code),
                         (404, "NOT_FOUND"))
        self.assertEqual((foreign.exception.status, foreign.exception.code),
                         (missing.exception.status, missing.exception.code))


class TestRevisionAndRelatedBatchLineage(Pr05Fixture):
    def test_new_revision_inherits_source_and_boundary(self):
        batch = self.make_batch(source="Gauge G-1 (fictional)",
                                physical_boundary="Loop L-1 (fictional)")
        rev2 = cases.add_revision(self.store, self.preparer, batch_id=batch["id"],
                                  kind="administrative",
                                  change_reason="typo fix (fictional)")
        self.assertEqual(rev2["source"], "Gauge G-1 (fictional)")
        self.assertEqual(rev2["physical_boundary"], "Loop L-1 (fictional)")
        # An explicit correction replaces the inherited value on the new
        # revision only; the predecessor keeps its own.
        rev3 = cases.add_revision(self.store, self.preparer, batch_id=batch["id"],
                                  kind="material",
                                  change_reason="new gauge (fictional)",
                                  source="Gauge G-2 (fictional)")
        self.assertEqual(rev3["source"], "Gauge G-2 (fictional)")
        self.assertEqual(rev3["physical_boundary"], "Loop L-1 (fictional)")

    def test_new_revision_requires_a_change_reason(self):
        batch = self.make_batch()
        with self.assertRaises(ApiError) as ctx:
            cases.add_revision(self.store, self.preparer, batch_id=batch["id"],
                               kind="administrative")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_material_change_creates_related_batch_and_retains_prior(self):
        prior = self.make_batch(source="Gauge G-1 (fictional)",
                                physical_boundary="Loop L-1 (fictional)")
        before = cases.list_revisions(self.store, self.preparer, prior["id"])
        related = cases.create_related_batch(
            self.store, self.preparer, prior_batch_id=prior["id"],
            opening_litres_raw="11 kL", opening_state="measured",
            source="Gauge G-1 (fictional), tank changed (fictional)",
            reason="different tank after maintenance (fictional)")
        self.assertNotEqual(related["id"], prior["id"])
        self.assertEqual(len(related["revisions"]), 1)
        # The predecessor batch and its revision chain are untouched.
        after = cases.list_revisions(self.store, self.preparer, prior["id"])
        self.assertEqual([r["id"] for r in after], [r["id"] for r in before])
        # Prior lineage is observable from both sides.
        fwd = cases.batch_lineage(self.store, self.preparer, related["id"])
        self.assertEqual(len(fwd["prior_batches"]), 1)
        self.assertEqual(fwd["prior_batches"][0]["prior_batch_id"], prior["id"])
        self.assertEqual(fwd["prior_batches"][0]["relation"], "material_change")
        back = cases.batch_lineage(self.store, self.preparer, prior["id"])
        self.assertEqual(back["child_batches"][0]["child_batch_id"], related["id"])
        self.assertIn("lineage", cases.get_batch(self.store, self.preparer,
                                                 related["id"]))

    def test_related_batch_requires_reason_and_resolvable_person(self):
        prior = self.make_batch()
        with self.assertRaises(ApiError) as ctx:
            cases.create_related_batch(self.store, self.preparer,
                                       prior_batch_id=prior["id"],
                                       opening_litres_raw="11 kL")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            cases.create_related_batch(
                self.store, self.preparer, prior_batch_id=prior["id"],
                opening_litres_raw="11 kL", responsible_person_id="PER-NOBODY-404",
                reason="physical change (fictional)")
        self.assertEqual(ctx.exception.code, "RESPONSIBLE_PERSON_UNRESOLVED")

    def test_lineage_surfaces_split_parents_and_children(self):
        parent = self.make_batch("12 kL")
        child = self.make_batch("5 kL")
        cases.split_batch(self.store, self.preparer,
                          parent_batch_id=parent["id"], child_batch_id=child["id"],
                          allocated_litres_raw="5 kL")
        child_lineage = cases.batch_lineage(self.store, self.preparer, child["id"])
        self.assertEqual(child_lineage["prior_batches"][0]["prior_batch_id"],
                         parent["id"])
        self.assertEqual(child_lineage["prior_batches"][0]["relation"], "split")
        parent_lineage = cases.batch_lineage(self.store, self.preparer, parent["id"])
        self.assertEqual(parent_lineage["child_batches"][0]["child_batch_id"],
                         child["id"])


class TestDuplicateDetection(Pr05Fixture):
    def _overlapping_pair(self):
        b1, b2 = self.make_batch(), self.make_batch()
        for b in (b1, b2):
            self.bind_tank(b, "FAC-A", external_id="T-5")
            cases.set_quantity(
                self.store, self.preparer, revision_id=self.first_revision(b),
                raw="12 kL", state="measured",
                interval_start="2026-10-07T00:00:00+05:30",
                interval_end="2026-10-08T00:00:00+05:30")
        return b1, b2

    def test_overlap_warns_with_side_by_side_view(self):
        b1, b2 = self._overlapping_pair()
        found = cases.duplicate_candidates(self.store, self.preparer,
                                           batch_id=b1["id"])
        self.assertFalse(found["auto_merge"])
        match = [w for w in found["warnings"] if w["other_batch_id"] == b2["id"]]
        self.assertEqual(len(match), 1)
        self.assertTrue(match[0]["overlapping_window"])
        self.assertEqual(match[0]["shared_assets"][0]["external_id"], "T-5")
        side = match[0]["side_by_side"]
        self.assertEqual(side["batch"]["id"], b1["id"])
        self.assertEqual(side["other"]["id"], b2["id"])
        self.assertEqual(side["other"]["assets"][0]["external_id"], "T-5")

    def test_reused_external_reference_on_another_site_warns(self):
        b1, b2 = self.make_batch(), self.make_batch()
        self.bind_tank(b1, "FAC-A", external_id="T-5")
        self.bind_tank(b2, "FAC-B", external_id="T-5")
        found = cases.duplicate_candidates(self.store, self.preparer,
                                           batch_id=b1["id"])
        match = [w for w in found["warnings"] if w["other_batch_id"] == b2["id"]]
        self.assertEqual(len(match), 1)
        self.assertEqual(match[0]["code"], "POSSIBLE_DUPLICATE_REUSED_REFERENCE")
        self.assertEqual(match[0]["reused_references"][0]["facility_id"], "FAC-B")
        self.assertFalse(match[0]["overlapping_window"])

    def test_distinctness_basis_is_logged_and_nothing_is_merged(self):
        b1, b2 = self._overlapping_pair()
        with self.assertRaises(ApiError) as ctx:
            cases.record_distinctness(self.store, self.preparer, batch_id=b1["id"],
                                      other_batch_id=b2["id"], basis="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        row = cases.record_distinctness(
            self.store, self.preparer, batch_id=b1["id"], other_batch_id=b2["id"],
            basis="two separate draws from tank T-5 on gauge sheets GS-1/GS-2"
                  " (fictional)")
        self.assertEqual(row["reviewed_by_person"], ASHA)
        listed = cases.list_distinctness_reviews(self.store, self.preparer,
                                                 batch_id=b1["id"])
        self.assertEqual(len(listed), 1)
        self.assertIn("GS-1/GS-2", listed[0]["basis"])
        # Both physical records survive independently - never auto-merged.
        self.assertEqual(cases.get_batch(self.store, self.preparer, b1["id"])["id"],
                         b1["id"])
        self.assertEqual(cases.get_batch(self.store, self.preparer, b2["id"])["id"],
                         b2["id"])
        self.assertTrue(self.store.verify_chain())


if __name__ == "__main__":
    unittest.main()
