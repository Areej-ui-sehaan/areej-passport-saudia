"""PR-40: comprehension, low-connectivity fallback and participation reporting.

PRD §11's field row (PR-40/A21) is read on a phone, in a yard, by someone whose
connection has just dropped:

> Disconnect after a Marathi receipt screen. Any indicator suggesting current
> permission must disappear. The user locates the duty contact. An uploaded
> receiver letter does not increase the jointly signed count.

Three decisions follow from that sentence.

* **A receipt is rendered in the reader's language.** Every string the screen
  shows is a catalogue entry with an ``en-IN`` and a ``mr-IN`` rendering, and a
  key missing from either locale is a failure, not an English fallback.
* **Permission is an online, current fact or it is nothing.** The receipt only
  carries a permission indicator when the status computation says an external
  authority is on file *and* the reader is online. Offline — or with a stale
  revision — the indicator list is empty and the receipt says so in words. The
  duty contact survives the disconnection, because it comes from the roster
  (PR-32) rather than from the status view.
* **Participation is computed from acts, not uploads.** A case is
  ``jointly_signed`` only when the exact revision was sealed *and* a verified
  decision covers it. An uploaded receiver letter is evidence; it moves no
  count, and :func:`participation` reports the propensity it must not move.
"""
from __future__ import annotations

from . import auth, operations, status
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .quantities import quantity_view, render_ist, reporting_window
from .util import new_id, now_iso

LOCALES = {"en-IN": "English (India)", "mr-IN": "मराठी (Marathi)"}
DEFAULT_LOCALE = "en-IN"

#: The screen's whole vocabulary.  Every key must exist in every locale.
STRINGS = {
    "receipt_title": {"en-IN": "Receipt", "mr-IN": "पावती"},
    "not_authority": {"en-IN": "This receipt records evidence. It does not "
                               "grant permission to discharge water.",
                      "mr-IN": "ही पावती पुरावा नोंदवते. ती पाणी सोडण्याची "
                               "परवानगी देत नाही."},
    "batch_label": {"en-IN": "Case", "mr-IN": "प्रकरण"},
    "revision_label": {"en-IN": "Revision", "mr-IN": "आवृत्ती"},
    "quantity_label": {"en-IN": "Quantity", "mr-IN": "प्रमाण"},
    "status_label": {"en-IN": "Recorded status", "mr-IN": "नोंदवलेली स्थिती"},
    "basis_label": {"en-IN": "Basis on file", "mr-IN": "उपलब्ध आधार"},
    "recorded_label": {"en-IN": "Recorded at", "mr-IN": "नोंदवले वेळ"},
    "permission_label": {"en-IN": "Current permission", "mr-IN": "सध्याची परवानगी"},
    "permission_withheld": {"en-IN": "No current permission is shown while the "
                                     "connection is down.",
                            "mr-IN": "कनेक्शन नसताना सध्याची परवानगी दाखवली "
                                     "जात नाही."},
    "offline_notice": {"en-IN": "No connection. Showing the last information "
                                "this device already had.",
                       "mr-IN": "कनेक्शन नाही. या उपकरणाकडे असलेली शेवटची "
                                "माहिती दाखवत आहोत."},
    "duty_contact_label": {"en-IN": "Duty contact", "mr-IN": "ड्युटी संपर्क"},
    "no_duty_contact": {"en-IN": "No staffed duty contact covers this hour.",
                        "mr-IN": "या वेळी ड्युटी संपर्क उपलब्ध नाही."},
    "official_channel_label": {"en-IN": "Official channel", "mr-IN": "अधिकृत मार्ग"},
    "participation_label": {"en-IN": "Participation", "mr-IN": "सहभाग"},
}

#: Status values that may support a permission indicator at all.
POSITIVE_LEADING = {"EXTERNAL_AUTHORIZATION_ON_FILE", "INTERNAL_DISPOSITION_RECORDED"}

PURPOSES = ("decision", "notification", "grievance", "records")
CHANNEL_NAMES = {"portal", "email", "formal_notice", "phone", "in_person"}

PARTICIPATION_MODES = (
    ("jointly_signed", "Sealed revision with a verified decision on exactly "
                       "that revision"),
    ("attested_only", "A sealed revision or a declaration, with no decision"),
    ("observed_only", "Recorded activity, with no declaration or decision"),
    ("unconfirmed", "Nothing recorded that another party acted on"),
)


def strings(locale: str) -> dict:
    """The catalogue for one locale; a missing key anywhere is a failure."""
    if locale not in LOCALES:
        raise validation("locale is not supported.",
                         code="LOCALE_UNSUPPORTED", allowed=sorted(LOCALES))
    out = {}
    for key in STRINGS:
        out[key] = STRINGS[key][locale]
    return out


