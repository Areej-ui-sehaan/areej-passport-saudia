"""PR-25 offline verification (PRD 16, acceptance A08).

The verifier works from a directory or an in-memory file mapping, needs no
vendor database and no network, and reports **separate verdicts** for file
integrity, signer identity, time evidence, history completeness, freshness
and scope.  Trust is resolved from a policy handed over through an
independent administrative channel: a key (or timestamp root) supplied only
inside the archive is never trusted and yields an explicit unknown rather
than a pass (ADR 30).

Distinct outcomes (never collapsed into a single failure reason):

``VERIFIED_WITHIN_SCOPE``  bytes, statements and the witnessed cutoff agree
``LIMITED_BY_SCOPE``       an approved derivative withheld declared material
``INCOMPLETE``             an expected original is absent
``FAILED_INTEGRITY``       a digest, length, signature or event link changed
``INDETERMINATE_TRUST``    signer or timestamp trust cannot be established
``HISTORICAL_ONLY``        a trusted later checkpoint or sequence exists
``INVALID``                the package itself is not a well-formed archive
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os

from .util import canonical_json, now_iso, sha256_hex

VERIFIER_VERSION = "bp-verify/1.0"
FORMAT_VERSION = "batch-passport-export/1"

#: Archive format versions this verifier accepts, with the profiles each one
#: may declare.  A format that is not listed is refused rather than guessed
#: at, and publication requires a fixture per entry (PRD 16 / A08).
SUPPORTED_FORMATS = {FORMAT_VERSION: ("FULL", "REDACTED")}

REQUIRED_ENTRIES = [
    "case/case.json",
    "proof/signed-manifests.json",
    "proof/signatures.json",
    "proof/decisions.json",
    "proof/delegations.json",
    "proof/receipts.json",
    "proof/disputes.json",
    "proof/signer-evidence.json",
    "events/events.json",
    "readable/chronology.md",
    "readable/decisions.md",
    "readable/disputes.md",
    "readable/scope.md",
    "readable/inventory.md",
    "readable/verify.md",
]
REQUIRED_PACKAGING = ["index.json", "proof/index-signature.json", "proof/timestamps.json"]

OUTCOMES = ["INVALID", "FAILED_INTEGRITY", "INCOMPLETE", "INDETERMINATE_TRUST",
            "HISTORICAL_ONLY", "LIMITED_BY_SCOPE", "VERIFIED_WITHIN_SCOPE"]

_EXECUTABLE_MAGIC = (b"\x7fELF", b"MZ")


# ----------------------------------------------------------------- helpers
def load_directory(path: str) -> dict:
    """Read an extracted package directory into an in-memory file mapping."""
    files = {}
    for root, _dirs, names in os.walk(path):
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, path).replace(os.sep, "/")
            with open(full, "rb") as handle:
                files[rel] = handle.read()
    return files


def _policy_candidates(policy, key_id) -> list:
    """Every trust-policy entry for ``key_id`` (rotation keeps several).

    The same key id may appear more than once with different validity
    windows — a rotation or renewal.  Resolution therefore returns the
    candidate that was valid at the stated signing time rather than the
    first one found (PRD 16, "resolve trust at the stated signing time").
    """
    if not isinstance(policy, dict):
        return []
    found = []
    for bucket in ("keys", "tsa", "roots"):
        entries = policy.get(bucket) or {}
        if isinstance(entries, dict) and key_id in entries:
            value = entries[key_id]
            for item in (value if isinstance(value, list) else [value]):
                if item:
                    found.append(item)
        if isinstance(entries, list):
            for item in entries:
                if isinstance(item, dict) and item.get("key_id") == key_id:
                    found.append(item)
    return found


def _policy_key(policy, key_id):
    candidates = _policy_candidates(policy, key_id)
    return candidates[0] if candidates else None


def _instant(value):
    """Tolerant ISO-8601 instant parse for archive and policy claims."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        from datetime import datetime
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _material_window(material) -> dict:
    if not isinstance(material, dict):
        return {"valid_from": None, "valid_to": None, "revoked_at": None}
    return {"valid_from": material.get("valid_from"),
            "valid_to": material.get("valid_to"),
            "revoked_at": material.get("revoked_at")}


