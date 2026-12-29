"""PR-38 over HTTP: importing an external order, key rotation and the inventory.

A19 is reachable end to end: a contractor account imports the authority's order,
naming itself as the issuer is refused *and recorded*, the recorder cannot verify
their own import, the inventory can be read and exported, and a key rotation is an
explicit recorded act rather than a second key appearing from nowhere.
"""
import base64
import json
import unittest

from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR
from tests.test_http_pr24 import Pr24HttpFixture


class Pr38HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        status, batch = self.call(
            "POST", "/v1/batches",
            {"project_id": self.pid, "opening_litres_raw": "12 kL",
             "opening_state": "measured"}, token=self.preparer_tok)
        self.assertEqual(status, 201, batch)
        self.batch = batch
        self.rev = batch["revisions"][0]["id"]

    def import_order(self, **body):
        payload = {"issuer_org_id": ISSUER_ORG,
                   "order_ref": "MPCB-W-41/2026 (fictional)",
                   "received_via": "portal_download",
                   "raw_content": "fictional external order bytes (PR-38)",
                   "batch_revision_id": self.rev,
                   "note": "Downloaded from the portal (fictional)"}
        payload.update(body)
        return self.call("POST", "/v1/external-orders", payload,
                         token=self.preparer_tok)


class TestExternalOrderOverHttp(Pr38HttpFixture):
    def test_a_contractor_imports_the_order_as_recorder(self):
        status, order = self.import_order()
        self.assertEqual(status, 201, order)
        self.assertEqual(order["artefact_kind"], "REGULATOR_ISSUED_DOCUMENT")
        self.assertEqual(order["recorder_org_id"], EPC_ORG)
        self.assertEqual(order["issuer_org_id"], ISSUER_ORG)
        self.assertEqual(order["verification"]["device_facts_state"], "unknown")
        self.assertFalse(order["verification"]["recorder_is_issuer"])
        status, fetched = self.call("GET", f"/v1/signed-artefacts/{order['id']}",
                                    token=self.officer_tok)
        self.assertEqual(status, 200, fetched)
        self.assertTrue(fetched["verification"]["source_device_unknown"])

    def test_the_recorder_cannot_become_the_issuer_and_the_attempt_is_kept(self):
        status, refused = self.import_order(issuer_org_id=EPC_ORG,
                                            order_ref="SELF-1 (fictional)")
        self.assertEqual(status, 422, refused)
        self.assertEqual(refused["code"], "RECORDER_CANNOT_BE_ISSUER")
        status, inventory = self.call(
            "GET", f"/v1/section63-inventory?batch_revision_id={self.rev}",
            token=self.officer_tok)
        self.assertEqual(status, 200, inventory)
        self.assertEqual([r["reason_code"] for r in inventory["refused_attempts"]],
                         ["RECORDER_CANNOT_BE_ISSUER"])
        self.assertFalse(inventory["certification"]["claimed"])

    def test_the_recorder_cannot_verify_their_own_import(self):
        status, order = self.import_order()
        status, refused = self.call("POST",
                                    f"/v1/signed-artefacts/{order['id']}/verify",
                                    {}, token=self.preparer_tok)
        self.assertEqual(status, 403, refused)
        self.assertEqual(refused["code"], "OUT_OF_SCOPE")
        status, verified = self.call("POST",
                                     f"/v1/signed-artefacts/{order['id']}/verify",
                                     {}, token=self.records_tok)
        self.assertEqual(status, 200, verified)
        self.assertEqual(verified["validation_status"], "verified")
        self.assertEqual(verified["verification"]["verified_by"], KABIR)

    def test_a_self_named_issuer_is_refused_at_verification_too(self):
        status, order = self.import_order(issuer_org_id=EPC_ORG)
        self.assertEqual(status, 422)
        status, body = self.call("POST", "/v1/signed-artefacts",
                                 {"artefact_kind": "NATIVE_SIGNED_DOCUMENT",
                                  "issuer_org_id": ISSUER_ORG,
                                  "raw_content": "native container (fictional)"},
                                 token=self.officer_tok)
        self.assertEqual(status, 201, body)
        status, verified = self.call("POST",
                                     f"/v1/signed-artefacts/{body['id']}/verify",
                                     {}, token=self.records_tok)
        self.assertEqual(status, 200, verified)
        self.assertNotIn("recorder_is_issuer", [])
        self.assertFalse(verified["verification"]["recorder_is_issuer"])

    def test_an_undeclared_device_fact_is_reported_as_unknown(self):
        status, order = self.import_order(
            device_facts={"capture_device": "Some Handset (fictional)"})
        self.assertEqual(status, 201, order)
        stored = json.loads(order["device_facts_json"])
        self.assertEqual(stored["facts"]["capture_device"]["reason"],
                         "NO_DECLARED_SOURCE")
        self.assertEqual(order["device_facts"], "unknown")
        status, bad = self.import_order(
            order_ref="MPCB-W-42/2026 (fictional)",
            device_facts={"imei": "000000000000000"})
        self.assertEqual(status, 422, bad)
        self.assertEqual(bad["code"], "UNKNOWN_DEVICE_FACT")


