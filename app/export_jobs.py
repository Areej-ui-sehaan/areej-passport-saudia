"""PRD 17 export contract: a request returns a job, assembly and download
recheck entitlement (PR-24 surface, PR-25 amendment).

The synchronous ``POST /v1/projects/{id}/exports`` builds a package inside a
single request.  PRD §17 asks for something slightly different:

> ``POST /cases/{id}/exports`` — cutoff, purpose and permitted audience.
> 202 job ID. Recheck entitlement at assembly and download.

That contract exists because entitlement is time-dependent.  A person may be
entitled when they ask and no longer entitled when the archive is assembled,
or when somebody finally downloads it — the pilot's own revocation tests do
exactly that.  A single synchronous call cannot distinguish those moments, so
it cannot tell a reviewer *which* check failed.

A job therefore records:

* the requested cutoff, **frozen at request time** (so a later assembly
  builds what was asked for, not whatever the journal head is by then),
* the purpose and the permitted audience,
* who requested it and from which organisation,
* each of the two entitlement rechecks (assembly and download) as audit
  events, with the package identity that was produced, and
* the download count, so repeated downloads are visible rather than
  indistinguishable.

Entitlement lapses are reported as ``403 ENTITLEMENT_LAPSED`` (with the
original check's code) rather than as a generic denial, and an organisation
outside the recorded audience is ``403 AUDIENCE_EXCLUDED``.
"""
from __future__ import annotations

import json

from . import auth, export_package, projects, verify as verifier
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso

#: Closed purpose list (PRD 17: "purpose").  ``INTERNAL_REVIEW`` is the
#: default used by the synchronous export alias.
PURPOSES = {"INTERNAL_REVIEW", "DISPUTE", "AUDIT", "DISCLOSURE_REQUEST",
            "EXIT", "COURT_ORDER"}
JOB_PROFILES = {"FULL"}
STATUSES = ("queued", "assembling", "assembled", "downloaded", "failed")