def _window_state(window: dict, when) -> str:
    """``ok`` / ``before_validity`` / ``after_validity`` / ``revoked`` / ``no_window``."""
    start, end, revoked = (_instant(window.get("valid_from")),
                           _instant(window.get("valid_to")),
                           _instant(window.get("revoked_at")))
    if start is None and end is None and revoked is None:
        return "no_window"
    if when is None:
        return "time_unknown"
    if revoked is not None and revoked <= when:
        return "revoked"
    if start is not None and when < start:
        return "before_validity"
    if end is not None and when > end:
        return "after_validity"
    return "ok"


def _resolve_trust(policy, key_id, when):
    """Pick the candidate valid at ``when``.

    Returns ``(material, state, window)`` where ``state`` is one of
    ``trusted``, ``no_root``, ``time_unknown``, ``not_valid_at_signing_time``
    or ``revoked_before_signing``.  A candidate without any window keeps the
    older always-valid behaviour so previously issued policies still work.
    """
    candidates = _policy_candidates(policy, key_id)
    if not candidates:
        return None, "no_root", None
    windowed = [(m, _window_state(_material_window(m), when)) for m in candidates]
    for material, state in windowed:
        if state in ("ok", "no_window"):
            return material, "trusted", _material_window(material)
    states = {state for _m, state in windowed}
    if "time_unknown" in states and len(states) == 1:
        return None, "time_unknown", None
    if "revoked" in states:
        return None, "revoked_before_signing", None
    return None, "not_valid_at_signing_time", None


def _secret(material):
    if isinstance(material, str):
        return material
    if isinstance(material, dict):
        return material.get("key") or material.get("secret")
    return None


def _material_digest(material):
    if isinstance(material, dict):
        return material.get("key_digest")
    return None


def _signature_input(content_digest):
    return {"content_digest": content_digest, "format_version": FORMAT_VERSION,
            "purpose": "ARCHIVE_PACKAGE"}


def _timestamp_input(content_digest, timestamped_at):
    return {"content_digest": content_digest, "timestamped_at": timestamped_at,
            "format_version": FORMAT_VERSION, "purpose": "ARCHIVE_TIMESTAMP"}


def _sign(secret, payload):
    return hmac.new(secret.encode("utf-8"), canonical_json(payload),
                    hashlib.sha256).hexdigest()


def _content_digest(index: dict) -> str:
    core = {
        "format_version": index.get("format_version"),
        "case": index.get("case"),
        "cutoff_seq": index.get("cutoff_seq"),
        "scope": index.get("scope"),
        "completeness": index.get("completeness"),
        "claims_original_completeness": index.get("claims_original_completeness"),
        "entries": [{"path": e.get("path"), "logical_id": e.get("logical_id"),
                     "entry_kind": e.get("entry_kind"), "length": e.get("length"),
                     "digest": e.get("digest"), "inclusion": e.get("inclusion"),
                     "category": e.get("category")}
                    for e in index.get("entries") or [] if e.get("signed_content")],
    }
    return sha256_hex(canonical_json(core))


def _unsafe_path(path: str) -> bool:
    if not isinstance(path, str) or not path:
        return True
    if path.startswith(("/", "\\")) or "\\" in path or ".." in path.split("/"):
        return True
    if path.startswith("~"):
        return True
    return False


def _degrade(current: str, candidate: str) -> str:
    rank = {"verified": 0, "unknown": 2, "missing": 2, "failed": 3}
    return current if rank.get(current, 0) >= rank.get(candidate, 0) else candidate


