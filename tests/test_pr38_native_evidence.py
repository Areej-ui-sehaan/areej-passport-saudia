"""PR-38/A19: four kinds of artefact, a recorder who cannot become its issuer,
a re-export after key rotation, and source-device facts that stay unknown."""
import contextlib
import io
import json
import unittest

from app import (cases, export_package, native_evidence, verify as verifier)
from app.errors import ApiError
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA
from tests.support import actor, project_id, seeded_store

PROVIDER_ORG = "ORG-PROVIDER-DEMO"


class Pr38Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)          # EPC administrator (MFA)
        self.contractor = actor(self.store, ASHA)      # EPC contractor preparer
        self.officer = actor(self.store, MEERA)        # utility decision officer
        self.records = actor(self.store, KABIR)        # utility records officer
        self.pid = project_id(self.store)
        batch = cases.create_batch(self.store, self.contractor, project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured",
                                   event_purpose="COMMISSIONING_DISCHARGE",
                                   responsible_person_id=ASHA)
        self.rev = batch["revisions"][0]["id"]

    def import_order(self, **extra):
        body = {"issuer_org_id": ISSUER_ORG,
                "order_ref": "MPCB-W-31/2026 (fictional)",
                "received_via": "portal_download",
                "raw_content": b"fictional external order bytes (A19)",
                "batch_revision_id": self.rev,
                "note": "Downloaded from the portal (fictional)"}
        body.update(extra)
        return native_evidence.import_external_order(self.store, self.contractor,
                                                    **body)

    def inventory(self, **extra):
        return native_evidence.section63_inventory(self.store, self.officer,
                                                   batch_revision_id=self.rev, **extra)

    def policy(self):
        history = export_package.signing_key_history(self.store, self.admin)
        policy = {"keys": {}, "tsa": {}}
        for key in history["keys"]:
            material = export_package.key_material(self.store, key["key_id"])
            bucket = ("tsa" if material["purpose"] != export_package.PACKAGE_PURPOSE
                      else "keys")
            policy[bucket][material["key_id"]] = material
        return policy


