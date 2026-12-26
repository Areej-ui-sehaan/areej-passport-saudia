"""HTTP layer: /v1 command & query contract subset for PR-1 (PRD 17).

Auth: ``Authorization: Bearer <session-token>``.  The production identity
provider is bought, not built (Delivery Plan 10); sessions here model the
context it supplies (person, acting organisation, MFA assurance) so the
authorisation semantics can be tested end to end.  The dev session mint
exists only when BATCH_PASSPORT_DEV_MODE=1 and is refused otherwise.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import auth, authority, projects
from .db import Store
from .errors import ApiError, concealed_not_found, validation
from .util import canonical_json, correlation_id, new_id, now_iso, sha256_hex

STATIC_DIR = Path(__file__).parent / "static"
SENSITIVE_PATHS = ("/accept", "/dev/sessions")


def dev_mode_enabled() -> bool:
    return os.environ.get("BATCH_PASSPORT_DEV_MODE", "") in {"1", "true", "True"}


class Router:
    def __init__(self, store: Store, dev_mode: bool):
        self.store = store
        self.dev_mode = dev_mode
        self.routes = []
        self._register()

    def route(self, method, pattern, handler, auth_required=True):
        regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")
        self.routes.append((method, regex, handler, auth_required))

    def dispatch(self, method, raw_path, headers, body_bytes):
        parsed = urllib.parse.urlparse(raw_path)
        path = parsed.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        token = None
        authz = headers.get("Authorization") or ""
        if authz.lower().startswith("bearer "):
            token = authz[7:].strip()
        token = token or headers.get("X-Session-Token")

        body = {}
        if body_bytes:
            try:
                body = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                raise validation("Request body must be valid JSON.")
            if not isinstance(body, dict):
                raise validation("Request body must be a JSON object.")

        # Idempotency (PRD 17): same key + same payload replays the stored
        # response; same key + different payload conflicts.  Credential-
        # bearing endpoints are excluded from storage.
        idem_key = headers.get("Idempotency-Key")
        idem_scope = None
        if method == "POST" and idem_key and not any(s in path for s in SENSITIVE_PATHS):
            # Scope by a HASH of the credential: raw session tokens are
            # never persisted (only their hashes are, cf. sessions table).
            scope_seed = sha256_hex((token or "anon").encode())[:32]
            idem_scope = f"{scope_seed}:{method}:{path}"
            req_hash = sha256_hex(canonical_json(body))
            row = self.store.q1(
                "SELECT * FROM idempotency_keys WHERE scope=? AND idem_key=?",
                (idem_scope, idem_key))
            if row:
                if row["request_hash"] != req_hash:
                    raise ApiError(409, "IDEMPOTENCY_CONFLICT",
                                   "This idempotency key was used for a different operation.",
                                   next_actions=["COMPARE_ORIGINAL_OPERATION"])
                return row["status"], json.loads(row["body_json"])

        actor = None
        for m, regex, handler, auth_required in self.routes:
            if m != method:
                continue
            match = regex.match(path)
            if not match:
                continue
            if auth_required:
                actor = auth.actor_from_token(self.store, token)
            status, payload = handler(actor, match.groupdict(), query, body)
            if idem_scope and status < 500:
                with self.store.tx() as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO idempotency_keys(scope,idem_key,request_hash,"
                        "status,body_json) VALUES(?,?,?,?,?)",
                        (idem_scope, idem_key, req_hash, status,
                         json.dumps(payload, sort_keys=True)))
            return status, payload
        raise concealed_not_found()

    # ------------------------------------------------------------- routes --
    def _register(self):
        r = self.route
        r("GET", "/health", self.health, auth_required=False)
        r("GET", "/v1/dev/users", self.dev_users)
        r("POST", "/v1/dev/sessions", self.dev_session, auth_required=False)
        r("POST", "/v1/organisations", self.create_org, auth_required=False)
        r("GET", "/v1/organisations/{org_id}", self.get_org)
        r("POST", "/v1/organisations/{org_id}/verify", self.verify_org)
        r("POST", "/v1/invitations", self.create_invitation)
        r("POST", "/v1/invitations/status", self.invitation_status, auth_required=False)
        r("POST", "/v1/invitations/accept", self.accept_invitation, auth_required=False)
        r("POST", "/v1/invitations/{invitation_id}/revoke", self.revoke_invitation)
        r("POST", "/v1/memberships/revoke", self.revoke_membership)
        r("POST", "/v1/grants", self.issue_grant)
        r("GET", "/v1/grants/{grant_id}", self.get_grant)
        r("POST", "/v1/grants/{grant_id}/revoke", self.revoke_grant)
        r("GET", "/v1/me", self.me)
        r("POST", "/v1/projects", self.create_project)
        r("GET", "/v1/projects", self.list_projects)
        r("GET", "/v1/projects/{project_id}",
            lambda a, p, q, b: (200, projects.get_project(self.store, a, p["project_id"])))
        r("PUT", "/v1/projects/{project_id}/parties/{party_role}", self.set_party)
        r("GET", "/v1/projects/{project_id}/readiness",
            lambda a, p, q, b: (200, projects.get_project(self.store, a, p["project_id"])["readiness"])
            if projects.accessible_project_or_404(self.store, a, p["project_id"]) else None)
        r("GET", "/v1/projects/{project_id}/export-metadata", self.export_metadata)
        r("POST", "/v1/profiles", self.create_profile)
        r("GET", "/v1/profiles/{profile_id}",
            lambda a, p, q, b: (200, authority.get_profile(self.store, a, p["profile_id"])))
        r("POST", "/v1/profiles/{profile_id}/versions", self.supersede_profile)
        r("GET", "/v1/profiles/{profile_id}/versions",
            lambda a, p, q, b: (200, {"items": authority.list_versions(self.store, a, p["profile_id"])}))
        r("POST", "/v1/instruments", self.record_instrument)
        r("POST", "/v1/findings", self.record_finding)
        r("POST", "/v1/evidence-docs", self.record_evidence_doc)
        r("POST", "/v1/assessments", self.run_assessment)
        r("GET", "/v1/assessments", self.list_assessments)
        r("GET", "/v1/search", self.search)
        r("GET", "/v1/audit/verify", self.audit_verify)

    # ------------------------------------------------------------ handlers --
    def health(self, actor, params, query, body):
        return 200, {"status": "ok", "release": "pr-1",
                     "dev_mode": self.dev_mode, "time": now_iso()}

    def _require_dev(self):
        if not self.dev_mode:
            raise ApiError(403, "DEV_MODE_DISABLED",
                           "Developer session minting is disabled on this deployment.",
                           next_actions=["USE_IDENTITY_PROVIDER"])

    def dev_users(self, actor, params, query, body):
        self._require_dev()
        from .seed import DEMO_PEOPLE
        people = []
        for pid, email, name, org_id, role, mfa in DEMO_PEOPLE:
            people.append({"person_id": pid, "email": email, "display_name": name,
                           "organisation_id": org_id, "role": role, "mfa_enrolled": bool(mfa)})
        return 200, {"items": people,
                     "note": "Fictional demo identities. Dev mode only."}

    def dev_session(self, actor, params, query, body):
        self._require_dev()
        result = auth.create_session(
            self.store, person_id=body.get("person_id"),
            acting_org_id=body.get("acting_org_id"),
            mfa_verified=bool(body.get("mfa_verified", False)))
        return 201, result

    def create_org(self, actor, params, query, body):
        """Bootstrap registration.  Creates the organisation in
        pending_verification plus its first administrator membership when
        admin details are supplied; production enrolment replaces this
        with verified onboarding (PR-01).  No case data exists yet."""
        org = auth.create_organisation(
            self.store, legal_name=body.get("legal_name"),
            display_name=body.get("display_name") or body.get("legal_name"),
            org_type=body.get("org_type") or "other")
        admin = None
        if body.get("admin_email"):
            person_id = new_id("PER")
            email = str(body["admin_email"]).strip().lower()
            with self.store.tx() as conn:
                existing = self.store.q1("SELECT id FROM persons WHERE email=?", (email,))
                if existing:
                    person_id = existing["id"]
                else:
                    conn.execute(
                        "INSERT INTO persons(id,email,display_name,mfa_enrolled,created_at)"
                        " VALUES(?,?,?,1,?)",
                        (person_id, email, body.get("admin_display_name") or email, now_iso()))
                conn.execute(
                    "INSERT OR IGNORE INTO memberships(id,person_id,organisation_id,role,created_at)"
                    " VALUES(?,?,?,?,?)",
                    (new_id("MEM"), person_id, org["id"], "org_admin", now_iso()))
            admin = {"person_id": person_id, "email": email, "role": "org_admin"}
        return 201, {"organisation": org, "bootstrap_admin": admin}

    def get_org(self, actor, params, query, body):
        if params["org_id"] != actor.acting_org_id:
            raise concealed_not_found()
        return 200, auth.get_organisation(self.store, params["org_id"])

    def verify_org(self, actor, params, query, body):
        return 200, auth.verify_organisation(self.store, actor, params["org_id"])

    def create_invitation(self, actor, params, query, body):
        return 201, auth.create_invitation(
            self.store, actor, email=body.get("email"), role=body.get("role"),
            expires_hours=body.get("expires_hours", 72))

    def invitation_status(self, actor, params, query, body):
        return 200, auth.invitation_status(self.store, body.get("token") or "")

    def accept_invitation(self, actor, params, query, body):
        return 201, auth.accept_invitation(
            self.store, token=body.get("token"), email=body.get("email"),
            display_name=body.get("display_name"),
            mfa_verified=bool(body.get("mfa_verified", False)))

    def revoke_invitation(self, actor, params, query, body):
        return 200, auth.revoke_invitation(self.store, actor, params["invitation_id"])

    def revoke_membership(self, actor, params, query, body):
        return 200, auth.revoke_membership(
            self.store, actor, person_id=body.get("person_id"),
            organisation_id=body.get("organisation_id"))

    def issue_grant(self, actor, params, query, body):
        return 201, auth.issue_grant(
            self.store, actor, organisation_id=body.get("organisation_id"),
            person_id=body.get("person_id"), role=body.get("role"),
            actions=body.get("actions") or [], starts_at=body.get("starts_at"),
            expires_at=body.get("expires_at"),
            delegation_ref=body.get("delegation_ref"),
            project_id=body.get("project_id") or None)

    def get_grant(self, actor, params, query, body):
        grant = auth.get_grant(self.store, params["grant_id"])
        if not grant or grant["organisation_id"] != actor.acting_org_id:
            raise concealed_not_found()
        return 200, grant

    def revoke_grant(self, actor, params, query, body):
        return 200, auth.revoke_grant(self.store, actor, params["grant_id"])

    def me(self, actor, params, query, body):
        org = auth.get_organisation(self.store, actor.acting_org_id)
        return 200, {
            "person_id": actor.person_id, "display_name": actor.display_name,
            "email": actor.email, "acting_organisation": org,
            "roles": sorted(actor.roles), "mfa_verified": actor.mfa_verified,
            "sensitive_roles_require_mfa": sorted(actor.roles & auth.SENSITIVE_ROLES),
        }

    def create_project(self, actor, params, query, body):
        return 201, projects.create_project(
            self.store, actor, name=body.get("name"),
            programme=body.get("programme") or "",
            parties=body.get("parties") or {})

    def list_projects(self, actor, params, query, body):
        items = auth.visible_projects(self.store, actor)
        return 200, {"items": items, "visible_count": len(items)}

    def set_party(self, actor, params, query, body):
        return 200, projects.set_party(self.store, actor, params["project_id"],
                                       params["party_role"], body)

    def export_metadata(self, actor, params, query, body):
        """PR-1 export surface: scoped metadata only (full evidence export
        is iteration 7).  Out-of-scope projects are concealed 404, and no
        counts of invisible records are ever returned (A01)."""
        auth.check_action(self.store, actor, "export_metadata",
                          project_id=params["project_id"])
        project = projects.get_project(self.store, actor, params["project_id"])
        events = self.store.q("SELECT COUNT(*) AS n FROM audit_events WHERE project_id=?",
                              (params["project_id"],))
        return 200, {
            "project_id": project["id"], "name": project["name"],
            "parties": project["parties"], "readiness": project["readiness"],
            "audit_events_for_project": events[0]["n"],
            "scope_note": "Metadata only in PR-1; full evidence export arrives in iteration 7.",
        }

    def create_profile(self, actor, params, query, body):
        return 201, authority.create_profile(self.store, actor, **_profile_kwargs(body))

    def supersede_profile(self, actor, params, query, body):
        return 201, authority.supersede_profile(self.store, actor, params["profile_id"], **{
            k: body.get(k) for k in
            ("receiving_point", "route", "timezone_name", "instrument_ref",
             "effective_from", "effective_to", "official_channel",
             "suspension_scope", "assets")} | {"change_reason": body.get("change_reason")})

    def record_instrument(self, actor, params, query, body):
        return 201, authority.record_instrument(self.store, actor, **{
            k: body.get(k) for k in
            ("profile_version_id", "issuer_ref", "instrument_type", "source_ref",
             "holder_org_id", "parcel_ref", "phase", "point_ref", "stream_category",
             "validity_mode", "printed_valid_from", "printed_valid_to",
             "supersedes_id", "instrument_status") if body.get(k) is not None})

    def record_finding(self, actor, params, query, body):
        return 201, authority.record_finding(self.store, actor, **{
            k: body.get(k) for k in
            ("profile_version_id", "decision", "instrument_id", "phase", "point_ref",
             "stream_category", "basis_ref", "basis_kind", "obligation")
            if body.get(k) is not None})

    def record_evidence_doc(self, actor, params, query, body):
        return 201, authority.record_evidence_doc(self.store, actor, **{
            k: body.get(k) for k in
            ("profile_version_id", "kind", "issuer_ref", "source_ref", "phase",
             "point_ref", "stream_category") if body.get(k) is not None} |
            {"verified": bool(body.get("verified", False))})

    def run_assessment(self, actor, params, query, body):
        return 201, authority.evaluate(
            self.store, actor, profile_version_id=body.get("profile_version_id"),
            stream_category=body.get("stream_category") or "")

    def list_assessments(self, actor, params, query, body):
        vid = query.get("profile_version_id")
        if not vid:
            raise validation("profile_version_id query parameter is required.")
        items = authority.list_assessments(self.store, actor, vid)
        return 200, {"items": items, "visible_count": len(items)}

    def search(self, actor, params, query, body):
        """Membership filtering BEFORE counts and pagination (PRD 14):
        invisible records contribute neither rows nor counts (A01)."""
        q = (query.get("q") or "").lower()
        items = []
        for p in auth.visible_projects(self.store, actor):
            if q in p["name"].lower() or q in (p["programme"] or "").lower():
                items.append({"type": "project", "id": p["id"], "name": p["name"],
                              "programme": p["programme"]})
        for profile in self.store.q("SELECT * FROM authority_profiles"):
            proj_ids = {p["id"] for p in auth.visible_projects(self.store, actor)}
            if profile["project_id"] not in proj_ids:
                continue
            if q in profile["programme"].lower() or q in profile["facility_id"].lower():
                items.append({"type": "authority_profile", "id": profile["id"],
                              "name": profile["programme"], "facility_id": profile["facility_id"]})
        return 200, {"items": items, "visible_count": len(items)}

    def audit_verify(self, actor, params, query, body):
        rows = self.store.q("SELECT COUNT(*) AS n FROM audit_events WHERE organisation_id=?",
                            (actor.acting_org_id,))
        return 200, {"chain_valid": self.store.verify_chain(),
                     "events_in_acting_organisation": rows[0]["n"]}


def _profile_kwargs(body):
    keys = ("project_id", "programme", "facility_id", "parcel_ref", "phase",
            "receiving_point", "route", "timezone_name", "instrument_ref",
            "effective_from", "effective_to", "official_channel",
            "suspension_scope", "assets", "change_reason")
    out = {k: body.get(k) for k in keys if body.get(k) is not None}
    return out


def make_handler(store: Store, dev_mode: bool):
    router = Router(store, dev_mode)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "BatchPassport/1.0"

        def log_message(self, fmt, *args):  # keep logs free of tokens/bodies
            pass

        def _send(self, status, payload_bytes, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload_bytes)))
            self.send_header("X-Correlation-Id", self._corr)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload_bytes)

        def _handle(self, method):
            self._corr = correlation_id()
            length = int(self.headers.get("Content-Length") or 0)
            if length > 10_000_000:  # PR-1 JSON surface cap; evidence uploads arrive in iteration 5
                err = ApiError(413, "PAYLOAD_TOO_LARGE", "Request body exceeds the size limit.",
                               next_actions=["REDUCE_REQUEST"])
                self._send(413, json.dumps(err.body(self._corr)).encode("utf-8"))
                return
            body = self.rfile.read(length) if length else b""
            path = urllib.parse.urlparse(self.path).path
            # The UI is the only non-API surface; it exposes no data itself,
            # all data flows through authenticated /v1 calls.
            if method == "GET" and path in ("/", "/index.html"):
                page = STATIC_DIR / "index.html"
                data = page.read_bytes() if page.exists() else b"<h1>Batch Passport</h1>"
                self._send(200, data, "text/html; charset=utf-8")
                return
            try:
                status, payload = router.dispatch(method, self.path, self.headers, body)
                self._send(status, json.dumps(payload).encode("utf-8"))
            except ApiError as e:
                self._send(e.status, json.dumps(e.body(self._corr)).encode("utf-8"))
            except BrokenPipeError:
                pass
            except Exception as e:  # never leak internals/trace data (PRD 17)
                err = ApiError(500, "INTERNAL_ERROR", "The request could not be completed.",
                               next_actions=["RETRY_OR_CONTACT_SUPPORT"])
                self._send(500, json.dumps(err.body(self._corr)).encode("utf-8"))

        def do_GET(self): self._handle("GET")
        def do_POST(self): self._handle("POST")
        def do_PUT(self): self._handle("PUT")
        def do_DELETE(self): self._handle("DELETE")

    return Handler


def serve(port: int, db_path: str, dev_mode: bool):
    store = Store(db_path)
    if os.environ.get("BATCH_PASSPORT_SEED_DEMO", "1") != "0":
        from .seed import seed_demo
        seed_demo(store)
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(store, dev_mode))
    print(f"Batch Passport PR-1 listening on 0.0.0.0:{port} dev_mode={dev_mode}", flush=True)
    server.serve_forever()
