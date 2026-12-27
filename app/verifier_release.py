"""PR-25 verifier handover: pinned releases, fixtures, kits and retirement
(PRD 16, A08).

PRD 16 requires more than a verifier that works today:

* a **human-readable specification** and a **checksum-pinned verifier
  release**, so a reviewer knows exactly which bytes they are running;
* a **signed example bundle** and **deliberately failed fixtures**, so the
  recipient can prove to themselves that the verifier distinguishes the
  outcomes rather than always answering "ok";
* an **independently produced sample package for every supported manifest
  version** (PRD 29, required automation);
* a verifier **kept for each supported profile through the longest binding
  retention period**, retired only after the preserved original has been
  tested and a migration attestation recorded (PRD 16, version support).

This module turns each of those from prose into a stored, checkable fact:

``verifier_releases``   the published verifier and its one-way checksum pin
``archive_fixtures``    example and deliberately failed packages per format
``verifier_kits``       the handover kit (spec, pinned verifier sources, the
                        signed example, the fixtures and the self-check)

A kit is only published when the compatibility report has no gaps for its
format version and the fixtures cover the A08 observation classes; the pin
is written at publication and can never be re-pointed.  Retirement is
refused while no supported successor exists, and requires that the
preserved original still verifies under that successor (ADR 34).
"""
from __future__ import annotations

import hashlib
import json
import os

from . import auth, export_package, retention, verify as verifier
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import canonical_json, new_id, now_iso, sha256_hex

KIT_FORMAT = "bp-kit/1.0"
FIXTURE_ORIGINS = {"INDEPENDENT", "SELF"}

#: A08 observation classes a handover kit must demonstrate, mapped to the
#: operation that produces them from the example bundle.
FAILED_CASES = {
    "FAILED_INTEGRITY": "flip_byte",
    "INCOMPLETE": "remove_attachment",
    "INDETERMINATE_TRUST": "omit_timestamp_chain",
}
#: Additional cases the kit demonstrates when the fixtures supply them.
EXTRA_CASES = {"HISTORICAL_ONLY": "older_snapshot"}

#: Outcomes that still prove the preserved original is intact (trust may be
#: unresolvable years later; a damaged original is not acceptable).
_PRESERVED_OK = {"VERIFIED_WITHIN_SCOPE", "LIMITED_BY_SCOPE", "HISTORICAL_ONLY",
                 "INDETERMINATE_TRUST"}