#: Reasons that make the package's integrity (not just its trust) fail.
FAILED_CODES = {
    "CONTENT_DIGEST_MISMATCH", "DIGEST_MISMATCH", "LENGTH_MISMATCH",
    "EXECUTABLE_CONTENT", "SIGNATURE_INVALID", "SIGNATURE_UNPARSEABLE",
    "SIGNATURE_SCOPE_MISMATCH", "TIMESTAMP_UNPARSEABLE", "TIMESTAMP_SCOPE_MISMATCH",
    "TIMESTAMP_TOKEN_INVALID", "TIMESTAMP_BEFORE_SIGNING", "EVENT_DIGEST_MISMATCH", "EVENT_LINK_MISMATCH",
    "EVENT_ORDER_INVALID", "EVENT_HEAD_MISMATCH", "CUTOFF_MISMATCH",
    "JOURNAL_HEAD_MISMATCH", "WITNESSED_DIGEST_MISMATCH",
}
INCOMPLETE_CODES = {"MISSING_REQUIRED_FILE", "ORIGINAL_NOT_RETAINED",
                    "MISSING_INDEX_ENTRY", "EVENTS_MISSING", "SIGNATURE_MISSING"}


# ------------------------------------------------------------------ verify
def verify_files(files: dict, *, trust_policy=None, witnessed_checkpoint=None,
                 current_seq=None) -> dict:
    """Verify a package given its files. Returns verdicts and one outcome."""
    reasons: list[dict] = []
    verdicts = {"files": "unknown", "signer_identity": "unknown",
                "time_evidence": "unknown", "history_completeness": "unknown",
                "freshness": "current_as_of_cutoff", "scope": "within_scope"}
    result = {
        "verifier_version": VERIFIER_VERSION,
        "outcome": None,
        "verdicts": verdicts,
        "files": [],
        "reasons": reasons,
        "scope": None,
        "content_digest": None,
        "cutoff_seq": None,
        "witnessed_seq": None,
        "newest_witnessed_seq": None,
        "newest_known_seq": None,
        "witnessed_horizon": None,
        "resolved_trust": {"signer": None, "tsa": None},
        "verified_at": now_iso(),
    }

    def fail(code, detail, path=None):
        entry = {"code": code, "detail": detail}
        if path:
            entry["path"] = path
        reasons.append(entry)

    # 1 -- index structure ---------------------------------------------------
    raw_index = files.get("index.json")
    if raw_index is None:
        fail("INDEX_MISSING", "index.json is absent; the archive cannot be described.")
        return _finish(result, verdicts, "INVALID")
    try:
        index = json.loads(raw_index.decode("utf-8"))
    except Exception:
        fail("INDEX_UNPARSEABLE", "index.json is not valid UTF-8 JSON.")
        return _finish(result, verdicts, "INVALID")
    if index.get("format_version") != FORMAT_VERSION:
        fail("UNSUPPORTED_FORMAT", "The archive format version is not supported.",
             "index.json")
        return _finish(result, verdicts, "INVALID")
    result["scope"] = index.get("scope")
    result["cutoff_seq"] = index.get("cutoff_seq")
    result["content_digest"] = index.get("content_digest")

    entries = index.get("entries")
    if not isinstance(entries, list) or not entries:
        fail("INDEX_ENTRIES_MISSING", "index.json has no entries.", "index.json")
        return _finish(result, verdicts, "INVALID")
    seen = set()
    duplicate = False
    for entry in entries:
        path = entry.get("path")
        if path in seen:
            duplicate = True
        seen.add(path)
        if _unsafe_path(path):
            fail("UNSAFE_ARCHIVE_PATH", f"Unsafe archive path: {path!r}.", path)
    if duplicate:
        fail("DUPLICATE_PATH", "index.json lists the same path more than once.", "index.json")
    index_paths = {e.get("path") for e in entries}
    missing_entries = [p for p in REQUIRED_ENTRIES if p not in index_paths]
    if missing_entries:
        fail("MISSING_INDEX_ENTRY",
             "The inventory omits required entries: " + ", ".join(missing_entries))

    # 2 -- signed content digest --------------------------------------------
    expected_digest = _content_digest(index)
    if expected_digest != index.get("content_digest"):
        fail("CONTENT_DIGEST_MISMATCH",
             "The recomputed signed content digest does not match the index.", "index.json")

    # 3 -- per-file integrity ------------------------------------------------
    profile = (index.get("scope") or {}).get("profile")
    omissions = (index.get("scope") or {}).get("omissions") or []
    authorised = {o.get("category") for o in omissions if o.get("authority_ref")}
    files_verdict = "verified"
    for entry in entries:
        path = entry.get("path")
        if path == "index.json":
            continue
        record = {"path": path, "logical_id": entry.get("logical_id"),
                  "entry_kind": entry.get("entry_kind"), "verdict": "verified"}
        data = files.get(path)
        if data is None:
            if entry.get("inclusion") == "withheld":
                if entry.get("category") in authorised:
                    record["verdict"] = "withheld_by_design"
                    files_verdict = _worse(files_verdict, "limited")
                else:
                    record["verdict"] = "unauthorised_omission"
                    fail("UNAUTHORISED_OMISSION",
                         "A withheld entry has no authorising omission.", path)
                    files_verdict = _worse(files_verdict, "failed")
            elif entry.get("inclusion") == "reference_only":
                record["verdict"] = "reference_only"
                fail("ORIGINAL_NOT_RETAINED",
                     "The original bytes for this logical ID were never retained.", path)
                files_verdict = _worse(files_verdict, "missing")
            else:
                record["verdict"] = "missing_required_file"
                fail("MISSING_REQUIRED_FILE",
                     "An expected original is absent from the archive.", path)
                files_verdict = _worse(files_verdict, "missing")
            result["files"].append(record)
            continue
        digest = sha256_hex(data)
        if digest != entry.get("digest"):
            record["verdict"] = "digest_mismatch"
            fail("DIGEST_MISMATCH", "The bytes changed after the index was signed.", path)
            files_verdict = _worse(files_verdict, "failed")
        elif int(entry.get("length") or 0) != len(data):
            record["verdict"] = "length_mismatch"
            fail("LENGTH_MISMATCH", "The file length does not match the inventory.", path)
            files_verdict = _worse(files_verdict, "failed")
        elif entry.get("entry_kind") == "object" and data.startswith(_EXECUTABLE_MAGIC):
            record["verdict"] = "unsafe_content"
            fail("EXECUTABLE_CONTENT", "A packaged object is executable content.", path)
            files_verdict = _worse(files_verdict, "failed")
        result["files"].append(record)
    for path in files:
        if path == "index.json":
            continue
        if path not in index_paths:
            fail("UNEXPECTED_FILE", "A file is present that the inventory does not list.", path)
            files_verdict = _worse(files_verdict, "failed")
    verdicts["files"] = files_verdict

    # 4 -- signer identity ---------------------------------------------------
    raw_signature = files.get("proof/index-signature.json")
    signature = None
    verdicts["signer_identity"] = "verified"
    if raw_signature is None:
        verdicts["signer_identity"] = "missing"
        fail("SIGNATURE_MISSING", "The detached index signature is absent.")
    else:
        try:
            signature = json.loads(raw_signature.decode("utf-8"))
        except Exception:
            verdicts["signer_identity"] = "failed"
            fail("SIGNATURE_UNPARSEABLE", "The detached signature is not valid JSON.")
    signer_evidence = _load_json(files.get("proof/signer-evidence.json"))
    signing_time = None
    if signature is not None:
        key_id = signature.get("key_id")
        if signature.get("content_digest") != index.get("content_digest"):
            verdicts["signer_identity"] = _degrade(verdicts["signer_identity"], "failed")
            fail("SIGNATURE_SCOPE_MISMATCH",
                 "The signature does not cover this package's content digest.")
        if signer_evidence and signer_evidence.get("key_digest") != signature.get("key_digest"):
            verdicts["signer_identity"] = _degrade(verdicts["signer_identity"], "unknown")
            fail("KEY_SUBSTITUTION",
                 "The archived signer evidence does not match the signing key.")
        signing_time = _instant(signature.get("signed_at"))
        material, trust_state, window = _resolve_trust(trust_policy, key_id, signing_time)
        result["resolved_trust"]["signer"] = {
            "key_id": key_id, "resolved_at": signature.get("signed_at"),
            "state": trust_state, "window": window}
        if trust_state != "trusted":
            verdicts["signer_identity"] = _degrade(verdicts["signer_identity"], "unknown")
        if trust_state == "no_root":
            fail("SIGNER_ROOT_NOT_TRUSTED",
                 "The signer root is not in the externally provisioned trust policy; "
                 "a root supplied only by the archive cannot establish trust.")
        elif trust_state == "time_unknown":
            fail("SIGNING_TIME_UNKNOWN",
                 "The archive states no signing instant, so a windowed trust entry "
                 "cannot be resolved; trust stays unknown.")
        elif trust_state == "not_valid_at_signing_time":
            fail("SIGNER_KEY_NOT_VALID_AT_SIGNING_TIME",
                 "The signer key was not valid at the stated signing time under the "
                 "externally provisioned trust policy.")
        elif trust_state == "revoked_before_signing":
            fail("SIGNER_KEY_REVOKED_BEFORE_SIGNING",
                 "The signer key was already revoked at the stated signing time.")
        if trust_state == "trusted":
            claimed = _material_digest(material)
            if claimed and signature.get("key_digest") and claimed != signature["key_digest"]:
                verdicts["signer_identity"] = _degrade(verdicts["signer_identity"], "unknown")
                fail("TRUST_POLICY_KEY_MISMATCH",
                     "The trust policy holds different key material for this key id.")
            secret = _secret(material)
            if not secret:
                verdicts["signer_identity"] = _degrade(verdicts["signer_identity"], "unknown")
                fail("TRUST_POLICY_INCOMPLETE",
                     "The trust policy entry carries no verification material.")
            elif not hmac.compare_digest(
                    _sign(secret, _signature_input(index.get("content_digest"))),
                    str(signature.get("value") or "")):
                verdicts["signer_identity"] = _degrade(verdicts["signer_identity"], "failed")
                fail("SIGNATURE_INVALID", "The detached signature does not verify.")

    # 5 -- time evidence -----------------------------------------------------
    raw_timestamp = files.get("proof/timestamps.json")
    timestamp = _load_json(raw_timestamp)
    verdicts["time_evidence"] = "verified"
    if raw_timestamp is None:
        verdicts["time_evidence"] = "missing"
        fail("TIMESTAMP_PROOF_MISSING",
             "No archive timestamp is present; the time of packaging is unknown.")
    elif timestamp is None:
        verdicts["time_evidence"] = "failed"
        fail("TIMESTAMP_UNPARSEABLE", "The archive timestamp is not valid JSON.")
    else:
        if not timestamp.get("chain"):
            verdicts["time_evidence"] = _degrade(verdicts["time_evidence"], "unknown")
            fail("TIMESTAMP_TRUST_CHAIN_MISSING",
                 "The timestamp carries no trust chain; its trust is unknown.")
        if timestamp.get("content_digest") != index.get("content_digest"):
            verdicts["time_evidence"] = _degrade(verdicts["time_evidence"], "failed")
            fail("TIMESTAMP_SCOPE_MISMATCH",
                 "The timestamp does not cover this package's content digest.")
        timestamped_time = _instant(timestamp.get("timestamped_at"))
        if signing_time is not None and timestamped_time is not None \
                and timestamped_time < signing_time:
            verdicts["time_evidence"] = _degrade(verdicts["time_evidence"], "failed")
            fail("TIMESTAMP_BEFORE_SIGNING",
                 "The archive timestamp precedes the stated signing instant.")
        tsa_key_id = timestamp.get("tsa_key_id")
        tsa_material, tsa_state, tsa_window = _resolve_trust(
            trust_policy, tsa_key_id, timestamped_time)
        result["resolved_trust"]["tsa"] = {
            "key_id": tsa_key_id, "resolved_at": timestamp.get("timestamped_at"),
            "state": tsa_state, "window": tsa_window}
        if tsa_state != "trusted":
            verdicts["time_evidence"] = _degrade(verdicts["time_evidence"], "unknown")
        if tsa_state == "no_root":
            fail("TSA_ROOT_NOT_TRUSTED",
                 "The timestamp authority is not in the externally provisioned "
                 "trust policy; timestamp trust is unknown.")
        elif tsa_state == "time_unknown":
            fail("TIMESTAMP_TIME_UNKNOWN",
                 "The timestamp states no instant, so a windowed trust entry cannot "
                 "be resolved; timestamp trust stays unknown.")
        elif tsa_state == "not_valid_at_signing_time":
            fail("TSA_NOT_VALID_AT_TIMESTAMP_TIME",
                 "The timestamp authority was not valid at the stated timestamp time.")
        elif tsa_state == "revoked_before_signing":
            fail("TSA_REVOKED_BEFORE_TIMESTAMP",
                 "The timestamp authority was already revoked at the stated "
                 "timestamp time.")
        if tsa_state == "trusted":
            secret = _secret(tsa_material)
            if not secret:
                verdicts["time_evidence"] = _degrade(verdicts["time_evidence"], "unknown")
                fail("TSA_POLICY_INCOMPLETE",
                     "The timestamp trust entry carries no verification material.")
            elif not hmac.compare_digest(
                    _sign(secret, _timestamp_input(index.get("content_digest"),
                                                  timestamp.get("timestamped_at"))),
                    str(timestamp.get("token_digest") or "")):
                verdicts["time_evidence"] = _degrade(verdicts["time_evidence"], "failed")
                fail("TIMESTAMP_TOKEN_INVALID", "The timestamp token does not verify.")

    # 6 -- history completeness ---------------------------------------------
    events_doc = _load_json(files.get("events/events.json"))
    if events_doc is None:
        verdicts["history_completeness"] = "missing"
        fail("EVENTS_MISSING", "The ordered event record is absent.")
    else:
        events = events_doc.get("events") or []
        history = "verified"
        prev = None
        for ev in events:
            body = {"organisation_id": ev.get("organisation_id"),
                    "project_id": ev.get("project_id"),
                    "actor_person_id": ev.get("actor_person_id"),
                    "action": ev.get("action"), "entity_type": ev.get("entity_type"),
                    "entity_id": ev.get("entity_id"), "payload": ev.get("payload"),
                    "recorded_at": ev.get("recorded_at"),
                    "previous_digest": ev.get("previous_digest")}
            if sha256_hex(canonical_json(body)) != ev.get("digest"):
                history = "failed"
                fail("EVENT_DIGEST_MISMATCH",
                     "An archived event does not match its recorded digest.",
                     "events/events.json")
                break
            if prev is not None:
                if ev.get("seq") == prev.get("seq") + 1:
                    if ev.get("previous_digest") != prev.get("digest"):
                        history = "failed"
                        fail("EVENT_LINK_MISMATCH",
                             "A contiguous event's previous digest does not link.",
                             "events/events.json")
                        break
                elif ev.get("seq") <= prev.get("seq"):
                    history = "failed"
                    fail("EVENT_ORDER_INVALID", "Events are not in sequence order.",
                         "events/events.json")
                    break
            prev = ev
        if events and events[-1].get("seq") != events_doc.get("last_in_scope_seq"):
            history = "failed"
            fail("EVENT_HEAD_MISMATCH", "The archive head does not match its last event.",
                 "events/events.json")
        if events_doc.get("journal_head_seq") != index.get("cutoff_seq"):
            history = "failed"
            fail("CUTOFF_MISMATCH", "The journal head differs from the declared cutoff.",
                 "events/events.json")
        witnessed = witnessed_checkpoint or {}
        wseq = witnessed.get("seq")
        if isinstance(wseq, bool):
            wseq = None
        try:
            wseq = int(wseq) if wseq is not None else None
        except (TypeError, ValueError):
            wseq = None
        result["witnessed_seq"] = wseq
        if wseq is None:
            if history == "verified":
                history = "unknown"
                fail("CHECKPOINT_NOT_SUPPLIED",
                     "No externally witnessed checkpoint was supplied; a valid prefix "
                     "cannot exclude missing later events.")
        elif wseq > int(index.get("cutoff_seq") or 0):
            if history == "verified":
                history = "behind_witness"
            verdicts["freshness"] = "historical"
            fail("NEWER_WITNESSED_SEQUENCE",
                 f"A trusted checkpoint at sequence {wseq} is newer than this archive.")
        elif wseq == int(index.get("cutoff_seq") or 0):
            if witnessed.get("digest") and witnessed.get("digest") != events_doc.get(
                    "journal_head_digest"):
                history = "failed"
                fail("JOURNAL_HEAD_MISMATCH",
                     "The independently witnessed journal head does not match.")
            elif history == "verified":
                history = "verified"
        else:
            match = next((e for e in events if e.get("seq") == wseq), None)
            if match is None:
                if history == "verified":
                    history = "unknown"
                fail("WITNESSED_SEQUENCE_NOT_IN_ARCHIVE",
                     "The witnessed sequence is not in the exported event span.")
            elif witnessed.get("digest") and match.get("digest") != witnessed.get("digest"):
                history = "failed"
                fail("WITNESSED_DIGEST_MISMATCH",
                     "The witnessed digest does not match the archived event.")
            else:
                # The witnessed prefix is intact, but everything after it was
                # never independently witnessed.  Report the horizon instead
                # of letting a valid prefix stand for the whole history
                # (PRD 16, A08: an intact prefix cannot be the latest state).
                if history == "verified":
                    history = "prefix_witnessed"
                fail("UNWITNESSED_TAIL",
                     f"The newest externally witnessed sequence is {wseq}; events "
                     f"after it up to the cutoff "
                     f"{int(index.get('cutoff_seq') or 0)} are not externally witnessed.")
        result["newest_witnessed_seq"] = wseq
        result["witnessed_horizon"] = {
            "seq": wseq, "digest": witnessed.get("digest"),
            "covers_cutoff": wseq == int(index.get("cutoff_seq") or 0)}
        verdicts["history_completeness"] = history

    # 7 -- freshness ---------------------------------------------------------
    try:
        current = int(current_seq) if current_seq is not None else None
    except (TypeError, ValueError):
        current = None
    if current is not None and current > int(index.get("cutoff_seq") or 0):
        verdicts["freshness"] = "historical"
        fail("NEWER_SEQUENCE_EXISTS",
             "A newer committed sequence exists; this archive is history, not "
             "current authority.")

    result["newest_known_seq"] = max(
        [v for v in (result.get("cutoff_seq"), result.get("witnessed_seq"), current)
         if isinstance(v, int)] or [0]) or None

    # 8 -- scope -------------------------------------------------------------
    scope = index.get("scope") or {}
    claims = bool(index.get("claims_original_completeness"))
    if profile == "REDACTED":
        if claims:
            verdicts["scope"] = "invalid_completeness_claim"
            fail("REDACTED_CLAIMS_COMPLETENESS",
                 "A redacted derivative cannot claim original completeness.")
        if not scope.get("derivative_of"):
            verdicts["scope"] = "invalid_derivative"
            fail("DERIVATIVE_IDENTITY_MISSING",
                 "The derivative does not identify the original package.")
        if not omissions or not authorised:
            if verdicts["scope"] == "within_scope":
                verdicts["scope"] = "invalid_derivative"
            fail("OMISSIONS_UNAUTHORISED",
                 "The derivative declares no authorised omission category.")
        if verdicts["scope"] == "within_scope":
            verdicts["scope"] = "limited"
    elif profile != "FULL":
        verdicts["scope"] = "invalid_profile"
        fail("PROFILE_UNKNOWN", "The archive declares an unknown profile.")
    elif not claims:
        verdicts["scope"] = "declared_incomplete"
    if profile == "FULL" and scope.get("derivative_of"):
        verdicts["scope"] = "invalid_derivative"
        fail("DERIVATIVE_CLAIM_ON_FULL",
             "A full package cannot claim to be a derivative.")

    # 9 -- outcome -----------------------------------------------------------
    codes = {r["code"] for r in reasons}
    severity = ["VERIFIED_WITHIN_SCOPE"]
    if codes & FAILED_CODES:
        severity.append("FAILED_INTEGRITY")
    if codes & INCOMPLETE_CODES or verdicts["files"] == "unauthorised_omission" \
            or verdicts["scope"] == "declared_incomplete":
        severity.append("INCOMPLETE")
    if verdicts["signer_identity"] != "verified" or verdicts["time_evidence"] != "verified":
        severity.append("INDETERMINATE_TRUST")
    if verdicts["history_completeness"] == "failed":
        severity.append("FAILED_INTEGRITY")
    if verdicts["scope"] in ("invalid_completeness_claim", "invalid_derivative",
                             "invalid_profile"):
        severity.append("INVALID")
    if {"UNSAFE_ARCHIVE_PATH", "DUPLICATE_PATH", "UNEXPECTED_FILE",
            "UNSUPPORTED_FORMAT", "INDEX_MISSING", "INDEX_UNPARSEABLE",
            "INDEX_ENTRIES_MISSING"} & codes:
        severity.append("INVALID")
    if verdicts["freshness"] == "historical":
        severity.append("HISTORICAL_ONLY")
    if verdicts["scope"] == "limited":
        severity.append("LIMITED_BY_SCOPE")
    outcome = next((o for o in OUTCOMES if o in severity), "VERIFIED_WITHIN_SCOPE")
    return _finish(result, verdicts, outcome)


