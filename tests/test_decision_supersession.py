"""PRD §14: "a later decision references the previous one and carries its own
authority."

§01 makes a signed passport the versioned record of the authority's response.
Versioned implies a chain: an authority that authorises, then withdraws, then
re-authorises leaves three records with two explicit links, and only the latest
one carries the case. These tests pin the link itself — the previous decision
must exist, must be verified, must belong to the same batch, and may be
superseded once — and the effect: a superseded decision stops carrying, while
the chain remains in the record.
"""
import json
import unittest

from app import cases, projects, signing, status, submissions
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store

DEST = "Utility review desk (fictional)"


class SupersessionFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.records = actor(self.store, KABIR)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid,
                           "consent_holder", {
                               "organisation_id": "ORG-DEV-DEMO",
                               "legal_name_snapshot": "Konkan Data Estates LLP "
                                                      "(fictional)",
                               "delegation_ref": "Delegation roster "
                                                 "DEMO-ROSTER-1 (fictional)"})
        self.batch = cases.create_batch(self.store, self.preparer,
                                        project_id=self.pid,
                                        opening_litres_raw="12 kL",
                                        opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev,
                                        assertion="none")
        self.sub = submissions.seal_revision(self.store, self.preparer,
                                             revision_id=self.rev,
                                             destination=DEST)

    def decide(self, *, intent="EXTERNAL_AUTHORISATION", verify=True,
               supersedes=None, external_ref=None, issuer_org_id=ISSUER_ORG):
        # Each recording carries its own external reference: the same reference
        # is the lost-response retry of one recording (ADR 21), not a new act.
        self._refs = getattr(self, "_refs", 0) + 1
        decision = signing.record_decision(
            self.store, self.preparer, revision_id=self.rev, intent=intent,
            issuer_org_id=issuer_org_id,
            external_ref=external_ref or f"EXT-S{self._refs} (fictional)",
            supersedes_decision_id=supersedes)
        if verify:
            signing.verify_decision(self.store, self.records, decision["id"])
        return signing.get_decision(self.store, self.preparer, decision["id"])

    def status_of(self):
        return status.compute_status(self.store, self.preparer, self.batch["id"])

    def codes(self):
        return [reason["code"] for reason in self.status_of()["reasons"]]


class TestTheLink(SupersessionFixture):
    def test_a_decision_references_the_one_it_replaces(self):
        first = self.decide()
        second = self.decide(supersedes=first["id"])
        self.assertEqual(second["supersedes_decision_id"], first["id"])
        self.assertIsNone(first["supersedes_decision_id"])

    def test_a_first_decision_references_nothing(self):
        first = self.decide()
        self.assertIsNone(first["supersedes_decision_id"])

    def test_the_link_is_recorded_in_the_audit_history(self):
        first = self.decide()
        second = self.decide(supersedes=first["id"])
        rows = [dict(r) for r in self.store.q(
            "SELECT action, entity_id, payload_json FROM audit_events "
            "WHERE entity_type='decision' AND entity_id=? ORDER BY seq",
            (second["id"],))]
        recorded = [r for r in rows if r["action"] == "DECISION_RECORDED"]
        self.assertTrue(recorded)
        payload = json.loads(recorded[0]["payload_json"])
        self.assertEqual(payload["supersedes_decision_id"], first["id"])
        # The verification that follows does not rewrite the link.
        self.assertTrue(all(
            payload.get("supersedes_decision_id") == first["id"]
            for payload in (json.loads(r["payload_json"]) for r in recorded)))

    def test_an_unknown_previous_decision_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.decide(supersedes="DEC-NOT-A-DECISION")
        self.assertEqual(caught.exception.code, "SUPERSEDES_UNKNOWN")

    def test_only_a_verified_decision_can_be_superseded(self):
        first = self.decide(verify=False)
        with self.assertRaises(ApiError) as caught:
            self.decide(supersedes=first["id"])
        self.assertEqual(caught.exception.code, "SUPERSEDES_NOT_VERIFIED")

    def test_a_decision_may_only_supersede_one_on_the_same_batch(self):
        first = self.decide()
        other = cases.create_batch(self.store, self.preparer,
                                   project_id=self.pid,
                                   opening_litres_raw="4 kL",
                                   opening_state="estimated")
        other_rev = other["revisions"][0]["id"]
        with self.assertRaises(ApiError) as caught:
            signing.record_decision(
                self.store, self.preparer, revision_id=other_rev,
                intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
                external_ref="EXT-X1 (fictional)",
                supersedes_decision_id=first["id"])
        self.assertEqual(caught.exception.code, "SUPERSEDES_OTHER_BATCH")

    def test_a_decision_cannot_be_superseded_twice(self):
        first = self.decide()
        self.decide(supersedes=first["id"])
        with self.assertRaises(ApiError) as caught:
            self.decide(supersedes=first["id"], intent="RECEIPT")
        self.assertEqual(caught.exception.code, "ALREADY_SUPERSEDED")
        self.assertTrue(caught.exception.extra["successor_decision_id"]
                        .startswith("DEC-"))


