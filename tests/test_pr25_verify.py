"""PR-25 offline verification (ADR 29, acceptance A08).

Acceptance: modify one byte, remove an attachment and omit a timestamp trust
chain in separate tests; the verifier reports different failure reasons and
distinct outcomes, never a single generic failure.
"""
import json
import os
import tempfile

from app import verify
from tests import clock
from tests.test_pr24_export import ExportFixture

#: Trust is resolved at the stated signing time, and the package is signed when the test runs
#: (PR-70): a key window written as a literal date would close under the fixture within a year.
FIVE_YEARS_AGO = clock.instant(days=-clock.YEAR * 5)
FIVE_YEARS_AHEAD = clock.instant(days=clock.YEAR * 5)
HALF_YEAR_AHEAD = clock.instant(days=180)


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


class TestSigningTimeTrust(VerifyFixture):
    """PRD 16: resolve trust at the stated signing time, not "now"."""

    def signature(self):
        return json.loads(self.files["proof/index-signature.json"].decode())

    def key_id(self):
        return self.signature()["key_id"]

    def windowed(self, **window):
        material = {"key": self.policy["keys"][self.key_id()]["key"],
                    "key_digest": self.signature()["key_digest"]}
        material.update(window)
        return {"keys": {self.key_id(): material}, "tsa": dict(self.policy["tsa"])}

    def test_key_not_yet_valid_at_signing_time_is_unknown(self):
        result = self.result(trust_policy=self.windowed(valid_from=FIVE_YEARS_AHEAD))
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("SIGNER_KEY_NOT_VALID_AT_SIGNING_TIME",
                      {r["code"] for r in result["reasons"]})
        self.assertEqual(result["verdicts"]["signer_identity"], "unknown")
        self.assertEqual(result["resolved_trust"]["signer"]["state"],
                         "not_valid_at_signing_time")

    def test_key_expired_before_signing_is_unknown(self):
        result = self.result(trust_policy=self.windowed(valid_to=FIVE_YEARS_AGO))
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("SIGNER_KEY_NOT_VALID_AT_SIGNING_TIME",
                      {r["code"] for r in result["reasons"]})

    def test_key_revoked_before_signing_is_untrusted(self):
        result = self.result(trust_policy=self.windowed(revoked_at=clock.instant(days=-clock.YEAR * 5 + 180)))
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("SIGNER_KEY_REVOKED_BEFORE_SIGNING",
                      {r["code"] for r in result["reasons"]})

    def test_key_revoked_after_signing_still_verifies_the_archive(self):
        result = self.result(trust_policy=self.windowed(revoked_at=clock.instant(days=clock.YEAR * 5 + 180)),
                             witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["outcome"], "VERIFIED_WITHIN_SCOPE", result)
        self.assertEqual(result["verdicts"]["signer_identity"], "verified")

    def test_rotated_key_is_resolved_by_its_window(self):
        material = {"key": self.policy["keys"][self.key_id()]["key"],
                    "key_digest": self.signature()["key_digest"]}
        expired = dict(material, valid_to=FIVE_YEARS_AGO)
        valid_from, valid_to = clock.open_window()
        valid = dict(material, valid_from=valid_from, valid_to=valid_to)
        policy = {"keys": {self.key_id(): [expired, valid]},
                  "tsa": dict(self.policy["tsa"])}
        result = self.result(trust_policy=policy, witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["outcome"], "VERIFIED_WITHIN_SCOPE", result)

    def test_windowed_policy_without_a_signing_instant_is_unknown(self):
        signature = self.signature()
        signature.pop("signed_at")
        files = self.repack("proof/index-signature.json",
                            json.dumps(signature, sort_keys=True, indent=2).encode())
        result = self.result(files, trust_policy=self.windowed(
            valid_from=FIVE_YEARS_AGO))
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("SIGNING_TIME_UNKNOWN", {r["code"] for r in result["reasons"]})

    def test_timestamp_before_signing_is_failed_integrity(self):
        signature = self.signature()
        # A signing instant in the future: the timestamp cannot precede it.
        signature["signed_at"] = HALF_YEAR_AHEAD
        files = self.repack("proof/index-signature.json",
                            json.dumps(signature, sort_keys=True, indent=2).encode())
        result = self.result(files)
        self.assertEqual(result["outcome"], "FAILED_INTEGRITY")
        self.assertIn("TIMESTAMP_BEFORE_SIGNING",
                      {r["code"] for r in result["reasons"]})

    def test_timestamp_authority_window_is_checked_at_timestamp_time(self):
        tsa_key = self.package["timestamp"]["tsa_key_id"]
        material = dict(self.policy["tsa"][tsa_key], valid_to=FIVE_YEARS_AGO)
        policy = {"keys": dict(self.policy["keys"]), "tsa": {tsa_key: material}}
        result = self.result(trust_policy=policy)
        self.assertEqual(result["outcome"], "INDETERMINATE_TRUST")
        self.assertIn("TSA_NOT_VALID_AT_TIMESTAMP_TIME",
                      {r["code"] for r in result["reasons"]})
        self.assertEqual(result["resolved_trust"]["tsa"]["state"],
                         "not_valid_at_signing_time")

    def test_policy_from_the_store_states_the_key_window(self):
        material = self.policy["keys"][self.key_id()]
        self.assertTrue(material.get("valid_from"))
        result = self.result(witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["outcome"], "VERIFIED_WITHIN_SCOPE")

    def test_newest_known_sequence_is_reported(self):
        result = self.result(witnessed_checkpoint={
            "seq": self.package["as_of_seq"] + 3, "digest": "c" * 64})
        self.assertEqual(result["outcome"], "HISTORICAL_ONLY")
        self.assertEqual(result["newest_known_seq"], self.package["as_of_seq"] + 3)
        result = self.result(witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["newest_known_seq"], self.package["as_of_seq"])