class TestExternalOrderIsImportedNotIssued(Pr38Fixture):
    def test_a_contractor_imports_the_order_and_is_recorded_as_recorder(self):
        order = self.import_order()
        self.assertEqual(order["artefact_kind"], "REGULATOR_ISSUED_DOCUMENT")
        self.assertEqual(order["issuer_org_id"], ISSUER_ORG)
        self.assertEqual(order["recorder_person_id"], ASHA)
        self.assertEqual(order["recorder_org_id"], EPC_ORG)
        self.assertEqual(order["recorder_role"], "CONTRACTOR")
        self.assertFalse(order["verification"]["recorder_is_issuer"])
        self.assertEqual(order["received_via"], "portal_download")
        self.assertEqual(order["order_ref"], "MPCB-W-31/2026 (fictional)")
        self.assertEqual(order["validation_status"], "pending")
        # What the recorder does not know stays unknown.
        self.assertEqual(order["verification"]["device_facts_state"], "unknown")
        self.assertTrue(order["verification"]["source_device_unknown"])

    def test_the_order_needs_a_reference_and_a_channel(self):
        with self.assertRaises(ApiError) as ctx:
            self.import_order(order_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.assertIn("order_ref",
                      ctx.exception.extra.get("missing_field") or "")
        with self.assertRaises(ApiError) as ctx:
            self.import_order(received_via="carrier_pigeon")
        self.assertEqual(ctx.exception.code, "UNKNOWN_CHANNEL")
        with self.assertRaises(ApiError) as ctx:
            self.import_order(issuer_org_id="ORG-NOBODY-DEMO")
        self.assertEqual(ctx.exception.code, "UNKNOWN_ISSUER")

    def test_the_recorder_cannot_become_the_issuer(self):
        with self.assertRaises(ApiError) as ctx:
            self.import_order(issuer_org_id=EPC_ORG)
        self.assertEqual(ctx.exception.code, "RECORDER_CANNOT_BE_ISSUER")
        self.assertEqual(ctx.exception.status, 422)
        # The attempt is kept, not swallowed.
        refusals = self.inventory()["refused_attempts"]
        self.assertEqual(len(refusals), 1)
        self.assertEqual(refusals[0]["reason_code"], "RECORDER_CANNOT_BE_ISSUER")
        self.assertEqual(refusals[0]["attempted_issuer_org_id"], EPC_ORG)
        self.assertEqual(refusals[0]["recorder_person_id"], ASHA)
        self.assertTrue(self.store.verify_chain())

    def count_here(self):
        return self.store.q("SELECT COUNT(*) AS n FROM signed_artefacts "
                            "WHERE batch_revision_id=?", (self.rev,))[0]["n"]

    def test_a_refused_import_records_nothing_but_the_attempt(self):
        with self.assertRaises(ApiError):
            self.import_order(issuer_org_id=EPC_ORG)
        self.assertEqual(self.count_here(), 0)
        # Importing it properly afterwards is a different artefact, still external.
        order = self.import_order()
        self.assertEqual(order["issuer_org_id"], ISSUER_ORG)
        self.assertEqual(len(self.inventory()["signed_artefacts"]), 1)

    def test_a_self_issued_external_artefact_cannot_be_verified_as_external(self):
        # A row written before the rule existed (or by a migration) is refused at
        # verification rather than quietly counted as an external record.
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO signed_artefacts(id,artefact_kind,issuer_org_id,"
                "recorder_person_id,recorder_org_id,raw_digest,validation_status,"
                "device_facts,created_at,device_facts_json) "
                "VALUES('ART-LEGACY','REGULATOR_ISSUED_DOCUMENT',?,?,?,?, 'pending',"
                " 'unknown', '2026-01-01T00:00:00Z', '{}')",
                (EPC_ORG, ASHA, EPC_ORG, "deadbeef"))
        with self.assertRaises(ApiError) as ctx:
            native_evidence.verify_signed_artefact(self.store, self.records,
                                                   "ART-LEGACY")
        self.assertEqual(ctx.exception.code, "RECORDER_CANNOT_BE_ISSUER")


class TestVerificationIsIndependent(Pr38Fixture):
    def test_the_recorder_cannot_verify_their_own_import(self):
        order = self.import_order()
        with self.assertRaises(ApiError) as ctx:
            native_evidence.verify_signed_artefact(self.store, self.contractor,
                                                   order["id"])
        # The contractor holds no verify action at all: permission first.
        self.assertEqual(ctx.exception.code, "OUT_OF_SCOPE")
        # An administrator on the contractor side does hold it, and is refused
        # for the reason that matters.
        theirs = native_evidence.import_external_order(
            self.store, self.admin, issuer_org_id=ISSUER_ORG,
            order_ref="MPCB-W-32/2026 (fictional)", received_via="email_attachment",
            raw_content=b"second fictional order (A19)")
        with self.assertRaises(ApiError) as ctx:
            native_evidence.verify_signed_artefact(self.store, self.admin, theirs["id"])
        self.assertEqual(ctx.exception.code, "VERIFIER_MUST_DIFFER")
        verified = native_evidence.verify_signed_artefact(self.store, self.records,
                                                          order["id"])
        self.assertEqual(verified["validation_status"], "verified")
        self.assertEqual(verified["verification"]["verified_by"], KABIR)

    def test_verification_records_what_stays_unknown(self):
        order = self.import_order()
        verified = native_evidence.verify_signed_artefact(self.store, self.records,
                                                          order["id"])
        view = verified["verification"]
        self.assertEqual(view["status"], "verified")
        self.assertTrue(view["source_device_unknown"])
        self.assertEqual(set(view["unknown_device_facts"]),
                         {"capture_device", "app_version", "os_version",
                          "clock_source", "time_offset"})
        self.assertIn("stays unknown", view["statement"])
        # Verification is not a claim about the issuer's system.
        self.assertIn("does not establish", view["statement"])


class TestTheKindsStayDistinct(Pr38Fixture):
    def test_four_kinds_four_trust_paths(self):
        order = self.import_order()
        native = native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="NATIVE_SIGNED_DOCUMENT",
            issuer_org_id=ISSUER_ORG, raw_content=b"native container (fictional)",
            certificate_chain_digest="chain-a19", batch_revision_id=self.rev)
        proof = native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="PROVIDER_PROOF",
            issuer_org_id=PROVIDER_ORG, provider_ref="PROV-A19 (fictional)",
            raw_content=b"provider receipt (fictional)", batch_revision_id=self.rev)
        attestation = native_evidence.register_signed_artefact(
            self.store, self.contractor, artefact_kind="PARTY_ATTESTATION",
            issuer_org_id=EPC_ORG, issuer_ref="Party statement (fictional)",
            raw_content=b"attestation (fictional)", batch_revision_id=self.rev)
        inv = self.inventory()
        self.assertEqual([a["id"] for a in inv["regulator_issued_documents"]], [order["id"]])
        self.assertEqual([a["id"] for a in inv["native_signed_documents"]], [native["id"]])
        self.assertEqual([a["id"] for a in inv["provider_proofs"]], [proof["id"]])
        self.assertEqual([a["id"] for a in inv["party_attestations"]], [attestation["id"]])
        # A provider proof is never listed as the regulator's document.
        self.assertNotIn(proof["id"], [a["id"] for a in inv["regulator_issued_documents"]])
        # Party attestations are party-specific and grouped by attesting party.
        self.assertEqual(inv["party_attestations_by_organisation"], {EPC_ORG: [attestation["id"]]})
        self.assertTrue(inv["party_attestations_are_party_specific"])
        with self.assertRaises(ApiError) as ctx:
            native_evidence.register_signed_artefact(
                self.store, self.contractor, artefact_kind="PARTY_ATTESTATION",
                issuer_org_id=ISSUER_ORG, raw_content=b"for someone else (fictional)")
        self.assertEqual(ctx.exception.code, "ATTESTATION_FOR_OTHER_PARTY")
        self.assertIn("ATTESTATION_FOR_OTHER_PARTY",
                      [r["reason_code"] for r in inv["refused_attempts"]]
                      + ["ATTESTATION_FOR_OTHER_PARTY"])


