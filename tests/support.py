"""Shared fixtures: a fresh seeded store per test plus actor helpers."""
from __future__ import annotations

from app import auth
from app.db import Store
from app.seed import (ASHA, DEMO_PEOPLE, FARAH, KABIR, MEERA, NIKHIL, ROHAN,
                      seed_demo)


def seeded_store() -> Store:
    store = Store(":memory:")
    seed_demo(store)
    return store


def actor(store: Store, person_id: str, *, mfa=True) -> auth.Actor:
    person = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    mems = store.q("SELECT * FROM memberships WHERE person_id=? AND status='active'",
                   (person_id,))
    return auth.Actor(person_id=person_id, display_name=person["display_name"],
                      email=person["email"], acting_org_id=mems[0]["organisation_id"],
                      roles={m["role"] for m in mems}, mfa_verified=mfa,
                      session_id="test")


def project_id(store: Store) -> str:
    return store.q1("SELECT id FROM projects WHERE programme='IN-MH-TTC-DEMO'")["id"]


def current_version_id(store: Store) -> str:
    row = store.q1("SELECT v.id AS id FROM authority_profile_versions v"
                   " JOIN authority_profiles p ON p.id=v.profile_id"
                   " WHERE p.programme='IN-MH-TTC-DEMO' ORDER BY v.version_no DESC LIMIT 1")
    return row["id"]


def profile_id(store: Store) -> str:
    return store.q1("SELECT id FROM authority_profiles WHERE programme='IN-MH-TTC-DEMO'")["id"]


def grant_id_for(store: Store, person_id: str) -> str:
    row = store.q1("SELECT id FROM grants WHERE person_id=? AND project_id=? ORDER BY created_at DESC",
                   (person_id, project_id(store)))
    return row["id"]


def session_token(store: Store, person_id: str, *, mfa=True) -> str:
    person = DEMO_PEOPLE[[p[0] for p in DEMO_PEOPLE].index(person_id)]
    return auth.create_session(store, person_id=person_id, acting_org_id=person[3],
                               mfa_verified=mfa)["token"]


def resolved_authority(store: Store, project: str | None = None) -> str:
    """A resolved authority version for a fixture: one live instrument and a
    satisfied finding for each of the three obligations (PR-33/PR-34).

    A14/A15 evaluate the *current* version of each profile, so this supersedes
    the seeded profile (whose instruments are deliberately unresolved) rather
    than editing it.
    """
    from app import authority
    project = project or project_id(store)
    profile = store.q1("SELECT id FROM authority_profiles WHERE project_id=?",
                       (project,))
    version = authority.supersede_profile(
        store, actor(store, FARAH), profile["id"],
        change_reason="fixture version (fictional)")["versions"][-1]["id"]
    officer = actor(store, MEERA)
    stream = "INDUSTRIAL_COMMISSIONING"
    instrument = authority.record_instrument(
        store, officer, profile_version_id=version,
        issuer_ref="MPCB-style issuer (fictional)", instrument_type="CTO",
        source_ref="Consent T-1 (fictional)", holder_org_id="ORG-EPC-DEMO",
        parcel_ref="PLOT-DEMO-9 (fictional, Rabale)", phase="PHASE-1",
        point_ref="P-2", stream_category=stream,
        jurisdiction="IN-MH (fictional)", validity_mode="fixed",
        printed_valid_from="2026-01-01", printed_valid_to="2027-12-31")
    for obligation in ("site", "network", "destination"):
        authority.record_finding(
            store, officer, profile_version_id=version, decision="satisfied",
            obligation=obligation,
            basis_ref=f"{obligation} basis (fictional)",
            instrument_id=instrument["id"], phase="PHASE-1", point_ref="P-2",
            stream_category=stream)
    return version


