"""PR-03 Project parties, PR-04 Site profile, PR-33/34 scope - A14/A15."""
import unittest

from app import authority, projects
from app.errors import ApiError
from app.seed import EPC_ORG
from tests.support import (ASHA, FARAH, MEERA, ROHAN, actor, current_version_id,
                           profile_id, project_id, seeded_store)

STREAM = "INDUSTRIAL_COMMISSIONING"


def make_satisfied(store, officer, version_id, point="P-2"):
    """Record site+network instruments with scoped satisfied findings and a
    verified standing destination basis (the positive A15 counterpart)."""
    out = {}
    for inst_type, obligation, ref in [
        ("CTO", "site", "O-2 fictional consent"),
        ("NETWORK_AGREEMENT", "network", "N-7 fictional network agreement"),
    ]:
        inst = authority.record_instrument(
            store, officer, profile_version_id=version_id,
            issuer_ref="Issuer (fictional)", instrument_type=inst_type, source_ref=ref,
            phase="PHASE-1", point_ref=point, stream_category=STREAM,
            validity_mode="fixed", printed_valid_from="2026-01-01",
            printed_valid_to="2027-12-31",
            holder_org_id=EPC_ORG, jurisdiction="IN-MH (fictional)",
            parcel_ref="PLOT-DEMO-9 (fictional, Rabale)")
        authority.record_finding(
            store, officer, profile_version_id=version_id, decision="satisfied",
            instrument_id=inst["id"], phase="PHASE-1", point_ref=point,
            stream_category=STREAM, basis_ref=ref, obligation=obligation)
        out[inst_type] = inst
    authority.record_evidence_doc(
        store, officer, profile_version_id=version_id, kind="standing_basis",
        issuer_ref="CETP operator (fictional)", source_ref="Standing acceptance (fictional)",
        phase="PHASE-1", point_ref=point, stream_category=STREAM, verified=True)
    return out


