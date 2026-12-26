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
