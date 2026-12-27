"""PR-25 offline verification (ADR 29, acceptance A08).

Acceptance: modify one byte, remove an attachment and omit a timestamp trust
chain in separate tests; the verifier reports different failure reasons and
distinct outcomes, never a single generic failure.
"""
import json
import os
import tempfile

from app import verify
from tests.test_pr24_export import ExportFixture


class VerifyFixture(ExportFixture):
    def setUp(self):
        super().setUp()
        self.package = self.build()
        self.files = dict(self.package["files"])
        self.policy = self.policy(self.package)
        events = json.loads(self.files["events/events.json"].decode())
        self.checkpoint = {"seq": events["journal_head_seq"],
                           "digest": events["journal_head_digest"]}

    def result(self, files=None, **kw):
        kw.setdefault("trust_policy", self.policy)
        return verify.verify_files(files if files is not None else self.files, **kw)

    def repack(self, path, data=None):
        """Rewrite a packaging file coherently: packaging digests are not part
        of the signed content digest, so the archive stays valid apart from
        the property under test (an omitted chain is not a forged byte)."""
        import hashlib
        files = dict(self.files)
        index = json.loads(files["index.json"].decode())
        if data is None:
            del files[path]
            index["entries"] = [e for e in index["entries"] if e["path"] != path]
        else:
            files[path] = data
            entry = next(e for e in index["entries"] if e["path"] == path)
            entry["digest"] = hashlib.sha256(data).hexdigest()
            entry["length"] = len(data)
        files["index.json"] = json.dumps(index, sort_keys=True, indent=2).encode()
        return files

    def object_path(self, needle=b"pr-24 original lab bytes"):
        for path, data in self.files.items():
            if path.startswith("objects/") and data == needle:
                return path
        raise AssertionError("fixture object missing")