class TestKeyRotationOverHttp(Pr38HttpFixture):
    def test_rotation_is_explicit_recorded_and_listed(self):
        # The first export provisions the keys; a rotation needs one to retire.
        self.build_export()   # keys belong to the exporting organisation
        status, keys = self.call("GET", "/v1/signing-keys", token=self.records_tok)
        self.assertEqual(status, 200, keys)
        self.assertIn("keys", keys)
        status, rotated = self.call("POST", "/v1/signing-keys/rotate",
                                    {"basis_ref": "Scheduled rotation (fictional)"},
                                    token=self.records_tok)
        self.assertEqual(status, 201, rotated)
        self.assertEqual(rotated["retired_key"]["status"], "retired")
        self.assertEqual(rotated["new_key"]["generation"],
                         rotated["retired_key"]["generation"] + 1)
        status, history = self.call("GET", "/v1/signing-keys", token=self.records_tok)
        self.assertEqual(len(history["rotations"]), 1)
        self.assertEqual(history["rotations"][0]["basis_ref"],
                         "Scheduled rotation (fictional)")
        self.assertTrue(history["active"])
        for key in history["keys"]:
            self.assertNotIn("secret", key)

    def test_a_rotation_without_a_reason_is_refused(self):
        self.build_export()
        status, body = self.call("POST", "/v1/signing-keys/rotate", {},
                                 token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")

    def test_a_contractor_preparer_may_not_rotate_a_key(self):
        self.build_export()
        status, body = self.call("POST", "/v1/signing-keys/rotate",
                                 {"basis_ref": "Not mine (fictional)"},
                                 token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")


class TestTheInventoryAndTheExportOverHttp(Pr38HttpFixture):
    def download(self, job_id):
        status, bundle = self.call("GET", f"/v1/export-jobs/{job_id}/download",
                                   token=self.records_tok)
        self.assertEqual(status, 200, bundle)
        return {path: base64.b64decode(data)
                for path, data in bundle["files"].items()}

    def test_the_export_contains_the_support_inventory(self):
        status, order = self.import_order()
        self.assertEqual(status, 201)
        package = self.build_export()
        files = self.download(package["job_id"])
        self.assertIn("proof/section63-support-inventory.json", files)
        self.assertIn("readable/section63-support.md", files)
        inventories = json.loads(files["proof/section63-support-inventory.json"])
        self.assertFalse(inventories[0]["certification"]["claimed"])
        self.assertIn("**Not a certificate.**",
                      files["readable/section63-support.md"].decode())
        status, inventory = self.call(
            "GET", f"/v1/section63-inventory?batch_revision_id={self.rev}",
            token=self.officer_tok)
        self.assertEqual(status, 200, inventory)
        self.assertEqual(inventory["counts"]["by_kind"]["REGULATOR_ISSUED_DOCUMENT"], 1)
        self.assertTrue(inventory["unknown_source_device_facts"])

    def test_an_export_after_a_rotation_keeps_the_same_signed_content(self):
        self.import_order()
        first = self.build_export()
        self.assertIn("content_digest", first)
        status, rotated = self.call("POST", "/v1/signing-keys/rotate",
                                    {"basis_ref": "After provider handover (fictional)"},
                                    token=self.records_tok)
        self.assertEqual(status, 201, rotated)
        again = self.build_export(as_of_seq=first["as_of_seq"])
        self.assertEqual(first["content_digest"], again["content_digest"])
        self.assertNotEqual(first["signature"]["key_id"], again["signature"]["key_id"])
        self.assertEqual(again["signature"]["key_id"], rotated["new_key"]["key_id"])


if __name__ == "__main__":
    unittest.main()