class TestWitnessedHorizon(VerifyFixture):
    """PRD 16: report the newest externally witnessed sequence, and never let
    a valid prefix stand for the whole history (A08)."""

    def test_witness_at_the_cutoff_covers_the_archive(self):
        result = self.result(witnessed_checkpoint=self.checkpoint)
        self.assertEqual(result["newest_witnessed_seq"], self.package["as_of_seq"])
        self.assertTrue(result["witnessed_horizon"]["covers_cutoff"])
        self.assertEqual(result["verdicts"]["history_completeness"], "verified")
        self.assertNotIn("UNWITNESSED_TAIL", {r["code"] for r in result["reasons"]})

    def test_older_witness_reports_an_unwitnessed_tail(self):
        early = {"seq": self.package["as_of_seq"] - 3, "digest": ""}
        result = self.result(witnessed_checkpoint=early)
        self.assertEqual(result["outcome"], "VERIFIED_WITHIN_SCOPE", result)
        self.assertEqual(result["verdicts"]["history_completeness"],
                         "prefix_witnessed")
        self.assertEqual(result["newest_witnessed_seq"], self.package["as_of_seq"] - 3)
        self.assertFalse(result["witnessed_horizon"]["covers_cutoff"])
        self.assertIn("UNWITNESSED_TAIL", {r["code"] for r in result["reasons"]})

    def test_older_witness_with_matching_digest_still_reports_the_horizon(self):
        early = {"seq": self.package["as_of_seq"] - 3}
        result = self.result(witnessed_checkpoint=early)
        self.assertEqual(result["verdicts"]["history_completeness"],
                         "prefix_witnessed")
        self.assertEqual(result["newest_witnessed_seq"], self.package["as_of_seq"] - 3)

    def test_newer_witness_is_reported_as_behind_it(self):
        result = self.result(witnessed_checkpoint={
            "seq": self.package["as_of_seq"] + 2, "digest": "d" * 64})
        self.assertEqual(result["verdicts"]["history_completeness"],
                         "behind_witness")
        self.assertEqual(result["newest_witnessed_seq"], self.package["as_of_seq"] + 2)
        self.assertFalse(result["witnessed_horizon"]["covers_cutoff"])
        self.assertEqual(result["outcome"], "HISTORICAL_ONLY")

    def test_no_witness_reports_no_horizon(self):
        result = self.result()
        self.assertIsNone(result["newest_witnessed_seq"])
        self.assertFalse(result["witnessed_horizon"]["covers_cutoff"])
        self.assertEqual(result["verdicts"]["history_completeness"], "unknown")