def _load_json(raw):
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return value if isinstance(value, dict) else None


def _worse(current: str, candidate: str) -> str:
    rank = {"verified": 0, "limited": 1, "missing": 2, "failed": 3}
    return current if rank.get(current, 0) >= rank.get(candidate, 0) else candidate


def _finish(result, verdicts, outcome):
    result["verdicts"] = verdicts
    result["outcome"] = outcome
    result["reasons"] = sorted(result["reasons"], key=lambda r: (r["code"], r.get("path") or ""))
    result["summary"] = _summary(outcome, result["reasons"])
    return result


def _summary(outcome, reasons):
    base = {
        "VERIFIED_WITHIN_SCOPE": "All declared bytes and statements match the witnessed cutoff.",
        "LIMITED_BY_SCOPE": "The archive is intact but withholds declared, authorised material.",
        "INCOMPLETE": "An expected original is missing; no positive completeness claim is made.",
        "FAILED_INTEGRITY": "A digest, signature, timestamp or event link does not match.",
        "INDETERMINATE_TRUST": "The bytes match but signer or timestamp trust cannot be established.",
        "HISTORICAL_ONLY": "The archive is intact but a trusted checkpoint shows it is not current.",
        "INVALID": "The archive is not a well-formed package and cannot be relied on.",
    }[outcome]
    return base


def verify_directory(path: str, **kwargs) -> dict:
    return verify_files(load_directory(path), **kwargs)