class TestProjectParties(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()

    def test_readiness_surfaces_missing_delegation_and_unresolved_role(self):
        ready = projects.readiness(self.store, project_id(self.store))
        codes = {(b["code"], b["party_role"]) for b in ready["blockers"]}
        self.assertFalse(ready["ready"])
        self.assertIn(("UNRESOLVED_ROLE", "ehs_lead"), codes)
        self.assertIn(("MISSING_REQUIRED_DELEGATION", "consent_holder"), codes)

    def test_three_distinct_legal_entities_and_billing_not_consent_holder(self):
        preparer = actor(self.store, ASHA)
        proj = projects.create_project(
            self.store, preparer, name="Three-entity fictional project", parties={
                "owner": {"organisation_id": "ORG-DEV-DEMO",
                          "legal_name_snapshot": "Developer LLP (fictional)",
                          "delegation_ref": "Roster (fictional)"},
                "account_holder": {"organisation_id": "ORG-UTIL-DEMO",
                                   "legal_name_snapshot": "Utility billing account (fictional)"},
                "consent_holder": {"organisation_id": "ORG-EPC-DEMO",
                                   "legal_name_snapshot": "EPC Pvt Ltd (fictional)",
                                   "delegation_ref": "Roster (fictional)"},
            })
        parties = {p["party_role"]: p for p in proj["parties"]}
        self.assertEqual(len({parties[r]["organisation_id"]
                              for r in ("owner", "account_holder", "consent_holder")}), 3)
        # The billing account holder does not satisfy the consent-holder role:
        # clearing consent_holder must reappear as a blocker.
        projects.set_party(self.store, actor(self.store, FARAH), proj["id"],
                           "consent_holder", {"organisation_id": None})
        codes = {(b["code"], b["party_role"]) for b in
                 projects.readiness(self.store, proj["id"])["blockers"]}
        self.assertIn(("UNRESOLVED_ROLE", "consent_holder"), codes)
        self.assertNotIn(("UNRESOLVED_ROLE", "account_holder"), codes)

    def test_project_invisible_to_outsider_without_grant(self):
        # An actor in the statutory-issuer organisation holds no grant on the
        # EPC-created project, so the project is concealed as not-found.
        # (HTTP-level concealment equality is covered in test_http_api.)
        from app.auth import Actor
        outsider = Actor(person_id="PER-GHOST", display_name="Ghost",
                         email="g@example.invalid", acting_org_id="ORG-ISSUER-DEMO",
                         roles={"auditor"}, mfa_verified=True, session_id="test")
        with self.assertRaises(ApiError) as ctx:
            projects.get_project(self.store, outsider, project_id(self.store))
        self.assertEqual(ctx.exception.status, 404)


class TestScopeEvaluation(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.version_id = current_version_id(self.store)

    def test_a15_domestic_docs_only_stays_review_required(self):
        result = authority.evaluate(self.store, self.reviewer,
                                    profile_version_id=self.version_id,
                                    stream_category=STREAM)
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        codes = {r["code"] for r in result["reasons"]}
        self.assertIn("MEMBERSHIP_NOT_STREAM_ACCEPTANCE", codes)
        self.assertIn("CONNECTION_WITHOUT_STREAM_SCOPE", codes)
        self.assertIn("DOMESTIC_DOCUMENT_NOT_INDUSTRIAL_SCOPE", codes)
        self.assertEqual(result["dimensions"]["destination"]["outcome"], "UNKNOWN")
        self.assertIn("not a discharge permission", result["meaning"])

    def test_a15_verified_prohibition_held_and_reasons_preserved(self):
        authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision="prohibited", phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM, basis_ref="Verified prohibition (fictional)",
            obligation="network")
        result = authority.evaluate(self.store, self.reviewer,
                                    profile_version_id=self.version_id,
                                    stream_category=STREAM)
        self.assertEqual(result["status"], "HELD")
        self.assertEqual(result["dimensions"]["network"]["outcome"], "PROHIBITED")
        codes = {r["code"] for r in result["reasons"]}
        # Positive/insufficient evidence reasons are preserved, not erased.
        self.assertIn("MEMBERSHIP_NOT_STREAM_ACCEPTANCE", codes)
        self.assertIn("VERIFIED_PROHIBITION", codes)

    def test_prohibition_outranks_otherwise_complete_basis(self):
        make_satisfied(self.store, self.officer, self.version_id)
        authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision="prohibited", phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM, basis_ref="Emergency prohibition (fictional)",
            obligation="destination")
        result = authority.evaluate(self.store, self.reviewer,
                                    profile_version_id=self.version_id,
                                    stream_category=STREAM)
        self.assertEqual(result["status"], "HELD")

    def test_complete_scoped_basis_records_requirements(self):
        make_satisfied(self.store, self.officer, self.version_id)
        result = authority.evaluate(self.store, self.reviewer,
                                    profile_version_id=self.version_id,
                                    stream_category=STREAM)
        self.assertEqual(result["status"], "REQUIREMENTS_RECORDED")
        self.assertEqual(result["dimensions"]["site"]["mode"], "RECORDED_BASIS")
        self.assertEqual(result["dimensions"]["destination"]["mode"], "STANDING_BASIS")
        self.assertEqual(authority.eligibility_for(self.store, self.version_id),
                         "recorded_on_evidence")

    def test_point_mismatch_never_satisfies(self):
        inst = authority.record_instrument(
            self.store, self.officer, profile_version_id=self.version_id,
            issuer_ref="Issuer (fictional)", instrument_type="CTO",
            source_ref="O-2 for next building (fictional)", phase="PHASE-1",
            point_ref="P-3", stream_category=STREAM, validity_mode="fixed",
            printed_valid_from="2026-01-01", printed_valid_to="2027-12-31",
                jurisdiction="IN-MH (fictional)", parcel_ref="PLOT-DEMO-9 (fictional, Rabale)")
        authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision="satisfied", instrument_id=inst["id"], phase="PHASE-1",
            point_ref="P-3", stream_category=STREAM, basis_ref="Wrong building",
            obligation="site")
        result = authority.evaluate(self.store, self.reviewer,
                                    profile_version_id=self.version_id,
                                    stream_category=STREAM)
        self.assertEqual(result["dimensions"]["site"]["outcome"], "UNKNOWN")
        self.assertIn("POINT_MISMATCH",
                      {r["code"] for r in result["reasons"]})