# ------------------------------------------------------------- channels --
def official_channels(store: Store, *, purpose=None) -> list:
    sql = "SELECT * FROM field_channels"
    params: tuple = ()
    if purpose:
        if purpose not in PURPOSES:
            raise validation("purpose is not recognised.", allowed=list(PURPOSES))
        sql += " WHERE purpose=?"
        params = (purpose,)
    sql += " ORDER BY purpose, channel"
    return [{"channel_id": row["id"], "purpose": row["purpose"],
             "channel": row["channel"], "reference": row["reference"],
             "issued_by_org": row["issued_by_org"],
             "version": row["version"], "created_at": row["created_at"]}
            for row in store.q(sql, params)]


def declare_channel(store: Store, actor: Actor, *, purpose, channel, reference,
                    issued_by_org) -> dict:
    if purpose not in PURPOSES:
        raise validation("purpose is not recognised.", allowed=list(PURPOSES))
    if channel not in CHANNEL_NAMES:
        raise validation("channel is not recognised.",
                         allowed=sorted(CHANNEL_NAMES))
    ref = str(reference or "").strip()
    if not ref:
        raise missing_basis("reference")
    if not issued_by_org:
        raise missing_basis("issued_by_org")
    if store.q1("SELECT id FROM organisations WHERE id=?",
                (issued_by_org,)) is None:
        raise validation("issued_by_org does not resolve to an organisation.",
                         code="ISSUER_ORG_UNKNOWN",
                         issuer_org_id=issued_by_org)
    auth.check_action(store, actor, "field_admin")
    existing = store.q1("SELECT * FROM field_channels WHERE purpose=? AND "
                        "channel=?", (purpose, channel))
    channel_id = existing["id"] if existing else new_id("FCH")
    version = int(existing["version"]) + 1 if existing else 1
    with store.tx() as conn:
        if existing:
            conn.execute(
                "UPDATE field_channels SET reference=?, issued_by_org=?, "
                "version=? WHERE id=?",
                (ref, issued_by_org, version, channel_id))
        else:
            conn.execute(
                "INSERT INTO field_channels(id,purpose,channel,reference,"
                "issued_by_org,version,created_at) VALUES(?,?,?,?,?,?,?)",
                (channel_id, purpose, channel, ref, issued_by_org, version,
                 now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="FIELD_CHANNEL_DECLARED",
            entity_type="field_channel", entity_id=channel_id,
            payload={"purpose": purpose, "channel": channel,
                     "reference": ref, "version": version})
    return [row for row in official_channels(store)
            if row["channel_id"] == channel_id][0]


# -------------------------------------------------------------- receipt --
def _duty_contact(store: Store) -> dict:
    """The staffed contact survives a disconnection: it comes from the roster."""
    for contact in operations.list_contacts(store):
        if contact.get("staffed_now"):
            return {"available": True, "group_key": contact["group_key"],
                    "group_label": contact["group_label"],
                    "display_name": contact["display_name"],
                    "channel": contact["channel"],
                    "contact_ref": contact["contact_ref"]}
    return {"available": False}


def receipt(store: Store, actor: Actor, batch_id, *, locale=DEFAULT_LOCALE,
            online=True, revision_id=None) -> dict:
    """What the phone shows, in one language, online or not."""
    catalogue = strings(locale)
    batch = store.q1("SELECT * FROM batches WHERE id=?", (batch_id,))
    if batch is None:
        raise concealed_not_found()
    view = status.compute_status(store, actor, batch_id,
                                 revision_id=revision_id)
    leading = view.get("status")
    online = bool(online)
    permission = []
    withheld = None
    if not online:
        withheld = catalogue["permission_withheld"]
    elif leading in POSITIVE_LEADING:
        permission = [{"label": catalogue["permission_label"],
                       "value": catalogue["basis_label"],
                       "leading": leading,
                       "basis": view.get("basis_label") or "",
                       "revision_id": view.get("revision_id")}]
    else:
        withheld = catalogue["permission_withheld"]
    quantity = batch["opening_litres"] or ""
    # PR-35/A16: the phone shows the volume as written and as grouped
    # (1,20,000 L = 120 kL), and says which local reporting day it is showing.
    batch_facts = dict(batch)
    quantity_presentation = quantity_view(
        batch["opening_litres"], raw=batch_facts.get("opening_raw"),
        unit=(batch_facts.get("opening_unit") or "L"))
    rendered_at = now_iso()
    window = reporting_window(rendered_at)
    return {
        "locale": locale,
        "locale_label": LOCALES[locale],
        "strings": catalogue,
        "online": online,
        "stale": not online,
        "batch_id": batch_id,
        "revision_id": view.get("revision_id"),
        "revision_no": view.get("revision_no"),
        "quantity_litres": quantity,
        "quantity": quantity_presentation,
        "reporting_day": window["day"],
        "reporting_window": window["label"],
        "time_zone": window["time_zone"],
        "status": leading,
        "basis_label": view.get("basis_label"),
        "permission_indicators": permission,
        "permission_withheld": withheld,
        "duty_contact": _duty_contact(store),
        "official_channels": official_channels(store, purpose="notification"),
        "rendered_at": rendered_at,
        "rendered_at_ist": render_ist(rendered_at),
        "never_grants_permission": catalogue["not_authority"],
    }


# -------------------------------------------------------- participation --
def _batch_facts(store: Store, batch_id) -> dict:
    sealed = store.q1(
        "SELECT s.id, s.revision_id FROM submissions s "
        "JOIN batch_revisions r ON r.id=s.revision_id WHERE r.batch_id=? "
        "ORDER BY s.created_at DESC", (batch_id,))
    verified_decisions = store.q(
        "SELECT d.id, d.revision_id FROM decisions d "
        "JOIN batch_revisions r ON r.id=d.revision_id "
        "WHERE r.batch_id=? AND d.verification_status='verified'",
        (batch_id,))
    declarations = store.q(
        "SELECT d.id FROM batch_declarations d JOIN batch_revisions r "
        "ON r.id=d.revision_id WHERE r.batch_id=?", (batch_id,))
    observed = store.q(
        "SELECT e.id FROM execution_reports e WHERE e.batch_id=?", (batch_id,))
    # Evidence an outside party uploaded: linked to this batch either by
    # revision or through an evidence file on it.
    letters = store.q(
        "SELECT a.id FROM signed_artefacts a WHERE "
        "a.batch_revision_id IN (SELECT id FROM batch_revisions "
        "WHERE batch_id=?) OR a.evidence_file_id IN (SELECT id FROM "
        "evidence_files WHERE batch_revision_id IN (SELECT id FROM "
        "batch_revisions WHERE batch_id=?))", (batch_id, batch_id))
    return {"sealed": bool(sealed), "sealed_revision": sealed["revision_id"]
            if sealed else None,
            "verified_decisions": len(verified_decisions),
            "decision_revisions": {row["revision_id"]
                                   for row in verified_decisions},
            "declarations": len(declarations), "observations": len(observed),
            "artefacts": len(letters)}


def mode_for(facts: dict) -> str:
    """The participation a case actually evidences."""
    if facts["sealed"] and facts["sealed_revision"] in facts["decision_revisions"]:
        return "jointly_signed"
    if facts["sealed"] or facts["declarations"]:
        return "attested_only"
    if facts["observations"]:
        return "observed_only"
    return "unconfirmed"


def participation(store: Store, actor: Actor, project_id) -> dict:
    auth.check_action(store, actor, "search", project_id=project_id)
    project = store.q1("SELECT id FROM projects WHERE id=?", (project_id,))
    if project is None:
        raise concealed_not_found()
    rows = []
    counts = {mode: 0 for mode, _ in PARTICIPATION_MODES}
    for batch in store.q("SELECT id FROM batches WHERE project_id=? "
                         "ORDER BY id", (project_id,)):
        facts = _batch_facts(store, batch["id"])
        mode = mode_for(facts)
        counts[mode] += 1
        rows.append({"batch_id": batch["id"], "mode": mode,
                     "sealed": facts["sealed"],
                     "verified_decisions": facts["verified_decisions"],
                     "declarations": facts["declarations"],
                     "observations": facts["observations"],
                     "uploaded_artefacts": facts["artefacts"]})
    return {
        "project_id": project_id,
        "counts": counts,
        "items": rows,
        "modes": [{"mode": mode, "meaning": meaning}
                  for mode, meaning in PARTICIPATION_MODES],
        # A21: an uploaded letter is evidence, not a joint act.
        "uploads_do_not_count": True,
        "uploaded_artefacts": sum(row["uploaded_artefacts"] for row in rows),
        "summary": (f"{counts['jointly_signed']} jointly signed, "
                    f"{counts['attested_only']} attested only, "
                    f"{counts['observed_only']} observed only, "
                    f"{counts['unconfirmed']} unconfirmed; "
                    f"{sum(row['uploaded_artefacts'] for row in rows)} uploaded "
                    f"artefact(s) counted as evidence, none as a joint act."),
        "generated_at": now_iso(),
    }