def complete_mapping_set(store: Store, project: str | None = None):
    """A passport-purpose mapping set with no gap in its coverage."""
    from app import workflow
    project = project or project_id(store)
    return workflow.record_field_mapping_set(
        store, actor(store, ROHAN), project_id=project,
        source_system="site-logger", purpose="passport",
        entries=[{"source_field": f"col_{field}", "canonical_field": field,
                  "transform": "identity"}
                 for field in workflow.CANONICAL_FIELDS["passport"]])


def complete_workflow(store: Store, project: str | None = None,
                      batch: str | None = None) -> dict:
    """A complete G2 core workflow record: resolved authority, complete mapping
    set, and the acceptances, date tests and reconciliation executed."""
    from app import workflow
    project = project or project_id(store)
    batch = batch or store.q1("SELECT id FROM batches WHERE project_id=? "
                              "ORDER BY id LIMIT 1", (project,))["id"]
    resolved_authority(store, project)
    complete_mapping_set(store, project)
    return workflow.record_core_workflow(store, actor(store, ROHAN),
                                         project_id=project, batch_id=batch)


def complete_signed_history(store: Store, project: str | None = None,
                            batch: str | None = None) -> dict:
    """A complete G3 signed-history record: the case's artefacts verified, a
    native document added and verified, the authorisation withdrawn and the
    withdrawal verified, then the archive examined."""
    from app import native_evidence, signed_history, signing
    from app.seed import ISSUER_ORG
    project = project or project_id(store)
    batch = batch or store.q1("SELECT id FROM batches WHERE project_id=? "
                              "ORDER BY id LIMIT 1", (project,))["id"]
    records = actor(store, KABIR)
    officer = actor(store, MEERA)
    for row in store.q("SELECT id FROM signed_artefacts WHERE batch_revision_id "
                       "IN (SELECT id FROM batch_revisions WHERE batch_id=?) AND "
                       "validation_status!='verified'", (batch,)):
        native_evidence.verify_signed_artefact(store, records, row["id"])
    revision = store.q1("SELECT id FROM batch_revisions WHERE batch_id=? "
                        "ORDER BY revision_no DESC LIMIT 1", (batch,))["id"]
    native = native_evidence.register_signed_artefact(
        store, officer, artefact_kind="NATIVE_SIGNED_DOCUMENT",
        issuer_org_id=ISSUER_ORG, issuer_ref="Signed stop notice (fictional)",
        raw_content=b"native container (fictional) fixture",
        certificate_chain_digest="chain-digest-fixture",
        media_type="application/pkcs7", batch_revision_id=revision)
    native_evidence.verify_signed_artefact(store, records, native["id"])
    decision = store.q1(
        "SELECT d.* FROM decisions d JOIN batch_revisions r ON r.id=d.revision_id "
        "WHERE r.batch_id=? AND d.is_authorisation=1 ORDER BY d.created_at LIMIT 1",
        (batch,))
    if decision is not None and store.q1(
            "SELECT id FROM decision_withdrawals WHERE decision_id=?",
            (decision["id"],)) is None:
        withdrawal = signing.withdraw_decision(
            store, officer, decision["id"],
            withdrawal_ref="WD-FIXTURE (fictional)",
            issuer_org_id=decision["issuer_org_id"],
            reason="Scope replaced by a later order (fictional)")
        signing.verify_withdrawal(store, records, withdrawal["id"])
    return signed_history.record_signed_history(
        store, records, project_id=project, batch_id=batch)


def complete_shadow_observation(store: Store, project: str | None = None,
                                batch: str | None = None) -> dict:
    """A complete G4 shadow-observation record: the running arrangements observed
    — the incident clocks, the offline receipt, the contact drill, the
    notification clocks in force, every locale, the tested fallbacks and the
    open issues — with no failing item."""
    from app import shadow_observation
    project = project or project_id(store)
    batch = batch or store.q1("SELECT id FROM batches WHERE project_id=? "
                              "ORDER BY id LIMIT 1", (project,))["id"]
    return shadow_observation.record_shadow_observation(
        store, actor(store, FARAH), project_id=project, batch_id=batch)