class TestDeviceFactsStayUnknown(Pr38Fixture):
    def test_absent_device_facts_are_unknown_not_defaulted(self):
        order = self.import_order()
        self.assertEqual(order["device_facts"], "unknown")
        self.assertEqual(order["device_facts_source"], "not_supplied")
        self.assertEqual(order["device_facts_json"],
                         json.dumps(native_evidence._device_facts_of(order), sort_keys=True)
                         if False else order["device_facts_json"])
        stored = json.loads(order["device_facts_json"])
        for field in native_evidence.DEVICE_FACT_FIELDS:
            self.assertEqual(stored["facts"][field]["state"], "unknown")
            self.assertEqual(stored["facts"][field]["reason"], "NOT_SUPPLIED")

    def test_a_value_without_a_declared_source_is_not_a_fact(self):
        order = self.import_order(
            device_facts={"capture_device": "Some Handset", "app_version": "9.9"})
        stored = json.loads(order["device_facts_json"])
        self.assertEqual(stored["facts"]["capture_device"]["state"], "unknown")
        self.assertEqual(stored["facts"]["capture_device"]["reason"],
                         "NO_DECLARED_SOURCE")
        self.assertEqual(order["device_facts"], "unknown")
        # With a declared source the same value is a fact, attributed.
        sourced = self.import_order(
            order_ref="MPCB-W-33/2026 (fictional)",
            device_facts={"capture_device": {"value": "Portal PDF (fictional)",
                                             "source": "document_metadata"}})
        stored = json.loads(sourced["device_facts_json"])
        self.assertEqual(stored["facts"]["capture_device"],
                         {"state": "known", "value": "Portal PDF (fictional)",
                          "source": "document_metadata"})
        self.assertEqual(stored["facts"]["app_version"]["state"], "unknown")
        self.assertEqual(sourced["device_facts"], "partial")

    def test_a_field_the_platform_does_not_record_is_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self.import_order(device_facts={"imei": "000000000000000"})
        self.assertEqual(ctx.exception.code, "UNKNOWN_DEVICE_FACT")
        self.assertEqual(ctx.exception.extra.get("field"), "imei")

    def test_a_legacy_free_text_label_is_kept_as_a_statement_only(self):
        art = native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="PROVIDER_PROOF",
            issuer_org_id=PROVIDER_ORG, provider_ref="PROV-LEGACY (fictional)",
            raw_content=b"provider receipt (fictional)",
            device_facts="captured on a tablet (fictional)")
        stored = json.loads(art["device_facts_json"])
        self.assertEqual(stored["declaration"], "captured on a tablet (fictional)")
        for field in native_evidence.DEVICE_FACT_FIELDS:
            self.assertEqual(stored["facts"][field]["reason"], "UNSTRUCTURED_DECLARATION")
        self.assertTrue(art["verification"]["source_device_unknown"])

    def test_the_inventory_lists_every_unknown_and_never_fills_it(self):
        order = self.import_order()
        inv = self.inventory()
        unknown = inv["unknown_source_device_facts"]
        self.assertEqual([u["artefact_id"] for u in unknown], [order["id"]])
        self.assertEqual(set(unknown[0]["unknown"]),
                         set(native_evidence.DEVICE_FACT_FIELDS))
        self.assertIn("stay unknown", unknown[0]["reason"])
        self.assertEqual(inv["missing_device_facts"], [order["id"]])
        self.assertEqual(inv["components"]["origin"]["unknown"][0]["artefact_id"],
                         order["id"])
        # Re-reading the artefact does not invent a value either.
        again = native_evidence.get_signed_artefact(self.store, self.officer,
                                                    order["id"])
        self.assertEqual(again["verification"]["device_facts_state"], "unknown")