class TestCleanVerification(VerifyFixture):
    def test_verified_within_scope(self):
        result = self.result(witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["outcome"], "VERIFIED_WITHIN_SCOPE", result)
        self.assertEqual(result["verdicts"]["files"], "verified")
        self.assertEqual(result["verdicts"]["signer_identity"], "verified")
        self.assertEqual(result["verdicts"]["time_evidence"], "verified")
        self.assertEqual(result["verdicts"]["history_completeness"], "verified")
        self.assertEqual(result["verdicts"]["freshness"], "current_as_of_cutoff")
        self.assertEqual(result["verdicts"]["scope"], "within_scope")
        self.assertEqual(result["cutoff_seq"], self.package["as_of_seq"])

    def test_verification_from_a_directory_without_vendor_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path, data in self.files.items():
                target = os.path.join(tmp, *path.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as handle:
                    handle.write(data)
            result = verify.verify_directory(tmp, trust_policy=self.policy,
                                             witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["outcome"], "VERIFIED_WITHIN_SCOPE", result)

    def test_without_checkpoint_history_is_explicitly_unknown(self):
        result = self.result()
        self.assertEqual(result["verdicts"]["history_completeness"], "unknown")
        self.assertIn("CHECKPOINT_NOT_SUPPLIED",
                      {r["code"] for r in result["reasons"]})


class TestDistinctFailures(VerifyFixture):
    def test_modified_byte_fails_integrity(self):
        path = self.object_path()
        files = dict(self.files)
        files[path] = files[path][:-1] + b"X"
        result = self.result(files, witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["outcome"], "FAILED_INTEGRITY")
        self.assertIn("DIGEST_MISMATCH", {r["code"] for r in result["reasons"]})
        bad = next(f for f in result["files"] if f["path"] == path)
        self.assertEqual(bad["verdict"], "digest_mismatch")

    def test_removed_attachment_is_incomplete(self):
        path = self.object_path()
        files = dict(self.files)
        del files[path]
        result = self.result(files, witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["outcome"], "INCOMPLETE")
        self.assertIn("MISSING_REQUIRED_FILE",
                      {r["code"] for r in result["reasons"]})
        self.assertEqual(result["verdicts"]["files"], "missing")

    def test_omitted_timestamp_chain_is_indeterminate_trust(self):
        timestamp = json.loads(self.files["proof/timestamps.json"].decode())
        timestamp["chain"] = []
        files = self.repack("proof/timestamps.json", json.dumps(
            timestamp, sort_keys=True, indent=2).encode())
        result = self.result(files, witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("TIMESTAMP_TRUST_CHAIN_MISSING",
                      {r["code"] for r in result["reasons"]})
        self.assertEqual(result["verdicts"]["time_evidence"], "unknown")
        # A different reason than a removed file or a changed byte.
        self.assertNotIn("DIGEST_MISMATCH", {r["code"] for r in result["reasons"]})
        self.assertNotIn("MISSING_REQUIRED_FILE",
                         {r["code"] for r in result["reasons"]})

    def test_missing_timestamp_file_has_its_own_reason(self):
        files = self.repack("proof/timestamps.json")
        result = self.result(files)
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("TIMESTAMP_PROOF_MISSING",
                      {r["code"] for r in result["reasons"]})

    def test_tampered_signature_fails_integrity(self):
        files = dict(self.files)
        signature = json.loads(files["proof/index-signature.json"].decode())
        signature["value"] = "0" * 64
        files["proof/index-signature.json"] = json.dumps(
            signature, sort_keys=True, indent=2).encode()
        result = self.result(files)
        self.assertEqual(result["outcome"], "FAILED_INTEGRITY")
        self.assertIn("SIGNATURE_INVALID", {r["code"] for r in result["reasons"]})

    def test_substituted_trust_source_cannot_establish_trust(self):
        key_id = self.package["signature"]["key_id"]
        policy = {"keys": {key_id: {"key": self.policy["keys"][key_id]["key"],
                                    "key_digest": "f" * 64}},
                  "tsa": dict(self.policy["tsa"])}
        result = self.result(trust_policy=policy)
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("TRUST_POLICY_KEY_MISMATCH",
                      {r["code"] for r in result["reasons"]})
        self.assertEqual(result["verdicts"]["signer_identity"], "unknown")

    def test_tampered_signer_evidence_fails_integrity(self):
        files = dict(self.files)
        evidence = json.loads(files["proof/signer-evidence.json"].decode())
        evidence["key_digest"] = "f" * 64
        files["proof/signer-evidence.json"] = json.dumps(
            evidence, sort_keys=True, indent=2).encode()
        result = self.result(files)
        self.assertEqual(result["outcome"], "FAILED_INTEGRITY")
        self.assertIn("DIGEST_MISMATCH", {r["code"] for r in result["reasons"]})

    def test_no_trust_policy_is_explicit_unknown(self):
        result = verify.verify_files(self.files)
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        codes = {r["code"] for r in result["reasons"]}
        self.assertIn("SIGNER_ROOT_NOT_TRUSTED", codes)
        self.assertIn("TSA_ROOT_NOT_TRUSTED", codes)
        self.assertEqual(result["verdicts"]["files"], "verified")

    def test_tampered_event_payload_fails_history(self):
        files = dict(self.files)
        events = json.loads(files["events/events.json"].decode())
        events["events"][1]["action"] = "REWRITTEN_ACTION"
        files["events/events.json"] = json.dumps(
            events, sort_keys=True, indent=2).encode()
        result = self.result(files)
        self.assertEqual(result["outcome"], "FAILED_INTEGRITY")
        self.assertIn("EVENT_DIGEST_MISMATCH",
                      {r["code"] for r in result["reasons"]})

    def test_unsafe_paths_and_duplicates_are_invalid(self):
        files = dict(self.files)
        index = json.loads(files["index.json"].decode())
        index["entries"].append(dict(index["entries"][0]))
        index["entries"].append({**index["entries"][0],
                                 "path": "../escape/readable.md"})
        files["index.json"] = json.dumps(index, sort_keys=True, indent=2).encode()
        result = verify.verify_files(files, trust_policy=self.policy)
        codes = {r["code"] for r in result["reasons"]}
        self.assertEqual(result["outcome"], "INVALID")
        self.assertIn("DUPLICATE_PATH", codes)
        self.assertIn("UNSAFE_ARCHIVE_PATH", codes)


class TestFreshness(VerifyFixture):
    def test_newer_witnessed_checkpoint_is_historical(self):
        result = self.result(witnessed_checkpoint={
            "seq": self.package["as_of_seq"] + 5,
            "digest": "a" * 64})
        self.assertEqual(result["outcome"], "HISTORICAL_ONLY")
        self.assertEqual(result["verdicts"]["freshness"], "historical")
        self.assertIn("NEWER_WITNESSED_SEQUENCE",
                      {r["code"] for r in result["reasons"]})

    def test_newer_current_sequence_is_historical(self):
        result = self.result(current_seq=self.package["as_of_seq"] + 1)
        self.assertEqual(result["outcome"], "HISTORICAL_ONLY")
        self.assertIn("NEWER_SEQUENCE_EXISTS",
                      {r["code"] for r in result["reasons"]})

    def test_witnessed_head_mismatch_fails_integrity(self):
        result = self.result(witnessed_checkpoint={
            "seq": self.package["as_of_seq"], "digest": "b" * 64})
        self.assertEqual(result["outcome"], "FAILED_INTEGRITY")
        self.assertIn("JOURNAL_HEAD_MISMATCH",
                      {r["code"] for r in result["reasons"]})