def _job_row(store: Store, job_id) -> dict:
    row = store.q1("SELECT * FROM export_jobs WHERE id=?", (job_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def public_job(row: dict) -> dict:
    out = dict(row)
    out["audience"] = json.loads(out.pop("audience_json") or "[]")
    return out


def _project_entitlement(store: Store, actor: Actor, project_id) -> None:
    """Project access plus the export action, at the moment of the call."""
    auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "export_build", project_id=project_id)


def _require_entitlement(store: Store, job: dict, actor: Actor, when: str) -> None:
    try:
        _project_entitlement(store, actor, job["project_id"])
    except ApiError as exc:
        raise ApiError(403, "ENTITLEMENT_LAPSED",
                       f"Entitlement is rechecked at {when} and no longer holds.",
                       next_actions=["REQUEST_NEW_GRANT"],
                       checked_at=when, original_code=exc.code,
                       project_id=job["project_id"]) from exc
    audience = json.loads(job["audience_json"] or "[]")
    if audience and actor.acting_org_id not in audience:
        raise ApiError(403, "AUDIENCE_EXCLUDED",
                       f"The acting organisation is not in the audience recorded "
                       f"at request time.", next_actions=["REQUEST_NEW_EXPORT"],
                       checked_at=when, audience=audience)


def _clean_audience(store: Store, actor: Actor, project_id, audience) -> list:
    approved = {p["organisation_id"] for p in projects.party_map(store, project_id)
                if p.get("organisation_id")}
    approved.add(actor.acting_org_id)
    if audience is None:
        return [actor.acting_org_id]
    if not isinstance(audience, list) or not audience:
        raise validation("audience must be a non-empty list of organisations.",
                         code="AUDIENCE_REQUIRED")
    cleaned: list[str] = []
    for item in audience:
        org_id = str(item or "").strip()
        if not org_id:
            raise validation("Each audience entry must name an organisation.")
        if org_id not in approved:
            raise validation(
                "The permitted audience must be drawn from the approved project "
                "parties and the requesting organisation.",
                code="AUDIENCE_NOT_APPROVED", organisation_id=org_id,
                approved=sorted(approved))
        if org_id not in cleaned:
            cleaned.append(org_id)
    return cleaned


def request_export_job(store: Store, actor: Actor, *, project_id, purpose,
                       as_of_seq=None, audience=None, batch_id=None,
                       profile="FULL", note="") -> dict:
    """Record an export request and return the job (PRD 17: 202 + job id)."""
    _project_entitlement(store, actor, project_id)
    if not isinstance(purpose, str) or purpose not in PURPOSES:
        if not purpose:
            raise missing_basis("purpose", "Records officer")
        raise validation("purpose must be one of the documented export purposes.",
                         code="INVALID_EXPORT_PURPOSE", purposes=sorted(PURPOSES))
    if profile not in JOB_PROFILES:
        raise validation("A derivative is produced by the disclosure review, not "
                         "by an export job.", code="JOB_PROFILE_UNSUPPORTED",
                         supported_profiles=sorted(JOB_PROFILES))
    if batch_id:
        row = store.q1("SELECT project_id FROM batches WHERE id=?", (batch_id,))
        if not row or row["project_id"] != project_id:
            raise concealed_not_found()
    members = _clean_audience(store, actor, project_id, audience)
    # Freeze the cutoff now: the job must assemble what was requested even if
    # the journal continues while the job waits.
    cutoff_seq, cutoff_recorded_at = export_package.resolve_cutoff(store, as_of_seq)
    with store.tx() as conn:
        job_id = new_id("EXJ")
        conn.execute(
            "INSERT INTO export_jobs(id, project_id, batch_id, purpose,"
            " audience_json, profile, as_of_seq, cutoff_recorded_at, status, note,"
            " requested_by_person, requested_by_org, requested_at)"
            " VALUES(?,?,?,?,?,?,?,?,'queued',?,?,?,?)",
            (job_id, project_id, batch_id, purpose, json.dumps(members), profile,
             cutoff_seq, cutoff_recorded_at, note or "", actor.person_id,
             actor.acting_org_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="EXPORT_JOB_REQUESTED", entity_type="export_job",
                           entity_id=job_id,
                           payload={"purpose": purpose, "audience": members,
                                    "as_of_seq": cutoff_seq, "profile": profile})
    return public_job(_job_row(store, job_id))


def assemble_export_job(store: Store, actor: Actor, job_id, *,
                        with_build=False) -> dict:
    """Assemble the package for the frozen cutoff, rechecking entitlement."""
    job = _job_row(store, job_id)
    _require_entitlement(store, job, actor, "assembly")
    if job["status"] in ("assembled", "downloaded"):
        return public_job(job) | {"duplicate": True}
    with store.tx() as conn:
        conn.execute("UPDATE export_jobs SET status='assembling', failure_code=''"
                     " WHERE id=?", (job_id,))
    try:
        package = export_package.build_package(
            store, actor, project_id=job["project_id"],
            batch_id=job["batch_id"], as_of_seq=job["as_of_seq"],
            profile=job["profile"])
    except ApiError as exc:
        with store.tx() as conn:
            conn.execute("UPDATE export_jobs SET status='failed', failure_code=?"
                         " WHERE id=?", (exc.code, job_id))
            store.append_event(conn, organisation_id=actor.acting_org_id,
                               project_id=job["project_id"],
                               actor_person_id=actor.person_id,
                               action="EXPORT_JOB_FAILED",
                               entity_type="export_job", entity_id=job_id,
                               payload={"code": exc.code})
        raise
    with store.tx() as conn:
        conn.execute(
            "UPDATE export_jobs SET status='assembled', package_id=?,"
            " content_digest=?, completeness=?, assembled_at=? WHERE id=?",
            (package["package_id"], package["content_digest"],
             package["completeness"], now_iso(), job_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=job["project_id"],
                           actor_person_id=actor.person_id,
                           action="EXPORT_JOB_ASSEMBLED",
                           entity_type="export_job", entity_id=job_id,
                           payload={"package_id": package["package_id"],
                                    "content_digest": package["content_digest"],
                                    "as_of_seq": package["as_of_seq"]})
    assembled = public_job(_job_row(store, job_id))
    assembled["package"] = {k: package[k] for k in
                            ("package_id", "content_digest", "completeness",
                             "claims_original_completeness", "as_of_seq",
                             "profile") if k in package}
    if with_build:
        # Internal use only: the full build result (with bytes) so the one-call
        # export alias can return exactly what it always returned.
        assembled["_package"] = package
    return assembled


def get_export_job(store: Store, actor: Actor, job_id) -> dict:
    job = _job_row(store, job_id)
    _require_entitlement(store, job, actor, "read")
    out = public_job(job)
    if job["package_id"]:
        row = store.q1("SELECT id, content_digest, completeness, profile, as_of_seq"
                       " FROM export_packages WHERE id=?", (job["package_id"],))
        out["package"] = dict(row) if row else None
    return out


def list_export_jobs(store: Store, actor: Actor, project_id) -> list:
    auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "export_verify", project_id=project_id)
    return [public_job(dict(r)) for r in store.q(
        "SELECT * FROM export_jobs WHERE project_id=?"
        " ORDER BY requested_at, rowid",
        (project_id,))]


def download_export_job(store: Store, actor: Actor, job_id) -> dict:
    """Deliver the assembled bundle, rechecking entitlement again (PRD 17)."""
    job = _job_row(store, job_id)
    _require_entitlement(store, job, actor, "download")
    if job["status"] not in ("assembled", "downloaded") or not job["package_id"]:
        raise validation("The export has not been assembled yet.",
                         code="JOB_NOT_ASSEMBLED", job_status=job["status"])
    package = export_package.get_package(store, actor, job["package_id"])
    files = export_package.load_files(store, job["package_id"])
    with store.tx() as conn:
        conn.execute("UPDATE export_jobs SET status='downloaded',"
                     " download_count=download_count+1, last_downloaded_at=?,"
                     " last_downloaded_by=? WHERE id=?",
                     (now_iso(), actor.person_id, job_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=job["project_id"],
                           actor_person_id=actor.person_id,
                           action="EXPORT_JOB_DOWNLOADED", entity_type="export_job",
                           entity_id=job_id,
                           payload={"package_id": job["package_id"],
                                    "content_digest": job["content_digest"]})
    return {
        "job_id": job["id"],
        "package_id": package["id"],
        "content_digest": package["content_digest"],
        "completeness": package["completeness"],
        "claims_original_completeness": package["claims_original_completeness"],
        "as_of_seq": package["as_of_seq"],
        "profile": package["profile"],
        "verifier_version": verifier.VERIFIER_VERSION,
        "files": export_package.bundle_b64(files),
    }


def synchronous_export(store: Store, actor: Actor, *, project_id, purpose=None,
                       as_of_seq=None, audience=None, batch_id=None,
                       profile="FULL", derivative_of_package_id=None,
                       authority_ref="", redaction_categories=None,
                       disclosure_review_id=None) -> dict:
    """The pilot's one-call export: request a job, assemble it, return both.

    A derivative (``profile`` other than FULL, or any derivative parameter) is
    produced directly by the disclosure flow, because it is authorised by a
    recorded review rather than by an audience.
    """
    derivative = profile != "FULL" or derivative_of_package_id or disclosure_review_id
    if derivative:
        package = export_package.build_package(
            store, actor, project_id=project_id, batch_id=batch_id,
            as_of_seq=as_of_seq, profile=profile,
            derivative_of_package_id=derivative_of_package_id,
            authority_ref=authority_ref,
            redaction_categories=redaction_categories,
            disclosure_review_id=disclosure_review_id)
        package.pop("files", None)
        return package
    job = request_export_job(store, actor, project_id=project_id,
                             purpose=purpose or "INTERNAL_REVIEW",
                             as_of_seq=as_of_seq, audience=audience,
                             batch_id=batch_id, profile=profile)
    assembled = assemble_export_job(store, actor, job["id"], with_build=True)
    package = assembled.pop("_package")
    package.pop("files", None)
    package["job_id"] = job["id"]
    package["purpose"] = job["purpose"]
    package["audience"] = job["audience"]
    return package
