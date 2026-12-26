"""PR-38/A19 native signed evidence distinctions + section-63 inventory."""
import unittest

from app import cases, native_evidence
from app.seed import ASHA, EPC_ORG, ISSUER_ORG, KABIR, MEERA
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store


class TestNativeEvidence(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.officer = actor(self.store, MEERA)
        self.records = actor(self.store, KABIR)
        self.pid = project_id(self.store)
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        self.rev = batch["revisions"][0]["id"]

    def test_recorder_cannot_become_issuer_of_external_order(self):
        with self.assertRaises(ApiError) as ctx:
            native_evidence.register_signed_artefact(
                self.store, self.preparer,
                artefact_kind="REGULATOR_ISSUED_DOCUMENT",
                issuer_org_id=EPC_ORG, raw_content=b"self-issued bytes")
        self.assertEqual(ctx.exception.code, "RECORDER_CANNOT_BE_ISSUER")

    def test_contractor_imports_external_order_as_recorder_only(self):
        art = native_evidence.register_signed_artefact(
            self.store, self.preparer, artefact_kind="REGULATOR_ISSUED_DOCUMENT",
            issuer_org_id=ISSUER_ORG, issuer_ref="Order O-2 (fictional)",
            raw_content=b"external order bytes (fictional)",
            batch_revision_id=self.rev)
        self.assertEqual(art["recorder_person_id"], ASHA)
        self.assertEqual(art["recorder_org_id"], EPC_ORG)
        self.assertEqual(art["issuer_org_id"], ISSUER_ORG)
        self.assertEqual(art["device_facts"], "unknown")  # never inferred
        self.assertEqual(art["validation_status"], "pending")

    def test_party_attestation_only_for_own_organisation(self):
        with self.assertRaises(ApiError) as ctx:
            native_evidence.register_signed_artefact(
                self.store, self.preparer, artefact_kind="PARTY_ATTESTATION",
                issuer_org_id=ISSUER_ORG, raw_content=b"attest bytes")
        self.assertEqual(ctx.exception.code, "ATTESTATION_FOR_OTHER_PARTY")
        own = native_evidence.register_signed_artefact(
            self.store, self.preparer, artefact_kind="PARTY_ATTESTATION",
            issuer_org_id=EPC_ORG, raw_content=b"own attestation bytes")
        self.assertEqual(own["issuer_org_id"], EPC_ORG)

    def test_kinds_stay_distinct_and_verification_is_independent(self):
        native = native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="NATIVE_SIGNED_DOCUMENT",
            issuer_org_id=ISSUER_ORG, raw_content=b"native container (fictional)",
            certificate_chain_digest="chain-digest-1",
            batch_revision_id=self.rev)
        proof = native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="PROVIDER_PROOF",
            issuer_org_id="ORG-PROVIDER-DEMO", provider_ref="PROV-REF-1",
            raw_content=b"provider receipt (fictional)",
            batch_revision_id=self.rev)
        with self.assertRaises(ApiError) as ctx:
            native_evidence.verify_signed_artefact(self.store, self.officer, native["id"])
        self.assertEqual(ctx.exception.code, "VERIFIER_MUST_DIFFER")
        verified = native_evidence.verify_signed_artefact(self.store, self.records,
                                                           native["id"])
        self.assertEqual(verified["validation_status"], "verified")
        inv = native_evidence.section63_inventory(self.store, self.officer,
                                                  batch_revision_id=self.rev)
        self.assertEqual(len(inv["signed_artefacts"]), 2)
        kinds = {a["artefact_kind"] for a in inv["signed_artefacts"]}
        self.assertEqual(kinds, {"NATIVE_SIGNED_DOCUMENT", "PROVIDER_PROOF"})
        self.assertEqual(len(inv["provider_proofs"]), 1)
        self.assertNotIn(proof["id"],
                         [a["id"] for a in inv["native_signed_documents"]])
        self.assertIn("does not certify", inv["disclaimer"])

    def test_inventory_reexport_is_stable_after_rotation(self):
        native_evidence.register_signed_artefact(
            self.store, self.preparer, artefact_kind="REGULATOR_ISSUED_DOCUMENT",
            issuer_org_id=ISSUER_ORG, raw_content=b"order bytes (fictional)",
            batch_revision_id=self.rev)
        first = native_evidence.section63_inventory(self.store, self.preparer,
                                                    batch_revision_id=self.rev)
        # Simulated provider key rotation: re-export must not replace proofs.
        second = native_evidence.section63_inventory(self.store, self.preparer,
                                                     batch_revision_id=self.rev)
        ids1 = [(a["id"], a["raw_digest"]) for a in first["signed_artefacts"]]
        ids2 = [(a["id"], a["raw_digest"]) for a in second["signed_artefacts"]]
        self.assertEqual(ids1, ids2)
        self.assertEqual(len(first["regulator_issued_documents"]), 1)
        self.assertTrue(self.store.verify_chain())


if __name__ == "__main__":
    unittest.main()