class TestInstrumentValidityA14(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.version_id = current_version_id(self.store)

    def _site_instrument(self, **kw):
        return authority.record_instrument(
            self.store, self.officer, profile_version_id=self.version_id,
            issuer_ref="Issuer (fictional)", instrument_type="CTO",
            source_ref=kw.pop("source_ref", "Fictional order"), phase="PHASE-1",
            point_ref="P-2", stream_category=STREAM,
            holder_org_id=EPC_ORG, jurisdiction="IN-MH (fictional)",
            parcel_ref="PLOT-DEMO-9 (fictional, Rabale)", **kw)

    def test_blank_expiry_never_passes(self):
        inst = self._site_instrument(validity_mode="fixed",
                                     printed_valid_from="2026-01-01",
                                     printed_valid_to=None)
        authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision="satisfied", instrument_id=inst["id"], phase="PHASE-1",
            point_ref="P-2", stream_category=STREAM, basis_ref="Order text",
            obligation="site")
        result = authority.evaluate(self.store, self.reviewer,
                                    profile_version_id=self.version_id,
                                    stream_category=STREAM)
        self.assertEqual(result["dimensions"]["site"]["outcome"], "UNKNOWN")
        self.assertIn("BLANK_EXPIRY_NEVER_PASSES", {r["code"] for r in result["reasons"]})

    def test_expired_order_needs_documented_determination_not_generic_rule(self):
        inst = self._site_instrument(validity_mode="fixed",
                                     printed_valid_from="2019-01-01",
                                     printed_valid_to="2020-12-31")
        authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision="satisfied", instrument_id=inst["id"], phase="PHASE-1",
            point_ref="P-2", stream_category=STREAM, basis_ref="Old order text",
            obligation="site")
        # Generic continuing-validity rule document alone (already seeded/docs)
        # must not cure the expired printed date.
        result = authority.evaluate(self.store, self.reviewer,
                                    profile_version_id=self.version_id,
                                    stream_category=STREAM)
        self.assertIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED",
                      {r["code"] for r in result["reasons"]})
        self.assertIn("GENERIC_RULE_NOT_A_SCOPE_DETERMINATION",
                      {r["code"] for r in result["reasons"]})
        # A documented determination by the authorised reviewer cures it.
        authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision="satisfied", instrument_id=inst["id"], phase="PHASE-1",
            point_ref="P-2", stream_category=STREAM,
            basis_ref="Determination DET-1: continuing validity confirmed for PHASE-1 industrial stream (fictional)",
            basis_kind="documented_determination", obligation="site")
        result2 = authority.evaluate(self.store, self.reviewer,
                                     profile_version_id=self.version_id,
                                     stream_category=STREAM)
        self.assertEqual(result2["dimensions"]["site"]["outcome"], "SATISFIED")


class TestProfileVersions(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)

    def test_receiving_point_change_preserves_old_and_clears_eligibility(self):
        vid = current_version_id(self.store)
        make_satisfied(self.store, self.officer, vid)
        authority.evaluate(self.store, self.reviewer, profile_version_id=vid,
                           stream_category=STREAM)
        self.assertEqual(authority.eligibility_for(self.store, vid), "recorded_on_evidence")

        updated = authority.supersede_profile(
            self.store, self.admin, profile_id(self.store), receiving_point="P-3",
            change_reason="Receiving point moved (fictional test)")
        self.assertEqual(len(updated["versions"]), 2)
        old, new = updated["versions"]
        self.assertEqual(old["receiving_point"], "P-2")  # preserved verbatim
        self.assertEqual(old["eligibility"], "recorded_on_evidence")
        self.assertEqual(new["receiving_point"], "P-3")
        self.assertEqual(new["eligibility"], "pending_review")  # cleared
        # Sealed versions are immutable through the service surface: there is
        # no update function, and assessment history stays on the old version
        # (seeded baseline assessment + the one just run = 2).
        self.assertEqual(len(authority.list_assessments(self.store, self.admin, old["id"])), 2)
        self.assertEqual(authority.list_assessments(self.store, self.admin, new["id"]), [])

    def test_expired_profile_interval_blocks_current_reliance(self):
        vid = current_version_id(self.store)
        make_satisfied(self.store, self.officer, vid)
        updated = authority.supersede_profile(
            self.store, self.admin, profile_id(self.store),
            effective_from="2020-01-01T00:00:00+05:30",
            effective_to="2020-12-31T23:59:59+05:30",
            change_reason="Cross instrument expiry (fictional test)")
        new_version = updated["versions"][-1]["id"]
        result = authority.evaluate(self.store, self.reviewer,
                                    profile_version_id=new_version,
                                    stream_category=STREAM)
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertIn("PROFILE_INTERVAL_EXPIRED", {r["code"] for r in result["reasons"]})

    def test_supersede_requires_reason(self):
        with self.assertRaises(ApiError) as ctx:
            authority.supersede_profile(self.store, self.admin, profile_id(self.store),
                                        receiving_point="P-9", change_reason="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")


if __name__ == "__main__":
    unittest.main()