# --------------------------------------------------------------------- rows
def _release_row(store: Store, release_id) -> dict:
    row = store.q1("SELECT * FROM verifier_releases WHERE id=?", (release_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _kit_row(store: Store, kit_id) -> dict:
    row = store.q1("SELECT * FROM verifier_kits WHERE id=?", (kit_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def public_release(row: dict) -> dict:
    out = dict(row)
    out["profiles"] = json.loads(out.pop("profiles_json") or "[]")
    return out


def public_fixture(row: dict) -> dict:
    out = dict(row)
    out["expected_reasons"] = json.loads(out.pop("expected_reasons_json") or "[]")
    out["actual_reasons"] = json.loads(out.pop("actual_reasons_json") or "[]")
    return out


def public_kit(store: Store, row: dict) -> dict:
    files = [{"path": r["path"], "digest": r["digest"], "length": r["length"]}
             for r in store.q("SELECT path, digest, length FROM verifier_kit_files"
                              " WHERE kit_id=? ORDER BY path", (row["id"],))]
    out = dict(row)
    out["self_check"] = json.loads(out.pop("self_check_json") or "{}")
    out["files"] = files
    out["file_count"] = len(files)
    return out


# ------------------------------------------------------------ releases
def register_release(store: Store, actor: Actor, *, verifier_version,
                     format_version=verifier.FORMAT_VERSION, profiles=None,
                     release_ref="", spec_ref="", supersedes_id=None,
                     artefact_digest="", note="") -> dict:
    """Publish a verifier release.  ``artefact_digest`` may be omitted; the
    kit publication then pins it, once."""
    auth.check_action(store, actor, "verifier_admin")
    supported = verifier.SUPPORTED_FORMATS.get(format_version)
    if not supported:
        raise validation("This archive format version is not supported by the "
                         "verifier.", code="FORMAT_NOT_SUPPORTED",
                         supported_formats=sorted(verifier.SUPPORTED_FORMATS))
    if not isinstance(verifier_version, str) or not verifier_version.strip():
        raise validation("verifier_version must be a non-empty release string.")
    wanted = list(profiles or supported)
    if not isinstance(wanted, list) or any(p not in supported for p in wanted):
        raise validation("profiles must be drawn from the format's supported "
                         "profiles.", supported_profiles=list(supported))
    if not isinstance(release_ref, str) or not release_ref.strip():
        raise missing_basis("release_ref", "Records officer")
    if artefact_digest and (not isinstance(artefact_digest, str)
                            or len(artefact_digest) != 64):
        raise validation("artefact_digest must be a SHA-256 hex digest.")
    supersedes = None
    if supersedes_id:
        supersedes = _release_row(store, supersedes_id)
        if supersedes["status"] != "supported":
            raise validation("A superseded release must still be supported.",
                             code="SUPERSEDED_RELEASE_RETIRED")
        if supersedes["format_version"] != format_version:
            raise validation("A release can only supersede one of its own format "
                             "version.", code="SUPERSEDE_FORMAT_MISMATCH")
    with store.tx() as conn:
        existing = conn.execute(
            "SELECT * FROM verifier_releases WHERE verifier_version=? AND "
            "format_version=? AND artefact_digest=?",
            (verifier_version, format_version, artefact_digest)).fetchone()
        if existing:
            return public_release(dict(existing)) | {"duplicate": True}
        clash = conn.execute(
            "SELECT id FROM verifier_releases WHERE verifier_version=? AND "
            "format_version=? AND status='supported'",
            (verifier_version, format_version)).fetchone()
        if clash and artefact_digest:
            raise validation("This verifier version is already published with a "
                             "different checksum pin.", code="RELEASE_VERSION_CONFLICT")
        release_id = new_id("VRL")
        conn.execute(
            "INSERT INTO verifier_releases(id, verifier_version, format_version,"
            " profiles_json, spec_ref, release_ref, artefact_digest, published_at,"
            " published_by_person, published_by_org, supersedes_id, note)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (release_id, verifier_version.strip(), format_version,
             json.dumps(wanted), spec_ref or "", release_ref.strip(),
             artefact_digest or "", now_iso(), actor.person_id,
             actor.acting_org_id, supersedes_id, note or ""))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="VERIFIER_RELEASE_PUBLISHED",
                           entity_type="verifier_release", entity_id=release_id,
                           payload={"verifier_version": verifier_version,
                                    "format_version": format_version,
                                    "artefact_digest": artefact_digest or "",
                                    "supersedes_id": supersedes_id})
    return public_release(_release_row(store, release_id))


def list_releases(store: Store, actor: Actor, *, format_version=None,
                  status=None) -> list:
    auth.check_action(store, actor, "export_verify")
    sql = "SELECT * FROM verifier_releases WHERE 1=1"
    params: list = []
    if format_version:
        sql += " AND format_version=?"
        params.append(format_version)
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY published_at DESC, id"
    return [public_release(dict(r)) for r in store.q(sql, tuple(params))]


def get_release(store: Store, actor: Actor, release_id) -> dict:
    auth.check_action(store, actor, "export_verify")
    release = public_release(_release_row(store, release_id))
    release["kits"] = [public_kit(store, dict(r)) for r in store.q(
        "SELECT * FROM verifier_kits WHERE release_id=? ORDER BY created_at",
        (release_id,))]
    return release


def retire_release(store: Store, actor: Actor, release_id, *,
                   attestation_ref="", preserved_package_ids=None,
                   trust_policy=None) -> dict:
    """Retire a verifier only after a successor has been tested against the
    preserved original (PRD 16, version support)."""
    auth.check_action(store, actor, "verifier_admin")
    release = _release_row(store, release_id)
    if release["status"] == "retired":
        raise validation("This verifier release is already retired.",
                         code="RELEASE_ALREADY_RETIRED")
    if not isinstance(attestation_ref, str) or not attestation_ref.strip():
        raise missing_basis("attestation_ref", "Records officer")
    successor = store.q1(
        "SELECT * FROM verifier_releases WHERE format_version=? AND status='supported'"
        " AND id<>? ORDER BY published_at DESC, id LIMIT 1",
        (release["format_version"], release_id))
    if not successor:
        raise validation(
            "A supported successor covering this format version is required before "
            "the verifier is retired.", code="NO_SUPPORTED_SUCCESSOR")
    ids = preserved_package_ids if isinstance(preserved_package_ids, list) else []
    if not ids:
        raise missing_basis("preserved_package_ids", "Records officer")
    tested = []
    for package_id in ids:
        package = export_package.get_package(store, actor, package_id)
        auth.accessible_project_or_404(store, actor, package["project_id"])
        files = export_package.load_files(store, package_id)
        result = verifier.verify_files(files, trust_policy=trust_policy)
        if result["outcome"] not in _PRESERVED_OK:
            raise validation(
                "The preserved original cannot be verified under the successor "
                "verifier; retirement is refused.",
                code="PRESERVED_ORIGINAL_UNVERIFIABLE",
                package_id=package_id, outcome=result["outcome"],
                reasons=[r["code"] for r in result["reasons"]])
        tested.append({"package_id": package_id, "outcome": result["outcome"],
                       "successor_release_id": successor["id"],
                       "successor_version": successor["verifier_version"]})
    with store.tx() as conn:
        conn.execute("UPDATE verifier_releases SET status='retired', retired_at=?,"
                     " attestation_ref=? WHERE id=?",
                     (now_iso(), attestation_ref.strip(), release_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="VERIFIER_RELEASE_RETIRED",
                           entity_type="verifier_release", entity_id=release_id,
                           payload={"attestation_ref": attestation_ref,
                                    "successor_release_id": successor["id"],
                                    "preserved": tested})
    retired = public_release(_release_row(store, release_id))
    retired["preserved_tests"] = tested
    return retired


# ------------------------------------------------------------- fixtures
def _files_package_digest(files: dict) -> str:
    listing = [{"path": p, "digest": sha256_hex(files[p])} for p in sorted(files)]
    return sha256_hex(canonical_json(listing))


def register_fixture(store: Store, actor: Actor, *, format_version, profile,
                     origin, producer_ref, expected_outcome,
                     expected_reasons=None, package_id=None, files=None,
                     operation=None, note="") -> dict:
    """Record a deliberately failed (or example) fixture.

    When a package is supplied the verifier is run and the *actual* outcome
    is stored next to the expectation: a fixture whose declared expectation
    does not match its behaviour is refused, because a handover kit that
    documents the wrong failure is worse than no kit.
    """
    auth.check_action(store, actor, "verifier_admin")
    supported = verifier.SUPPORTED_FORMATS.get(format_version)
    if not supported:
        raise validation("Unsupported archive format version.",
                         code="FORMAT_NOT_SUPPORTED")
    if profile not in supported:
        raise validation("The profile is not supported for this format version.",
                         code="PROFILE_NOT_SUPPORTED")
    if origin not in FIXTURE_ORIGINS:
        raise validation("origin must be INDEPENDENT or SELF.",
                         code="INVALID_FIXTURE_ORIGIN")
    if not isinstance(producer_ref, str) or not producer_ref.strip():
        raise missing_basis("producer_ref", "Independent records reviewer")
    if expected_outcome not in verifier.OUTCOMES:
        raise validation("expected_outcome must be a documented outcome.",
                         code="INVALID_EXPECTED_OUTCOME",
                         outcomes=list(verifier.OUTCOMES))
    expected = [str(code) for code in (expected_reasons or [])]
    content_digest = ""
    package_digest = ""
    actual_outcome = ""
    actual_reasons: list[str] = []
    if package_id:
        package = export_package.get_package(store, actor, package_id)
        auth.accessible_project_or_404(store, actor, package["project_id"])
        if package["profile"] != profile:
            raise validation("The package profile does not match the fixture "
                             "profile.", code="FIXTURE_PROFILE_MISMATCH")
        files = export_package.load_files(store, package_id)
        content_digest = package["content_digest"]
    if operation:
        if operation not in set(FAILED_CASES.values()) | {"none"}:
            raise validation("A fixture operation must be one of the documented "
                             "cases.", code="FIXTURE_OPERATION_UNKNOWN",
                             operations=sorted(set(FAILED_CASES.values())))
        if files is None:
            raise missing_basis("package_id", "Records officer")
        files = apply_failure(files, operation)
    if files is not None:
        result = verifier.verify_files(files)
        actual_outcome = result["outcome"]
        actual_reasons = sorted({r["code"] for r in result["reasons"]})
        package_digest = _files_package_digest(files)
        if actual_outcome != expected_outcome:
            raise validation(
                "The fixture does not behave as declared.",
                code="FIXTURE_EXPECTATION_MISMATCH",
                expected_outcome=expected_outcome, actual_outcome=actual_outcome)
        missing = [code for code in expected if code not in actual_reasons]
        if missing:
            raise validation(
                "The fixture does not report the declared reasons.",
                code="FIXTURE_EXPECTATION_MISMATCH", missing_reasons=missing,
                actual_reasons=actual_reasons)
    if not content_digest:
        content_digest = package_digest or sha256_hex(canonical_json(
            {"format_version": format_version, "profile": profile,
             "origin": origin, "producer_ref": producer_ref,
             "expected_outcome": expected_outcome, "expected": expected}))
    with store.tx() as conn:
        existing = conn.execute(
            "SELECT * FROM archive_fixtures WHERE format_version=? AND profile=? "
            "AND content_digest=? AND expected_outcome=?",
            (format_version, profile, content_digest, expected_outcome)).fetchone()
        if existing:
            return public_fixture(dict(existing)) | {"duplicate": True}
        fixture_id = new_id("FXF")
        conn.execute(
            "INSERT INTO archive_fixtures(id, format_version, profile, origin,"
            " producer_ref, package_id, content_digest, package_digest,"
            " expected_outcome, expected_reasons_json, actual_outcome,"
            " actual_reasons_json, note, recorded_at, recorded_by_person)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fixture_id, format_version, profile, origin, producer_ref.strip(),
             package_id, content_digest, package_digest, expected_outcome,
             json.dumps(expected), actual_outcome, json.dumps(actual_reasons),
             note or "", now_iso(), actor.person_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="ARCHIVE_FIXTURE_REGISTERED",
                           entity_type="archive_fixture", entity_id=fixture_id,
                           payload={"format_version": format_version,
                                    "profile": profile, "origin": origin,
                                    "expected_outcome": expected_outcome})
    return public_fixture(dict(store.q1(
        "SELECT * FROM archive_fixtures WHERE id=?", (fixture_id,))))


def list_fixtures(store: Store, actor: Actor, *, format_version=None,
                  profile=None) -> list:
    auth.check_action(store, actor, "export_verify")
    sql = "SELECT * FROM archive_fixtures WHERE 1=1"
    params: list = []
    if format_version:
        sql += " AND format_version=?"
        params.append(format_version)
    if profile:
        sql += " AND profile=?"
        params.append(profile)
    sql += " ORDER BY recorded_at, id"
    return [public_fixture(dict(r)) for r in store.q(sql, tuple(params))]


def compatibility_report(store: Store, actor: Actor) -> dict:
    """Per supported format version: releases, fixtures and the gaps.

    "Independently produced" is an attested origin, not something this
    application can prove; the report says which claim is relied on.
    """
    auth.check_action(store, actor, "export_verify")
    rows = [dict(r) for r in store.q("SELECT * FROM archive_fixtures")]
    releases = [dict(r) for r in store.q("SELECT * FROM verifier_releases")]
    formats = []
    for format_version, profiles in sorted(verifier.SUPPORTED_FORMATS.items()):
        entries = []
        for profile in profiles:
            fixtures = [r for r in rows
                        if r["format_version"] == format_version
                        and r["profile"] == profile]
            independent = [r for r in fixtures if r["origin"] == "INDEPENDENT"]
            gaps = []
            if not independent:
                gaps.append("NO_INDEPENDENT_FIXTURE")
            outcomes = {r["expected_outcome"] for r in fixtures}
            for outcome in FAILED_CASES:
                if outcome not in outcomes:
                    gaps.append(f"NO_FIXTURE_FOR_{outcome}")
            entries.append({
                "profile": profile,
                "fixtures": len(fixtures),
                "independent_fixtures": len(independent),
                "outcomes": sorted(outcomes),
                "gaps": gaps,
                "covered": not gaps,
            })
        supported = [r for r in releases
                     if r["format_version"] == format_version
                     and r["status"] == "supported"]
        formats.append({
            "format_version": format_version,
            "supported_releases": len(supported),
            "latest_release_id": (sorted(supported,
                                         key=lambda r: r["published_at"])[-1]["id"]
                                  if supported else None),
            "profiles": entries,
            "covered": all(e["covered"] for e in entries) and bool(supported),
            "gaps": sorted({gap for e in entries for gap in e["gaps"]}),
        })
        if not formats[-1]["supported_releases"]:
            formats[-1]["gaps"] = sorted(set(formats[-1]["gaps"])
                                         | {"NO_SUPPORTED_RELEASE"})
            formats[-1]["covered"] = False
    return {"kit_format": KIT_FORMAT, "verifier_version": verifier.VERIFIER_VERSION,
            "formats": formats}


# -------------------------------------------------- retention coverage
def coverage(store: Store, actor: Actor, project_id) -> dict:
    """Is a verifier kept for every profile through the longest binding
    retention period of this project? (PRD 16, version support.)"""
    auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "export_verify", project_id=project_id)
    longest = None
    unbounded = False
    for batch in store.q("SELECT id FROM batches WHERE project_id=? ORDER BY id",
                         (project_id,)):
        try:
            state = retention.obligations(store, actor, batch_id=batch["id"])
        except ApiError:
            continue
        for row in state["obligations"]:
            if state["preservation_holds"] and row["status"] == "HELD":
                unbounded = True
            due = row.get("due_at")
            if due and (longest is None or due > longest):
                longest = due
    releases = [dict(r) for r in store.q(
        "SELECT * FROM verifier_releases WHERE status='supported'"
        " ORDER BY published_at")]
    formats = []
    for format_version, profiles in sorted(verifier.SUPPORTED_FORMATS.items()):
        supported = [r for r in releases if r["format_version"] == format_version]
        for profile in profiles:
            declared = [r for r in supported
                        if profile in json.loads(r["profiles_json"] or "[]")]
            formats.append({
                "format_version": format_version, "profile": profile,
                "verifier_retained": bool(declared),
                "release_ids": [r["id"] for r in declared],
                "latest_version": (declared[-1]["verifier_version"]
                                   if declared else None),
                "longest_binding_due_at": longest,
                "unbounded_binding": unbounded,
                "covers_binding_period": bool(declared),
                "retention_extends_indefinitely": unbounded,
                "note": ("A supported release exists for this profile."
                         if declared else
                         "No supported verifier release covers this profile; the "
                         "archive could not be checked after the vendor leaves."),
            })
    return {"project_id": project_id, "verifier_version": verifier.VERIFIER_VERSION,
            "longest_binding_due_at": longest,
            "unbounded_binding": unbounded, "profiles": formats,
            "covered": all(p["covers_binding_period"] for p in formats)}


# -------------------------------------------------------------- fixtures IO
def _repack(files: dict, path: str, data: bytes | None) -> dict:
    """Rewrite a packaging file coherently (packaging digests are outside the
    signed content digest), or drop both the file and its inventory entry."""
    import hashlib
    out = dict(files)
    index = json.loads(out["index.json"].decode("utf-8"))
    if data is None:
        out.pop(path, None)
        index["entries"] = [e for e in index.get("entries", [])
                            if e.get("path") != path]
    else:
        out[path] = data
        for entry in index.get("entries", []):
            if entry.get("path") == path:
                entry["digest"] = hashlib.sha256(data).hexdigest()
                entry["length"] = len(data)
    out["index.json"] = json.dumps(index, sort_keys=True, indent=2).encode("utf-8")
    return out


def _first_object(files: dict) -> str | None:
    for path in sorted(files):
        if path.startswith("objects/"):
            return path
    return None


def apply_failure(files: dict, operation: str) -> dict:
    """Produce a deliberately failed copy of a package for the given A08 case."""
    if operation == "flip_byte":
        path = _first_object(files)
        if path is None:
            raise validation("The example package holds no object to alter.",
                             code="FIXTURE_SOURCE_UNSUITABLE")
        data = files[path]
        out = dict(files)
        out[path] = (data[:-1] + bytes([(data[-1] + 1) % 256])) if data else b"X"
        return out
    if operation == "remove_attachment":
        path = _first_object(files)
        if path is None:
            raise validation("The example package holds no attachment to remove.",
                             code="FIXTURE_SOURCE_UNSUITABLE")
        # The inventory still lists the attachment: that is exactly what a
        # recipient sees when a copy loses a file in transit — an intact
        # index and an absent original, not a forged one.
        out = dict(files)
        out.pop(path)
        return out
    if operation == "omit_timestamp_chain":
        timestamp = json.loads(files["proof/timestamps.json"].decode("utf-8"))
        timestamp["chain"] = []
        return _repack(files, "proof/timestamps.json",
                       json.dumps(timestamp, sort_keys=True, indent=2).encode("utf-8"))
    if operation == "older_snapshot":
        events = json.loads(files["events/events.json"].decode("utf-8"))
        index = json.loads(files["index.json"].decode("utf-8"))
        # The caller supplies a newer witnessed checkpoint; nothing in the
        # bytes changes, so the archive stays intact and only freshness moves.
        return {"files": files,
                "witnessed_checkpoint": {"seq": int(index.get("cutoff_seq") or 0) + 1,
                                         "digest": "0" * 64}}
    raise validation("Unknown fixture operation.", code="FIXTURE_OPERATION_UNKNOWN")


# --------------------------------------------------------------- the kit
SPEC_TEMPLATE = """# Batch Passport — offline verification specification ({verifier_version})

This specification is published with the archive format `{format_version}`.
Verification is a bounded technical claim about the supplied records; the
applicable law and forum govern admissibility and weight.

## What is in this kit

| Path | Purpose |
| --- | --- |
| `SPEC.md` | This document. |
| `checksums.json` | SHA-256 of every other file in the kit, plus the kit digest. The release pin in the vendor records must equal that digest. |
| `verifier/` | The pinned verifier sources (`bp-verify`). Standard library only; nothing else is required. |
| `run_verify.py` | Entry point: verifies a directory or runs this kit's self-check. |
| `example/` | A signed example bundle and the sample trust policy that verifies it. |
| `fixtures/` | Deliberately failed copies, each with the outcome and reason it must produce. |

## Procedure

1. `python3 run_verify.py --self-check` — confirms the checksums and that
   every fixture fails for its documented reason.
2. Extract the package to be examined and run
   `python3 run_verify.py <directory> --policy <trust-policy.json>`.
3. Compare separate verdicts for individual files, signer identity, time
   evidence, history completeness, freshness and scope.

Trust is resolved from the policy at the **stated signing instant**, not
against the newest key. A key that appears only inside the archive cannot
establish trust, and a policy entry that was not valid when the package was
signed yields an explicit unknown.

## Outcomes

`VERIFIED_WITHIN_SCOPE`, `LIMITED_BY_SCOPE`, `INCOMPLETE`,
`FAILED_INTEGRITY`, `INDETERMINATE_TRUST`, `HISTORICAL_ONLY`, `INVALID`.
An intact but outdated export cannot indicate current authority.

## Network

Verification must be performed with the network disabled, from an account
that holds no vendor access. The sample trust policy in `example/` is for
the example bundle only; a real trust policy is delivered through an
independent administrative channel.
"""

RUN_VERIFY = '''#!/usr/bin/env python3
"""Pinned Batch Passport verifier entry point (offline, standard library only)."""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from verifier import verify as core          # noqa: E402


def load_tree(path, skip_prefixes=("checksums.json",)):
    """Read a package tree; kit-only files in the same directory are skipped."""
    files = {}
    for root, _dirs, names in os.walk(path):
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, path).replace(os.sep, "/")
            if any(rel == p or rel.startswith(p + "/") for p in skip_prefixes):
                continue
            with open(full, "rb") as handle:
                files[rel] = handle.read()
    return files


def apply_operation(files, operation):
    """Reproduce a deliberately failed fixture from the example bundle."""
    def repack(files, target, data):
        out = dict(files)
        index = json.loads(out["index.json"].decode("utf-8"))
        if data is None:
            out.pop(target, None)
            index["entries"] = [e for e in index.get("entries", [])
                                if e.get("path") != target]
        else:
            out[target] = data
            for entry in index.get("entries", []):
                if entry.get("path") == target:
                    entry["digest"] = hashlib.sha256(data).hexdigest()
                    entry["length"] = len(data)
        out["index.json"] = json.dumps(index, sort_keys=True, indent=2).encode("utf-8")
        return out

    obj = next((p for p in sorted(files) if p.startswith("objects/")), None)
    if operation == "none":
        # The archive is unchanged; the case is that the trust policy is
        # withheld, so only the trust verdict may move.
        return files, None
    if operation == "flip_byte":
        data = files[obj]
        out = dict(files)
        out[obj] = (data[:-1] + bytes([(data[-1] + 1) % 256])) if data else b"X"
        return out, None
    if operation == "remove_attachment":
        # The inventory still lists the attachment: an intact index with an
        # absent original is "incomplete", not "forged".
        out = dict(files)
        out.pop(obj, None)
        return out, None
    if operation == "omit_timestamp_chain":
        stamp = json.loads(files["proof/timestamps.json"].decode("utf-8"))
        stamp["chain"] = []
        return repack(files, "proof/timestamps.json",
                      json.dumps(stamp, sort_keys=True, indent=2).encode("utf-8")), None
    if operation == "older_snapshot":
        index = json.loads(files["index.json"].decode("utf-8"))
        return files, {"seq": int(index.get("cutoff_seq") or 0) + 1,
                       "digest": "0" * 64}
    raise SystemExit("unknown fixture operation: " + operation)


def self_check(root):
    with open(os.path.join(root, "checksums.json"), "rb") as handle:
        checks = json.loads(handle.read().decode("utf-8"))
    failures = []
    for item in checks["files"]:
        path = os.path.join(root, *item["path"].split("/"))
        if not os.path.exists(path):
            failures.append({"path": item["path"], "problem": "missing"})
            continue
        with open(path, "rb") as handle:
            data = handle.read()
        if hashlib.sha256(data).hexdigest() != item["digest"]:
            failures.append({"path": item["path"], "problem": "checksum"})
    base = load_tree(os.path.join(root, "example", "package"))
    with open(os.path.join(root, "example", "trust-policy.json"), "rb") as handle:
        policy = json.loads(handle.read().decode("utf-8"))
    with open(os.path.join(root, "example", "expected.json"), "rb") as handle:
        expected = json.loads(handle.read().decode("utf-8"))
    result = core.verify_files(base, trust_policy=policy)
    checks_out = [{"case": "example", "expected": expected["outcome"],
                   "actual": result["outcome"],
                   "ok": result["outcome"] == expected["outcome"]}]
    fixtures_root = os.path.join(root, "fixtures")
    if os.path.isdir(fixtures_root):
        for name in sorted(os.listdir(fixtures_root)):
            with open(os.path.join(fixtures_root, name, "expected.json"), "rb") as h:
                fixture = json.loads(h.read().decode("utf-8"))
            files, checkpoint = apply_operation(base, fixture["operation"])
            outcome = core.verify_files(
                files,
                trust_policy=(None if fixture.get("drop_policy") else policy),
                witnessed_checkpoint=checkpoint)["outcome"]
            checks_out.append({"case": name, "expected": fixture["outcome"],
                               "actual": outcome,
                               "ok": outcome == fixture["outcome"]})
    ok = not failures and all(c["ok"] for c in checks_out)
    print(json.dumps({"ok": ok, "checksums": failures, "checks": checks_out},
                     indent=2, sort_keys=True))
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="?", help="extracted package directory")
    parser.add_argument("--policy", help="trust policy JSON (administrative channel)")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--witnessed-checkpoint")
    args = parser.parse_args(argv)
    if args.self_check:
        return self_check(HERE)
    if not args.package:
        print("a package directory or --self-check is required", file=sys.stderr)
        return 64
    policy = None
    if args.policy:
        with open(args.policy, "rb") as handle:
            policy = json.loads(handle.read().decode("utf-8"))
    checkpoint = None
    if args.witnessed_checkpoint:
        with open(args.witnessed_checkpoint, "rb") as handle:
            checkpoint = json.loads(handle.read().decode("utf-8"))
    result = core.verify_directory(args.package, trust_policy=policy,
                                   witnessed_checkpoint=checkpoint)
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0 if result["outcome"] == "VERIFIED_WITHIN_SCOPE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _verifier_source(name: str) -> bytes:
    """Read one pinned verifier source file from this checkout."""
    base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(base, name), "rb") as handle:
        return handle.read()


def _checksums(files: dict) -> bytes:
    listing = [{"path": path, "length": len(data), "digest": sha256_hex(data)}
               for path, data in sorted(files.items())]
    digest = sha256_hex(canonical_json(listing))
    return json.dumps({"kit_format": KIT_FORMAT, "checksums_digest": digest,
                       "files": listing}, sort_keys=True, indent=2).encode("utf-8")


def _fixture_plan(store: Store, example: dict, format_version: str,
                  profile: str) -> list[dict]:
    """Plan the fixture directories from the registered fixtures."""
    plan = []
    rows = [dict(r) for r in store.q(
        "SELECT * FROM archive_fixtures WHERE format_version=? AND profile=?"
        " ORDER BY recorded_at, id", (format_version, profile))]
    by_outcome = {}
    for row in rows:
        by_outcome.setdefault(row["expected_outcome"], row)
    for outcome, operation in {**FAILED_CASES, **EXTRA_CASES}.items():
        if outcome in by_outcome:
            row = by_outcome[outcome]
            plan.append({"name": outcome.lower(), "operation": operation,
                         "outcome": outcome,
                         "expected_reasons": json.loads(row["expected_reasons_json"]),
                         "origin": row["origin"], "fixture_id": row["id"]})
    # A trust-substitution case needs no package change: the documented policy
    # is withheld, which is exactly "a root supplied only by the archive".
    plan.append({"name": "substituted_trust_source", "operation": "none",
                 "outcome": "INDETERMINATE_TRUST", "drop_policy": True,
                 "expected_reasons": ["SIGNER_ROOT_NOT_TRUSTED"],
                 "origin": "KIT", "fixture_id": None})
    return plan


def publish_kit(store: Store, actor: Actor, *, release_id, project_id=None,
                package_id=None) -> dict:
    """Build and store the handover kit; pin the release on first publication."""
    auth.check_action(store, actor, "verifier_admin")
    release = _release_row(store, release_id)
    if release["status"] != "supported":
        raise validation("A retired release cannot publish a kit.",
                         code="RELEASE_RETIRED")
    report = compatibility_report(store, actor)
    entry = next((f for f in report["formats"]
                  if f["format_version"] == release["format_version"]), None)
    profiles = json.loads(release["profiles_json"] or "[]")
    if entry is None:
        raise validation("The release format is not reported as supported.",
                         code="KIT_NOT_PUBLISHABLE", gaps=["FORMAT_NOT_REPORTED"])
    if not entry["supported_releases"]:
        raise validation("Publish the release before the kit.",
                         code="KIT_NOT_PUBLISHABLE", gaps=["NO_SUPPORTED_RELEASE"])
    # A release declares the profiles it covers; the kit must demonstrate a
    # fixture for each of those, not for profiles it never claimed.
    declared = [p for p in entry["profiles"] if p["profile"] in profiles]
    gaps = sorted({gap for p in declared for gap in p["gaps"]})
    if gaps or not declared:
        raise validation(
            "The handover kit cannot be published while compatibility gaps "
            "remain.", code="KIT_NOT_PUBLISHABLE",
            gaps=gaps or ["PROFILE_NOT_REPORTED"])
    profile = profiles[0]
    chosen = None
    if package_id:
        chosen = export_package.get_package(store, actor, package_id)
    else:
        sql = "SELECT id FROM export_packages WHERE profile=?"
        params: list = [profile]
        if project_id:
            sql += " AND project_id=?"
            params.append(project_id)
        sql += " ORDER BY created_at DESC, id DESC"
        row = store.q1(sql, tuple(params))
        chosen = export_package.get_package(store, actor, row["id"]) if row else None
    if chosen is None:
        raise missing_basis("package_id", "Records officer")
    if chosen["profile"] != profile:
        raise validation("The example package profile does not match the release.",
                         code="KIT_EXAMPLE_PROFILE_MISMATCH")
    if project_id and chosen["project_id"] != project_id:
        raise validation("The example package is not in this project.",
                         code="KIT_EXAMPLE_PROJECT_MISMATCH")
    example_files = export_package.load_files(store, chosen["id"])
    policy = export_package.trust_policy(
        store, [chosen["signer_key_id"], _tsa_key_id(store, chosen["id"])])
    example_result = verifier.verify_files(
        example_files, trust_policy=policy,
        witnessed_checkpoint=_checkpoint(example_files))
    if example_result["outcome"] not in _PRESERVED_OK:
        raise validation("The example bundle does not verify with the kit policy.",
                         code="KIT_EXAMPLE_UNVERIFIABLE",
                         outcome=example_result["outcome"])

    files: dict[str, bytes] = {}
    spec = SPEC_TEMPLATE.format(verifier_version=release["verifier_version"],
                                format_version=release["format_version"])
    files["SPEC.md"] = spec.encode("utf-8")
    files["RUN.md"] = _run_notes().encode("utf-8")
    files["run_verify.py"] = RUN_VERIFY.encode("utf-8")
    # The pinned sources are shipped byte-for-byte: `verifier/` is a real
    # package holding the verifier and the two modules it imports, so the
    # checksum pin covers exactly the code that runs offline.
    files["verifier/__init__.py"] = _verifier_source("__init__.py")
    files["verifier/verify.py"] = _verifier_source("verify.py")
    files["verifier/util.py"] = _verifier_source("util.py")
    files["verifier/errors.py"] = _verifier_source("errors.py")
    files["example/trust-policy.json"] = json.dumps(
        policy, sort_keys=True, indent=2).encode("utf-8")
    files["example/expected.json"] = json.dumps(
        {"outcome": example_result["outcome"],
         "content_digest": chosen["content_digest"],
         "cutoff_seq": chosen["as_of_seq"],
         "note": "Sample bundle supplied with the kit; not a case record."},
        sort_keys=True, indent=2).encode("utf-8")
    for path, data in example_files.items():
        files[f"example/package/{path}"] = data
    for fixture in _fixture_plan(store, chosen, release["format_version"], profile):
        files[f"fixtures/{fixture['name']}/expected.json"] = json.dumps(
            fixture, sort_keys=True, indent=2).encode("utf-8")
    checksums = _checksums(files)
    kit_digest = json.loads(checksums.decode("utf-8"))["checksums_digest"]
    files["checksums.json"] = checksums
    check = self_check(files)

    with store.tx() as conn:
        if release["artefact_digest"] and release["artefact_digest"] != kit_digest:
            raise validation(
                "The release is pinned to different kit bytes; a pin cannot be "
                "re-pointed.", code="RELEASE_PIN_CONFLICT",
                pinned=release["artefact_digest"], computed=kit_digest)
        if not release["artefact_digest"]:
            conn.execute("UPDATE verifier_releases SET artefact_digest=?, pinned_at=?"
                         " WHERE id=?", (kit_digest, now_iso(), release_id))
        kit_id = new_id("VKT")
        conn.execute(
            "INSERT INTO verifier_kits(id, release_id, project_id, package_id,"
            " checksums_digest, file_count, self_check_json, created_at,"
            " created_by_person, created_by_org) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (kit_id, release_id, project_id or chosen["project_id"], chosen["id"],
             kit_digest, len(files), json.dumps(check), now_iso(),
             actor.person_id, actor.acting_org_id))
        for path, data in sorted(files.items()):
            conn.execute(
                "INSERT INTO verifier_kit_files(kit_id, path, digest, length, content)"
                " VALUES(?,?,?,?,?)",
                (kit_id, path, sha256_hex(data), len(data), data))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id or chosen["project_id"],
                           actor_person_id=actor.person_id,
                           action="VERIFIER_KIT_PUBLISHED",
                           entity_type="verifier_kit", entity_id=kit_id,
                           payload={"release_id": release_id,
                                    "checksums_digest": kit_digest,
                                    "self_check_ok": check["ok"]})
    kit = public_kit(store, _kit_row(store, kit_id))
    kit["release"] = public_release(_release_row(store, release_id))
    return kit


def _tsa_key_id(store: Store, package_id) -> str:
    return store.q1("SELECT tsa_key_id FROM archive_timestamps WHERE package_id=?",
                    (package_id,))["tsa_key_id"]


def _checkpoint(files: dict) -> dict:
    events = json.loads(files["events/events.json"].decode("utf-8"))
    return {"seq": events["journal_head_seq"],
            "digest": events["journal_head_digest"]}


def _run_notes() -> str:
    return """# Running this kit offline

1. `python3 run_verify.py --self-check` — checksums plus every fixture.
2. Extract the package and run `python3 run_verify.py <dir> --policy <policy.json>`.

The trust policy must come from an independent administrative channel. The
policy in `example/` covers the sample bundle only. Run with the network
disabled and from an account without vendor access; nothing here contacts a
network service or executes packaged content.
"""


def load_kit_files(store: Store, kit_id) -> dict:
    rows = store.q("SELECT path, content FROM verifier_kit_files WHERE kit_id=?"
                   " ORDER BY path", (kit_id,))
    return {r["path"]: r["content"] for r in rows}


def get_kit(store: Store, actor: Actor, kit_id) -> dict:
    auth.check_action(store, actor, "export_verify")
    kit = public_kit(store, _kit_row(store, kit_id))
    kit["release"] = public_release(_release_row(store, kit["release_id"]))
    return kit


def list_kits(store: Store, actor: Actor, *, release_id=None) -> list:
    auth.check_action(store, actor, "export_verify")
    sql = "SELECT * FROM verifier_kits"
    params: tuple = ()
    if release_id:
        sql += " WHERE release_id=?"
        params = (release_id,)
    sql += " ORDER BY created_at DESC, id"
    return [public_kit(store, dict(r)) for r in store.q(sql, params)]


def bundle_b64(files: dict) -> dict:
    import base64
    return {path: base64.b64encode(data).decode("ascii")
            for path, data in sorted(files.items())}


# ------------------------------------------------------------- self-check
def self_check(files: dict) -> dict:
    """Re-run the kit's own claims in memory: checksums, example, fixtures."""
    problems: list[dict] = []
    checks: list[dict] = []
    raw = files.get("checksums.json")
    if raw is None:
        return {"ok": False, "problems": [{"path": "checksums.json",
                                           "problem": "missing"}], "checks": []}
    try:
        declared = json.loads(raw.decode("utf-8"))
    except Exception:
        return {"ok": False, "problems": [{"path": "checksums.json",
                                           "problem": "unparseable"}], "checks": []}
    for item in declared.get("files") or []:
        data = files.get(item.get("path"))
        if data is None:
            problems.append({"path": item.get("path"), "problem": "missing"})
        elif sha256_hex(data) != item.get("digest") or len(data) != item.get("length"):
            problems.append({"path": item.get("path"), "problem": "checksum"})
    recomputed = json.loads(_checksums(
        {p: d for p, d in files.items() if p != "checksums.json"}
    ).decode("utf-8"))["checksums_digest"]
    if recomputed != declared.get("checksums_digest"):
        problems.append({"path": "checksums.json", "problem": "kit_digest"})
    policy = None
    if files.get("example/trust-policy.json"):
        policy = json.loads(files["example/trust-policy.json"].decode("utf-8"))
    base = {path[len("example/package/"):]: data for path, data in files.items()
            if path.startswith("example/package/")}
    if not base:
        problems.append({"path": "example/package", "problem": "missing"})
    else:
        expected = json.loads(files["example/expected.json"].decode("utf-8"))
        result = verifier.verify_files(base, trust_policy=policy,
                                       witnessed_checkpoint=_checkpoint(base))
        checks.append({"case": "example", "expected": expected["outcome"],
                       "actual": result["outcome"],
                       "ok": result["outcome"] == expected["outcome"]})
    for path in sorted(files):
        if not path.startswith("fixtures/") or not path.endswith("/expected.json"):
            continue
        fixture = json.loads(files[path].decode("utf-8"))
        try:
            outcome = _fixture_outcome(base, policy, fixture)
        except ApiError as exc:
            problems.append({"path": path, "problem": exc.code})
            continue
        checks.append({"case": fixture.get("name"), "expected": fixture.get("outcome"),
                       "actual": outcome, "ok": outcome == fixture.get("outcome")})
    return {"ok": not problems and all(c["ok"] for c in checks),
            "problems": problems, "checks": checks}


def _fixture_outcome(base: dict, policy, fixture: dict) -> str:
    operation = fixture.get("operation")
    if operation == "none":
        return verifier.verify_files(base, trust_policy=None)["outcome"]
    produced = apply_failure(base, operation)
    if isinstance(produced, dict) and "files" in produced:
        return verifier.verify_files(produced["files"], trust_policy=policy,
                                     witnessed_checkpoint=produced[
                                         "witnessed_checkpoint"])["outcome"]
    return verifier.verify_files(produced, trust_policy=policy)["outcome"]