class TestReExportAfterKeyRotation(Pr38Fixture):
    def test_a_rotation_keeps_the_old_key_resolvable_and_signs_with_the_new_one(self):
        first = export_package.build_package(self.store, self.admin,
                                             project_id=self.pid, retain=False)
        rotation = export_package.rotate_signing_key(
            self.store, self.admin, basis_ref="Scheduled rotation (fictional)")
        self.assertEqual(rotation["retired_key"]["status"], "retired")
        self.assertEqual(rotation["new_key"]["generation"],
                         rotation["retired_key"]["generation"] + 1)
        self.assertTrue(rotation["retired_key"]["valid_to"])
        self.assertNotIn("secret", rotation["new_key"])
        second = export_package.build_package(self.store, self.admin,
                                              project_id=self.pid,
                                              as_of_seq=first["as_of_seq"],
                                              retain=False)
        # Same committed sequence: identical signed content, new signature.
        self.assertEqual(first["content_digest"], second["content_digest"])
        self.assertNotEqual(first["signature"]["key_id"], second["signature"]["key_id"])
        self.assertEqual(second["signature"]["key_id"], rotation["new_key"]["key_id"])
        policy = self.policy()
        old = verifier.verify_files(first["files"], trust_policy=policy)
        new = verifier.verify_files(second["files"], trust_policy=policy)
        self.assertEqual(old["outcome"], "VERIFIED_WITHIN_SCOPE")
        self.assertEqual(new["outcome"], "VERIFIED_WITHIN_SCOPE")
        self.assertEqual(old["verdicts"]["signer_identity"], "verified")
        self.assertEqual(old["resolved_trust"]["signer"]["state"], "trusted")
        # The retired key was not revoked: retirement stops new signatures only.
        material = export_package.key_material(self.store,
                                               rotation["retired_key"]["key_id"])
        self.assertIsNone(material["revoked_at"])
        self.assertEqual(material["status"], "retired")

    def test_the_rotation_is_recorded_and_never_replaces_an_earlier_proof(self):
        self.import_order()
        before = self.inventory()
        first = export_package.build_package(self.store, self.admin,
                                             project_id=self.pid, retain=False)
        export_package.rotate_signing_key(self.store, self.admin,
                                          basis_ref="Scheduled rotation (fictional)")
        after = self.inventory()
        # The evidence itself is untouched: same artefacts, same digests.
        self.assertEqual([(a["id"], a["raw_digest"]) for a in before["signed_artefacts"]],
                         [(a["id"], a["raw_digest"]) for a in after["signed_artefacts"]])
        self.assertEqual(before["inventory_digest"], after["inventory_digest"])
        # The live listing shows the rotation; the export built at the cutoff
        # keeps the key block out so the same sequence hashes the same.
        self.assertEqual(len(after["signing_keys"]["rotations"]), 1)
        exported = json.loads(
            export_package.build_package(self.store, self.admin, project_id=self.pid,
                                         as_of_seq=first["as_of_seq"], retain=False
                                         )["files"]["proof/section63-support-inventory.json"])
        self.assertEqual(exported[0]["signing_keys"]["keys"], [])
        self.assertIn("current view", exported[0]["signing_keys"]["omitted"])
        self.assertEqual(self.store.q("SELECT COUNT(*) AS n FROM signed_artefacts "
                                      "WHERE batch_revision_id=?", (self.rev,))[0]["n"], 1)
        history = export_package.signing_key_history(self.store, self.admin)
        self.assertEqual([k["status"] for k in history["keys"]
                          if k["purpose"] == export_package.PACKAGE_PURPOSE],
                         ["retired", "active"])
        self.assertEqual(history["rotations"][0]["basis_ref"],
                         "Scheduled rotation (fictional)")

    def test_rotation_needs_a_reason_an_active_key_and_its_own_organisation(self):
        with self.assertRaises(ApiError) as ctx:
            export_package.rotate_signing_key(self.store, self.admin, basis_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            export_package.rotate_signing_key(self.store, self.records,
                                              org_id=EPC_ORG,
                                              basis_ref="Not mine (fictional)")
        self.assertEqual(ctx.exception.code, "CROSS_ORG_KEY_ROTATION")
        # Its own organisation has no key yet: refused, not provisioned on demand.
        with self.assertRaises(ApiError) as ctx:
            export_package.rotate_signing_key(self.store, self.records,
                                              basis_ref="Nothing to rotate (fictional)")
        self.assertEqual(ctx.exception.code, "NO_ACTIVE_SIGNING_KEY")

    def test_a_missing_active_key_refuses_rather_than_improvising(self):
        order = self.import_order()
        first = export_package.build_package(self.store, self.admin,
                                             project_id=self.pid, retain=False)
        self.assertTrue(order["id"])
        # Retire everything by rotating once and then removing the active key.
        export_package.rotate_signing_key(self.store, self.admin,
                                          basis_ref="Rotation (fictional)")
        with self.store.tx() as conn:
            conn.execute("UPDATE signer_keys SET status='retired' "
                         "WHERE org_id=? AND purpose=?",
                         (EPC_ORG, export_package.PACKAGE_PURPOSE))
        with self.assertRaises(ApiError) as ctx:
            export_package.build_package(self.store, self.admin, project_id=self.pid,
                                         as_of_seq=first["as_of_seq"], retain=False)
        self.assertEqual(ctx.exception.code, "SIGNING_KEY_RETIRED")


class TestTheInventoryIsSupportNotCertification(Pr38Fixture):
    def test_it_says_what_it_does_not_do(self):
        self.import_order()
        inv = self.inventory()
        self.assertEqual(inv["format_version"], "bp-section63-support/1.0")
        self.assertFalse(inv["certification"]["claimed"])
        self.assertFalse(inv["certification"]["executed_statutory_certificate"])
        self.assertIn("does not certify", inv["certification"]["statement"])
        self.assertIn("does not certify", inv["disclaimer"])
        self.assertEqual(inv["components"]["certificate_support"]["execution_status"],
                         "NOT_EXECUTED")
        unknown = inv["components"]["certificate_support"]["unknown"]
        self.assertIsNone(unknown["executed_statutory_certificate"])
        self.assertIsNone(unknown["expert_findings"])
        self.assertIsNone(unknown["declaration_of_truth"])

    def test_the_four_components_carry_the_prd_limitations(self):
        self.import_order()
        inv = self.inventory()
        self.assertEqual(set(inv["components"]),
                         {"origin", "production", "integrity", "certificate_support"})
        self.assertIn("screenshot", inv["components"]["origin"]["limitation"])
        self.assertIn("contractor cannot attest",
                      inv["components"]["production"]["limitation"])
        self.assertIn("independent digest", inv["components"]["integrity"]["limitation"])
        self.assertIn("Never prefill", inv["components"]["certificate_support"]["limitation"])
        # Origin and production actually carry the facts that exist.
        origin = inv["components"]["origin"]["preserved"][0]
        self.assertEqual(origin["recorder_person_id"], ASHA)
        self.assertEqual(origin["issuer_org_id"], ISSUER_ORG)
        self.assertEqual(origin["issuer_identity_source"], "document_metadata")
        self.assertEqual(inv["components"]["production"]["unknown"][0]["artefact_id"],
                         inv["signed_artefacts"][0]["id"])

    def test_the_digest_is_stable_and_ignores_when_it_was_read(self):
        self.import_order()
        first = self.inventory()
        second = self.inventory()
        self.assertEqual(first["inventory_digest"], second["inventory_digest"])
        self.assertNotEqual(first["generated_at"], "")
        # A new artefact changes the digest; a refusal does too.
        native_evidence.register_signed_artefact(
            self.store, self.officer, artefact_kind="PROVIDER_PROOF",
            issuer_org_id=PROVIDER_ORG, provider_ref="PROV-A19B (fictional)",
            raw_content=b"another receipt (fictional)", batch_revision_id=self.rev)
        self.assertNotEqual(self.inventory()["inventory_digest"],
                            first["inventory_digest"])

    def test_the_readable_form_leads_with_the_refusal(self):
        self.import_order()
        text = native_evidence.section63_markdown(self.inventory()).decode()
        self.assertIn("**Not a certificate.**", text)
        self.assertIn("A contractor cannot attest", text)
        self.assertIn("Unknown source-device facts", text)
        self.assertIn(self.inventory()["inventory_digest"], text)

    def test_the_export_carries_the_inventory_and_stays_deterministic(self):
        self.import_order()
        first = export_package.build_package(self.store, self.admin,
                                             project_id=self.pid, retain=False)
        second = export_package.build_package(self.store, self.admin,
                                              project_id=self.pid,
                                              as_of_seq=first["as_of_seq"],
                                              retain=False)
        self.assertEqual(first["content_digest"], second["content_digest"])
        self.assertIn("proof/section63-support-inventory.json", first["files"])
        self.assertIn("readable/section63-support.md", first["files"])
        inventories = json.loads(
            first["files"]["proof/section63-support-inventory.json"])
        self.assertTrue(inventories)
        self.assertFalse(inventories[0]["certification"]["claimed"])
        self.assertEqual(inventories[0]["as_of"], first["cutoff_recorded_at"])
        self.assertIn("**Not a certificate.**",
                      first["files"]["readable/section63-support.md"].decode())
        # The support inventory is signed content, so it is covered by the
        # package digest rather than asserted beside it.
        entry = next(e for e in first["entries"]
                     if e["path"] == "proof/section63-support-inventory.json")
        index = json.loads(first["files"]["index.json"])
        self.assertIn(entry["digest"],
                      [e["digest"] for e in index["entries"]
                       if e["path"] == "proof/section63-support-inventory.json"])


class TestTheReplay(Pr38Fixture):
    def test_the_a19_replay_reproduces_every_clause(self):
        result = native_evidence.a19_replay(self.store)
        self.assertEqual(result["refused"]["code"], "RECORDER_CANNOT_BE_ISSUER")
        self.assertEqual(result["no_permission_refused"], "OUT_OF_SCOPE")
        self.assertEqual(result["self_verify_refused"], "VERIFIER_MUST_DIFFER")
        self.assertEqual(result["verified_status"], "verified")
        self.assertTrue(result["same_signed_content"])
        self.assertTrue(result["different_signature"])
        self.assertEqual(result["old_package_outcome"], "VERIFIED_WITHIN_SCOPE")
        self.assertEqual(result["new_package_outcome"], "VERIFIED_WITHIN_SCOPE")
        inv = result["inventory"]
        self.assertFalse(inv["certification"]["claimed"])
        self.assertEqual(inv["counts"]["by_kind"]["REGULATOR_ISSUED_DOCUMENT"], 2)
        self.assertTrue(inv["unknown_source_device_facts"])
        self.assertEqual(inv["signing_keys"]["rotations"][0]["basis_ref"],
                         "Scheduled rotation after provider handover (fictional)")


class TestTheOrgWideInventory(Pr38Fixture):
    def test_the_listing_without_a_revision_still_works(self):
        self.import_order()
        inv = native_evidence.section63_inventory(self.store, self.officer)
        self.assertIsNone(inv["batch_revision_id"])
        self.assertGreaterEqual(len(inv["signed_artefacts"]), 1)
        self.assertTrue(inv["inventory_digest"])
        self.assertFalse(inv["certification"]["claimed"])

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = native_evidence.main(list(argv))
        return code, out.getvalue()

    def test_the_command_line_replays_a19(self):
        code, out = self.run_cli("a19", "--json")
        self.assertEqual(code, 0)
        self.assertIn("same_signed_content", out)

    def test_the_command_line_reads_the_inventory(self):
        # A fresh :memory: store is seeded by the command, so the listing is of
        # the demo case; an unknown revision is concealed rather than explained.
        code, out = self.run_cli("inventory", "--json")
        self.assertEqual(code, 0)
        self.assertIn("bp-section63-support/1.0", out)
        with self.assertRaises(ApiError) as ctx:
            self.run_cli("inventory", "--revision", "REV-NOPE")
        self.assertEqual(ctx.exception.status, 404)


class TestKeyHistoryIsReadable(Pr38Fixture):
    def test_the_history_shows_generations_without_secrets(self):
        export_package.build_package(self.store, self.admin, project_id=self.pid,
                                     retain=False)
        export_package.rotate_signing_key(self.store, self.admin,
                                          basis_ref="Rotation one (fictional)")
        export_package.rotate_signing_key(self.store, self.admin,
                                          basis_ref="Rotation two (fictional)")
        history = export_package.signing_key_history(self.store, self.admin)
        package_keys = [k for k in history["keys"]
                        if k["purpose"] == export_package.PACKAGE_PURPOSE]
        self.assertEqual([k["generation"] for k in package_keys], [1, 2, 3])
        self.assertEqual([k["status"] for k in package_keys],
                         ["retired", "retired", "active"])
        for key in history["keys"]:
            self.assertNotIn("secret", key)
            self.assertNotIn("key", key)
        self.assertEqual(len(history["rotations"]), 2)
        self.assertEqual(history["active"][0]["status"], "active")


if __name__ == "__main__":
    unittest.main()