class TestTheEffectOnStatus(SupersessionFixture):
    def test_the_superseded_authorisation_stops_carrying_the_case(self):
        first = self.decide()
        self.assertEqual(self.status_of()["decisions"]["applicable_authorisations"],
                         [first["id"]])
        refusal = self.decide(intent="REFUSAL", supersedes=first["id"],
                              external_ref="EXT-S3 (fictional)")
        outcome = self.status_of()
        self.assertNotIn(first["id"],
                         outcome["decisions"]["applicable_authorisations"])
        self.assertEqual(outcome["decisions"]["applicable_authorisations"], [])
        self.assertIn(refusal["id"], outcome["decisions"]["refusals_or_diversions"])

    def test_the_superseded_decision_and_its_successor_stay_readable(self):
        first = self.decide()
        second = self.decide(supersedes=first["id"])
        outcome = self.status_of()
        self.assertEqual(outcome["decisions"]["superseded"],
                         [{"decision_id": first["id"],
                           "superseded_by": second["id"]}])
        self.assertEqual(signing.get_decision(self.store, self.preparer,
                                              first["id"])["id"], first["id"])

    def test_a_superseded_refusal_no_longer_blocks_an_authorisation(self):
        refusal = self.decide(intent="REFUSAL",
                              external_ref="EXT-S4 (fictional)")
        self.assertIn("EXTERNAL_REFUSAL_OR_DIVERSION", self.codes())
        self.decide(supersedes=refusal["id"])
        self.assertNotIn("EXTERNAL_REFUSAL_OR_DIVERSION", self.codes())

    def test_a_successor_does_not_inherit_the_authority_it_replaces(self):
        first = self.decide()
        self.decide(intent="RECEIPT", supersedes=first["id"],
                    external_ref="EXT-S5 (fictional)")
        outcome = self.status_of()
        # A receipt is not an authorisation, and a superseded authorisation
        # carries nothing: the case is back to needing a basis.
        self.assertEqual(outcome["decisions"]["applicable_authorisations"], [])
        self.assertEqual(outcome["decisions"]["superseded"][0]["decision_id"],
                         first["id"])

    def test_a_newer_revision_may_supersede_the_previous_revisions_decision(self):
        first = self.decide()
        later = cases.add_revision(self.store, self.preparer,
                                   batch_id=self.batch["id"],
                                   change_reason="Quantity corrected after "
                                                 "re-measurement (fictional).")
        cases.set_quantity(self.store, self.preparer,
                           revision_id=later["id"], raw="12 kL",
                           state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=later["id"],
                                        assertion="none")
        submissions.seal_revision(self.store, self.preparer,
                                  revision_id=later["id"], destination=DEST)
        decision = signing.record_decision(
            self.store, self.preparer, revision_id=later["id"],
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-S6 (fictional)",
            supersedes_decision_id=first["id"])
        signing.verify_decision(self.store, self.records, decision["id"])
        outcome = status.compute_status(self.store, self.preparer,
                                        self.batch["id"])
        self.assertIn(decision["id"],
                      outcome["decisions"]["applicable_authorisations"])
        self.assertEqual(outcome["decisions"]["superseded"][0]["decision_id"],
                         first["id"])


if __name__ == "__main__":
    unittest.main()
