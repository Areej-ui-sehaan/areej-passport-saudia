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

import json

from . import auth, operations, status
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .quantities import quantity_view, render_ist, reporting_window
from .util import iso_z, new_id, now_dt, now_iso, parse_instant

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
    "recorded_only_label": {"en-IN": "Recorded only — not a current permission",
                            "mr-IN": "फक्त नोंद — सध्याची परवानगी नाही"},
    "next_window_label": {"en-IN": "Next staffed window",
                          "mr-IN": "पुढील उपलब्ध वेळ"},
    "channel_checked_label": {"en-IN": "Checked", "mr-IN": "तपासले"},
    "participation_label": {"en-IN": "Participation", "mr-IN": "सहभाग"},
}

#: Status values that may support a permission indicator at all.
POSITIVE_LEADING = {"EXTERNAL_AUTHORIZATION_ON_FILE", "INTERNAL_DISPOSITION_RECORDED"}

#: The keys the receipt screen actually uses.  A locale that misses one of these
#: cannot render the screen, which is a different failure from a missing label.
RECEIPT_KEYS = ("receipt_title", "not_authority", "batch_label", "revision_label",
                "quantity_label", "status_label", "basis_label", "recorded_label",
                "permission_label", "permission_withheld", "offline_notice",
                "duty_contact_label", "no_duty_contact", "official_channel_label",
                "participation_label", "recorded_only_label",
                "next_window_label", "channel_checked_label")

#: What a device may keep when it goes offline, and what it may never keep.  A21
#: is a statement about the screen *after* the connection drops, so the contract
#: is data: the bundle carries no permission data at all, and the offline
#: rendering names everything it withdrew.
CACHE_CONTRACT = {
    "cacheable": ("locale", "strings", "batch_id", "revision_id", "revision_no",
                  "quantity_litres", "quantity", "reporting_day",
                  "reporting_window", "time_zone", "recorded_status",
                  "status_as_recorded_at", "duty_contact", "find_contact",
                  "official_channels", "never_grants_permission"),
    "never_cached": ("permission_indicators", "permission_withheld", "status"),
    "withdrawn_offline": (
        {"field": "permission_indicators",
         "reason": "A permission indicator is a claim about now; nothing cached "
                   "can support it."},
        {"field": "status",
         "reason": ("The recorded status is kept, but only as a record: it is "
                    "renamed to `recorded_status` and marked not current.")},
    ),
    "expires_after_minutes": 720,
}

#: How the phone finds a duty contact when the connection is down: in order, and
#: each step is usable offline because it comes from the roster snaphot.
FIND_CONTACT_STEPS = ("staffed_now", "next_window", "escalation",
                      "official_channel")

PURPOSES = ("decision", "notification", "grievance", "records")
CHANNEL_NAMES = {"portal", "email", "formal_notice", "phone", "in_person"}

PARTICIPATION_MODES = (
    ("jointly_signed", "Sealed revision with a verified *authorisation* "
                       "decision on exactly that revision"),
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


def catalogue_report() -> dict:
    """Whether each locale can actually render the screen (PR-40 comprehension).

    The tests assert this, but the field needs to answer it too: a locale that is
    missing a key fails on the phone, and an operator should be able to see the
    gap before a user does.  Completion is per *screen key*, not per any key.
    """
    locales = {}
    complete = True
    for locale in LOCALES:
        present = {key for key in RECEIPT_KEYS if STRINGS.get(key, {}).get(locale)}
        missing = sorted(set(RECEIPT_KEYS) - present)
        blank = sorted(key for key in RECEIPT_KEYS
                       if STRINGS.get(key, {}).get(locale, "").strip() == ""
                       and key in present)
        complete = complete and not missing and not blank
        locales[locale] = {"label": LOCALES[locale], "keys": len(STRINGS),
                           "screen_keys": len(RECEIPT_KEYS),
                           "missing": missing, "blank": blank,
                           "renderable": not missing and not blank}
    return {"locales": locales, "complete": complete,
            "screen_keys": list(RECEIPT_KEYS),
            "rule": ("A missing key is a failure, not an English fallback: the "
                     "phone shows one language or it shows the screen in none."),
            "default": DEFAULT_LOCALE}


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
    return [_channel_view(row) for row in store.q(sql, params)]


CHANNEL_STALE_DAYS = 180


def _channel_view(row) -> dict:
    """One official-channel reference: issuer, reference, version, date.

    A21 asks that a reference be dated and versioned, because a site notice with
    a phone number and no date is indistinguishable from a notice that was
    withdrawn two years ago.
    """
    labels = {}
    try:
        labels = json.loads(row["label_json"] or "{}")
    except ValueError:
        labels = {}
    checked_at = row["checked_at"] or row["created_at"]
    age_days = None
    try:
        age_days = round((now_dt()
                          - parse_instant(checked_at, "checked_at")
                          ).total_seconds() / 86400.0, 1)
    except Exception:
        age_days = None
    return {"channel_id": row["id"], "purpose": row["purpose"],
            "channel": row["channel"], "reference": row["reference"],
            "issued_by_org": row["issued_by_org"],
            "version": row["version"], "version_label": f"v{row['version']}",
            "issued_at": row["created_at"], "checked_at": checked_at,
            "age_days": age_days,
            "stale": bool(age_days is not None and age_days > CHANNEL_STALE_DAYS),
            "labels": labels,
            "label_locales": sorted(labels),
            "created_at": row["created_at"]}


def channels_report(store: Store, *, locale=None, purpose=None) -> dict:
    """The official-channel block the receipt prints, in the reader's language."""
    rows = official_channels(store, purpose=purpose)
    items = []
    for row in rows:
        item = dict(row)
        labels = item.pop("labels") or {}
        item["label"] = (labels.get(locale) if locale else None) or \
            labels.get(DEFAULT_LOCALE) or None
        item["label_missing_locale"] = bool(locale and locale not in labels)
        items.append(item)
    return {"items": items,
            "count": len(items),
            "stale": [item["channel_id"] for item in items if item["stale"]],
            "rule": ("Every reference names its issuer and a reference number, "
                     "and carries the version and the date it was checked; an "
                     "entry older than %d days is marked stale rather than "
                     "quietly reprinted." % CHANNEL_STALE_DAYS)}


def declare_channel(store: Store, actor: Actor, *, purpose, channel, reference,
                    issued_by_org, labels=None, checked_at=None) -> dict:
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
    if labels is not None:
        if not isinstance(labels, dict):
            raise validation("labels must map a locale to a label.")
        unknown = [key for key in labels if key not in LOCALES]
        if unknown:
            raise validation("labels name an unsupported locale.",
                             code="LOCALE_UNSUPPORTED",
                             allowed=list(LOCALES), rejected=sorted(unknown))
        labels = {key: str(value).strip() for key, value in labels.items()
                  if str(value or "").strip()}
        if not labels:
            raise missing_basis("labels")
    checked = checked_at or now_iso()
    parsed_checked = iso_z(parse_instant(checked, "checked_at"))
    auth.check_action(store, actor, "field_admin")
    existing = store.q1("SELECT * FROM field_channels WHERE purpose=? AND "
                        "channel=?", (purpose, channel))
    channel_id = existing["id"] if existing else new_id("FCH")
    version = int(existing["version"]) + 1 if existing else 1
    with store.tx() as conn:
        if existing:
            conn.execute(
                "UPDATE field_channels SET reference=?, issued_by_org=?, "
                "version=?, label_json=?, checked_at=? WHERE id=?",
                (ref, issued_by_org, version,
                 json.dumps(labels if labels is not None else
                            json.loads(existing["label_json"] or "{}"),
                            sort_keys=True),
                 parsed_checked, channel_id))
        else:
            conn.execute(
                "INSERT INTO field_channels(id,purpose,channel,reference,"
                "issued_by_org,version,created_at,label_json,checked_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (channel_id, purpose, channel, ref, issued_by_org, version,
                 now_iso(), json.dumps(labels or {}, sort_keys=True),
                 parsed_checked))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="FIELD_CHANNEL_DECLARED",
            entity_type="field_channel", entity_id=channel_id,
            payload={"purpose": purpose, "channel": channel,
                     "reference": ref, "version": version,
                     "locales": sorted(labels or {}),
                     "checked_at": parsed_checked})
    return [row for row in official_channels(store)
            if row["channel_id"] == channel_id][0]


# -------------------------------------------------------------- receipt --
def _instant(value, field_name="at"):
    """Accept an ISO-8601 string *or* a datetime; None means now."""
    from datetime import datetime as _dt
    if value is None:
        return now_dt()
    if isinstance(value, _dt):
        return value
    return parse_instant(value, field_name)


def _zone_for(contact: dict):
    from datetime import timedelta, timezone as _tz
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(contact.get("time_zone") or "UTC")
    except Exception:
        return _tz(timedelta(0))


def _window_covers(contact: dict, moment) -> bool:
    """Whether this contact's own window covers ``moment`` (public view, no row)."""
    local = moment.astimezone(_zone_for(contact))
    days = contact.get("days") or []
    if days and local.weekday() not in days:
        return False

    def minutes(text):
        hours, mins = str(text or "00:00").split(":")[:2]
        return int(hours) * 60 + int(mins)

    start = minutes(contact.get("staffed_from"))
    end = minutes(contact.get("staffed_to"))
    now_minutes = local.hour * 60 + local.minute
    if start == end:
        return True
    if start < end:
        return start <= now_minutes < end
    return now_minutes >= start or now_minutes < end


def _next_window(contact: dict, at=None) -> dict | None:
    """When this contact's own staffed window next opens, in its own time zone."""
    from datetime import timedelta, timezone as _tz
    zone = _zone_for(contact)
    start = at or now_dt()
    step = timedelta(minutes=15)
    moment = start
    for _ in range(4 * 24 * 7):           # up to seven days, quarter-hourly
        if _window_covers(contact, moment):
            return {"opens_at": iso_z(moment),
                    "opens_at_local": moment.astimezone(zone).isoformat(),
                    "window": contact.get("staffed_window")}
        moment += step
    return None


def find_contact(store: Store, at=None) -> dict:
    """How the user locates a duty contact — staffed now, later, or by escalation.

    A21 asks that the user *locates* the duty contact after a disconnection, so
    "nobody is staffed at 23:40" is not an answer.  The chain is: a contact
    staffed now; otherwise the next window that opens, with its local time;
    otherwise the escalation group for the uncovered duty; and always the
    official notification channel, which is printed on the site notice and does
    not depend on this platform being reachable at all.
    """
    at_dt = _instant(at)
    # `at` is passed through: a lookup that silently means "now" is a
    # screen that answers differently at 09:00 and at 02:00 (A21).
    contacts = operations.list_contacts(store, at=at_dt)
    staffed = [c for c in contacts if c.get("staffed_now")]
    coverage = operations.roster(store, at_dt)
    chain = []
    chosen = None
    for contact in staffed:
        chosen = contact
        break
    if chosen:
        chain.append({"step": "staffed_now",
                      "found": True,
                      "contact": _contact_view(chosen)})
    else:
        chain.append({"step": "staffed_now", "found": False,
                      "detail": field_string("no_duty_contact", "en-IN")})
        upcoming = []
        for contact in contacts:
            opening = _next_window(contact, at_dt)
            if opening:
                upcoming.append((opening["opens_at"], contact, opening))
        upcoming.sort(key=lambda item: item[0])
        if upcoming:
            _opens_at, contact, opening = upcoming[0]
            chain.append({"step": "next_window", "found": True,
                          "opens_at": opening["opens_at"],
                          "opens_at_local": opening["opens_at_local"],
                          "window": opening["window"],
                          "contact": _contact_view(contact)})
        else:
            chain.append({"step": "next_window", "found": False,
                          "detail": "No staffed window is recorded for the "
                                    "coming days."})
        uncovered = coverage["uncovered"]
        chain.append({"step": "escalation",
                      "found": bool(uncovered),
                      "groups": list(uncovered),
                      "detail": ("Escalate through the operations duty groups "
                                 "named here; their members are listed in the "
                                 "roster.") if uncovered else
                                "Every duty group is covered."})
    channels = official_channels(store, purpose="notification")
    chain.append({"step": "official_channel", "found": bool(channels),
                  "channels": channels,
                  "detail": ("The site notice carries this reference; it works "
                             "without this platform.")})
    return {"available": bool(chosen), "checked_at": iso_now(at_dt),
            "steps": chain, "order": list(FIND_CONTACT_STEPS),
            "contact": _contact_view(chosen) if chosen else None,
            "escalation_groups": coverage["uncovered"]}


def _contact_view(contact: dict) -> dict:
    return {"contact_id": contact.get("contact_id"),
            "group_key": contact.get("group_key"),
            "group_label": contact.get("group_label"),
            "display_name": contact.get("display_name"),
            "channel": contact.get("channel"),
            "contact_ref": contact.get("contact_ref"),
            "staffed_window": contact.get("staffed_window"),
            "time_zone": contact.get("time_zone"),
            "attested": contact.get("attested")}


def iso_now(at=None) -> str:
    from .util import iso_z
    return iso_z(at or now_dt())


def field_string(key: str, locale: str = DEFAULT_LOCALE) -> str:
    return STRINGS[key][locale]


def _duty_contact(store: Store, at=None) -> dict:
    """The staffed contact survives a disconnection: it comes from the roster."""
    found = find_contact(store, at)
    if found["available"]:
        contact = found["contact"]
        return {"available": True, "group_key": contact["group_key"],
                "group_label": contact["group_label"],
                "display_name": contact["display_name"],
                "channel": contact["channel"],
                "contact_ref": contact["contact_ref"],
                "staffed_window": contact["staffed_window"],
                "find_contact": found}
    opening = next((step for step in found["steps"]
                    if step["step"] == "next_window" and step.get("found")), None)
    return {"available": False,
            # "Nobody is staffed" is not the same as "you cannot find anyone":
            # the next window is a contact the user can still reach.
            "next": ({"opens_at": opening["opens_at"],
                      "opens_at_local": opening["opens_at_local"],
                      "window": opening["window"],
                      "contact": opening["contact"]} if opening else None),
            "escalation_groups": found["escalation_groups"],
            "find_contact": found}


def receipt(store: Store, actor: Actor, batch_id, *, locale=DEFAULT_LOCALE,
            online=True, revision_id=None, at=None) -> dict:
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
    duty = _duty_contact(store, at=at)
    channels = channels_report(store, locale=locale)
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
        # Offline, the status is a *record*, not a claim about now: it keeps its
        # value so the reader knows what was recorded, and loses every mark that
        # would let it read as current permission (A21).
        "status_is_current": online,
        "status_state": "CURRENT" if online else "RECORDED_ONLY",
        "status_as_recorded_at": rendered_at if not online else None,
        "recorded_status": leading,
        "withdrawn_offline": [entry["field"] for entry in
                              CACHE_CONTRACT["withdrawn_offline"]] if not online
                             else [],
        "basis_label": view.get("basis_label"),
        "permission_indicators": permission,
        "permission_withheld": withheld,
        "permission_claim": {"claimable": bool(permission),
                             "reason": withheld},
        "duty_contact": duty,
        "find_contact": duty["find_contact"],
        "offline_bundle": offline_bundle_ref(store, batch_id),
        # A list for the screen, plus the block with dates/versions/staleness.
        "official_channels": channels["items"],
        "official_channel_report": channels,
        "cache_contract": CACHE_CONTRACT,
        "rendered_at": rendered_at,
        "rendered_at_ist": render_ist(rendered_at),
        "never_grants_permission": catalogue["not_authority"],
    }


# -------------------------------------------------------- offline bundle --
def _bundle_payload(store: Store, actor: Actor, batch_ids, *, locales,
                    at=None) -> dict:
    """What a device is given before it goes offline — and never permission.

    A21 is a statement about what may still be on the screen after the drop, so
    the answer has to be a thing that was issued, not a rule applied later.  The
    payload is built from the *recorded* side of the receipt only: identity,
    quantity, window, locale strings, the duty contact and the official
    channels.  No permission indicator is copied, because a cached indicator is
    exactly the thing A21 says must disappear.
    """
    at_dt = _instant(at)
    locales = list(locales)
    unknown = [code for code in locales if code not in LOCALES]
    if unknown:
        raise validation("locale is not supported.", code="LOCALE_UNSUPPORTED",
                         allowed=list(LOCALES), rejected=unknown)
    receipts = []
    for batch_id in batch_ids:
        batch = store.q1("SELECT * FROM batches WHERE id=?", (batch_id,))
        if batch is None:
            raise concealed_not_found()
        view = status.compute_status(store, actor, batch_id)
        receipts.append({
            "batch_id": batch_id,
            "revision_id": view.get("revision_id"),
            "revision_no": view.get("revision_no"),
            "recorded_status": view.get("status"),
            "status_as_recorded_at": iso_now(at_dt),
            "strings": {code: strings(code) for code in locales},
            "locales": list(locales),
            "duty_contact": _duty_contact(store, at=at_dt),
            "official_channels": channels_report(store),
            "never_grants_permission": strings(locales[0])["not_authority"],
        })
    payload = {"receipts": receipts,
               "cache_contract": CACHE_CONTRACT,
               "issued_for_locales": list(locales),
               "built_at": iso_now(at_dt)}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return {"payload": payload,
            "digest": "sha256:" + _digest(text)}


def _digest(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def issue_offline_bundle(store: Store, actor: Actor, *, batch_ids, locales,
                         at=None, expires_in_minutes=None) -> dict:
    """Issue a device bundle: the offline half of the receipt, pinned by digest."""
    auth.check_action(store, actor, "field_admin")
    if not batch_ids:
        raise missing_basis("batch_ids")
    batch_ids = list(dict.fromkeys(batch_ids))
    minutes = int(expires_in_minutes or
                  CACHE_CONTRACT["expires_after_minutes"])
    if minutes <= 0:
        raise validation("expires_in_minutes must be positive.")
    issued_at = _instant(at)
    from datetime import timedelta
    expires_at = iso_z(issued_at + timedelta(minutes=minutes))
    built = _bundle_payload(store, actor, batch_ids, locales=locales,
                            at=iso_z(issued_at))
    project_ids = {row["project_id"] for row in
                   store.q("SELECT project_id FROM batches WHERE id IN (%s)"
                           % ",".join("?" * len(batch_ids)), tuple(batch_ids))}
    if len(project_ids) != 1:
        raise validation("a bundle covers batches from exactly one project.",
                         code="BUNDLE_SPAN", project_ids=sorted(project_ids))
    project_id = project_ids.pop()
    bundle_id = new_id("BND")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO field_offline_bundles(id,project_id,batch_ids_json,"
            "organisation_id,issued_by_person,locales_json,as_of,expires_at,"
            "digest,payload_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (bundle_id, project_id, json.dumps(batch_ids), actor.acting_org_id,
             actor.person_id, json.dumps(built["payload"]["issued_for_locales"]),
             built["payload"]["built_at"], expires_at, built["digest"],
             json.dumps(built["payload"], sort_keys=True), now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="FIELD_OFFLINE_BUNDLE_ISSUED",
            entity_type="field_offline_bundle", entity_id=bundle_id,
            payload={"batch_ids": batch_ids,
                     "locales": built["payload"]["issued_for_locales"],
                     "expires_at": expires_at, "digest": built["digest"]})
    return _bundle_view(store.q1("SELECT * FROM field_offline_bundles "
                                 "WHERE id=?", (bundle_id,)))


def _bundle_view(row) -> dict:
    payload = json.loads(row["payload_json"] or "{}")
    return {"bundle_id": row["id"], "project_id": row["project_id"],
            "batch_ids": json.loads(row["batch_ids_json"] or "[]"),
            "organisation_id": row["organisation_id"],
            "issued_by_person": row["issued_by_person"],
            "locales": json.loads(row["locales_json"] or "[]"),
            "as_of": row["as_of"], "expires_at": row["expires_at"],
            "digest": row["digest"],
            "created_at": row["created_at"],
            "payload": payload,
            "carries_permission": any(
                "permission_indicators" in receipt or "status" in receipt
                for receipt in payload.get("receipts", []))}


def verify_offline_bundle(store: Store, actor: Actor, *, bundle_id,
                          digest=None) -> dict:
    """Re-check a device's bundle against what was issued, and say what it lost."""
    auth.check_action(store, actor, "field_admin")
    row = store.q1("SELECT * FROM field_offline_bundles WHERE id=?",
                   (bundle_id,))
    if row is None:
        raise concealed_not_found()
    payload = json.loads(row["payload_json"] or "{}")
    recomputed = "sha256:" + _digest(
        json.dumps(payload, sort_keys=True, separators=(",", ":")))
    expires = parse_instant(row["expires_at"], "expires_at")
    expired = now_dt() > expires
    supplied_ok = None if digest is None else (digest == recomputed)
    return {"bundle_id": bundle_id,
            "digest_matches_record": recomputed == row["digest"],
            "digest_matches_supplied": supplied_ok,
            "expired": expired,
            "expires_at": row["expires_at"],
            "usable": (recomputed == row["digest"] and not expired
                       and supplied_ok is not False),
            "carries_permission": any(
                "permission_indicators" in receipt or "status" in receipt
                for receipt in payload.get("receipts", [])),
            "withdrawn_offline": [entry["field"] for entry in
                                  CACHE_CONTRACT["withdrawn_offline"]],
            "rule": ("A bundle is the recorded half of the receipt.  Verifying "
                     "it never turns a recorded status into current permission; "
                     "an expired or altered bundle is refused, not downgraded.")}


def offline_bundle_ref(store: Store, batch_id) -> dict | None:
    """The most recent bundle covering this batch, if the device has one."""
    for row in store.q("SELECT * FROM field_offline_bundles "
                       "ORDER BY created_at DESC, id DESC"):
        if batch_id in json.loads(row["batch_ids_json"] or "[]"):
            return {"bundle_id": row["id"], "digest": row["digest"],
                    "as_of": row["as_of"], "expires_at": row["expires_at"],
                    "locales": json.loads(row["locales_json"] or "[]")}
    return None


# -------------------------------------------------------- participation --
def _batch_facts(store: Store, batch_id) -> dict:
    sealed = store.q1(
        "SELECT s.id, s.revision_id, s.sealed_at, s.created_at FROM submissions s "
        "JOIN batch_revisions r ON r.id=s.revision_id WHERE r.batch_id=? "
        "ORDER BY s.created_at DESC", (batch_id,))
    verified = store.q(
        "SELECT d.id, d.revision_id, d.intent, d.is_authorisation, d.created_at "
        "FROM decisions d JOIN batch_revisions r ON r.id=d.revision_id "
        "WHERE r.batch_id=? AND d.verification_status='verified'",
        (batch_id,))
    declarations = store.q(
        "SELECT d.id FROM batch_declarations d JOIN batch_revisions r "
        "ON r.id=d.revision_id WHERE r.batch_id=?", (batch_id,))
    observed = store.q(
        "SELECT e.id FROM execution_reports e WHERE e.batch_id=?", (batch_id,))
    # Evidence an outside party uploaded: linked to this batch either by
    # revision or through an evidence file on it.  A21: this is evidence, never
    # a participation mode, so it is counted separately and named as excluded.
    letters = store.q(
        "SELECT a.id, a.artefact_kind FROM signed_artefacts a WHERE "
        "a.batch_revision_id IN (SELECT id FROM batch_revisions "
        "WHERE batch_id=?) OR a.evidence_file_id IN (SELECT id FROM "
        "evidence_files WHERE batch_revision_id IN (SELECT id FROM "
        "batch_revisions WHERE batch_id=?))", (batch_id, batch_id))
    # Only a *verified authorisation* is a joint act.  A verified RECEIPT or
    # REFUSAL decision is a decision on the case, not an authorisation of it,
    # and counting it would inflate the joint figure the PRD asks to report.
    authorisations = [row for row in verified if row["is_authorisation"]]
    return {"sealed": bool(sealed),
            "sealed_revision": sealed["revision_id"] if sealed else None,
            "sealed_at": (sealed["sealed_at"] or sealed["created_at"])
                         if sealed else None,
            "verified_decisions": len(verified),
            "authorisation_decisions": len(authorisations),
            "authorisation_revisions": {row["revision_id"]
                                        for row in authorisations},
            "authorisation_decided_at": {row["revision_id"]: row["created_at"]
                                         for row in authorisations},
            "non_authorising_decisions": sorted(
                row["id"] for row in verified if not row["is_authorisation"]),
            "decision_revisions": {row["revision_id"] for row in verified},
            "declarations": len(declarations), "observations": len(observed),
            "artefacts": len(letters),
            "excluded_artefacts": [{"artefact_id": row["id"],
                                    "artefact_kind": row["artefact_kind"],
                                    "counted": False,
                                    "reason": ("An uploaded artefact is "
                                               "evidence of a statement; it is "
                                               "not a joint act on this "
                                               "revision.")}
                                   for row in letters]}


def mode_for(facts: dict) -> str:
    """The participation a case actually evidences.

    A21: jointly signed means a sealed revision *and* a verified authorisation
    decision recorded against exactly that revision.  Anything else — including
    an uploaded receiver letter — cannot lift a case into it.
    """
    if (facts["sealed"]
            and facts["sealed_revision"] in facts["authorisation_revisions"]):
        return "jointly_signed"
    if facts["sealed"] or facts["declarations"]:
        return "attested_only"
    if facts["observations"]:
        return "observed_only"
    return "unconfirmed"


def mode_rules() -> dict:
    """The counted rule, stated once so the report, the receipt and the tests
    cannot drift: what makes a case jointly signed, and what never does."""
    return {
        "jointly_signed": {
            "requires": ["sealed_revision", "verified_authorisation_decision",
                         "decision.revision_id == sealed_revision"],
            "decision_intents": ["EXTERNAL_AUTHORISATION"],
            "verification_status": "verified",
        },
        "attested_only": {"requires": ["sealed_revision or declaration"]},
        "observed_only": {"requires": ["execution_report"]},
        "unconfirmed": {"requires": []},
        "never_counts": {
            "uploads": ("A signed letter uploaded as evidence is recorded and "
                        "reported as an excluded artefact; it does not "
                        "increase the jointly signed count."),
            "unverified_decisions": "Pending or rejected decisions never count.",
            "non_authorising_intents": ("A verified RECEIPT, REQUEST_CHANGES or "
                                        "REFUSAL decision is a decision, not an "
                                        "authorisation."),
            "other_revisions": ("A verified authorisation on a different "
                                "revision of the same batch is not a signature "
                                "on the sealed one."),
        },
    }


def _hours_between(start, end) -> float | None:
    if not start or not end:
        return None
    try:
        return round((parse_instant(end, "end")
                      - parse_instant(start, "start")).total_seconds() / 3600.0, 2)
    except Exception:
        return None


def _median(values) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return round((values[middle - 1] + values[middle]) / 2.0, 2)


def participation(store: Store, actor: Actor, project_id, *, at=None) -> dict:
    auth.check_action(store, actor, "search", project_id=project_id)
    project = store.q1("SELECT id FROM projects WHERE id=?", (project_id,))
    if project is None:
        raise concealed_not_found()
    rows = []
    counts = {mode: 0 for mode, _ in PARTICIPATION_MODES}
    times = {mode: [] for mode, _ in PARTICIPATION_MODES}
    excluded = []
    for batch in store.q("SELECT id FROM batches WHERE project_id=? "
                         "ORDER BY id", (project_id,)):
        facts = _batch_facts(store, batch["id"])
        mode = mode_for(facts)
        counts[mode] += 1
        decided = facts["authorisation_decided_at"].get(facts["sealed_revision"])
        hours = _hours_between(facts["sealed_at"], decided) \
            if mode == "jointly_signed" else None
        if hours is not None:
            times[mode].append(hours)
        for letter in facts["excluded_artefacts"]:
            excluded.append(dict(letter, batch_id=batch["id"]))
        rows.append({"batch_id": batch["id"], "mode": mode,
                     "sealed": facts["sealed"],
                     "sealed_revision": facts["sealed_revision"],
                     "sealed_at": facts["sealed_at"],
                     "counted_revision": facts["sealed_revision"]
                                        if mode == "jointly_signed" else None,
                     "verified_decisions": facts["verified_decisions"],
                     "authorisation_decisions": facts["authorisation_decisions"],
                     "non_authorising_decisions":
                         facts["non_authorising_decisions"],
                     "declarations": facts["declarations"],
                     "observations": facts["observations"],
                     "uploaded_artefacts": facts["artefacts"],
                     "excluded_artefacts": facts["excluded_artefacts"],
                     "hours_to_decision": hours})
    return {
        "project_id": project_id,
        "counts": counts,
        "items": rows,
        "modes": [{"mode": mode, "meaning": meaning}
                  for mode, meaning in PARTICIPATION_MODES],
        "counted_rule": mode_rules()["jointly_signed"],
        "rules": mode_rules(),
        # A21: an uploaded letter is evidence, not a joint act.
        "uploads_do_not_count": True,
        "uploaded_artefacts": sum(row["uploaded_artefacts"] for row in rows),
        "excluded_artefacts": excluded,
        "excluded_upload_count": len(excluded),
        "counted_revisions": [row["counted_revision"] for row in rows
                              if row["counted_revision"]],
        "performance": performance_from_rows(rows, counts, times),
        "summary": (f"{counts['jointly_signed']} jointly signed, "
                    f"{counts['attested_only']} attested only, "
                    f"{counts['observed_only']} observed only, "
                    f"{counts['unconfirmed']} unconfirmed; "
                    f"{sum(row['uploaded_artefacts'] for row in rows)} uploaded "
                    f"artefact(s) counted as evidence, none as a joint act."),
        "generated_at": now_iso(),
        "as_of": iso_now(at),
    }


def performance_from_rows(rows, counts, times) -> dict:
    """Performance **by participation mode**, not just a head count.

    The PRD asks for performance reporting by mode because a headline "82% of
    cases joint" hides which mode the remaining 18% sit in, and hides that the
    modes are not equally fast: a jointly signed case needs an external party to
    act, so it is slower than an attested-only one by design.  Reporting only a
    count invites the reader to blame the field for that difference.
    """
    total = len(rows) or 1
    per_mode = {}
    for mode, meaning in PARTICIPATION_MODES:
        hours = times.get(mode, [])
        per_mode[mode] = {
            "mode": mode,
            "meaning": meaning,
            "cases": counts[mode],
            "share": round(counts[mode] / total, 4),
            "with_sealed_revision": sum(1 for row in rows
                                        if row["mode"] == mode and row["sealed"]),
            "with_verified_authorisation": sum(
                1 for row in rows if row["mode"] == mode
                and row["authorisation_decisions"]),
            "median_hours_seal_to_decision": _median(hours),
            "measured_cases": len(hours),
            "needs_external_action": mode == "jointly_signed",
        }
    measured = [(mode, entry["median_hours_seal_to_decision"])
                for mode, entry in per_mode.items()
                if entry["median_hours_seal_to_decision"] is not None]
    slowest = max(measured, key=lambda item: item[1])[0] if measured else None
    fastest = min(measured, key=lambda item: item[1])[0] if measured else None
    return {
        "by_mode": per_mode,
        "cases": len(rows),
        "excluded_uploads": sum(row["uploaded_artefacts"] for row in rows),
        "not_counted_as_participation": {
            "uploads": sum(row["uploaded_artefacts"] for row in rows),
            "unverified_or_non_authorising_decisions": sum(
                len(row["non_authorising_decisions"]) for row in rows),
        },
        "slowest_mode": slowest,
        "fastest_mode": fastest,
        "note": ("Median hours run from the seal on the counted revision to the "
                 "verified authorisation decision on that same revision; a mode "
                 "with no measured case reports null rather than zero."),
    }


# ------------------------------------------------------- A21 acceptance --
def _seed_jointly_signed_case(store: Store, actor: Actor, project_id) -> dict:
    """A case that genuinely is jointly signed: seal + verified authorisation."""
    from . import cases, projects, signing, submissions
    from .seed import EPC_ORG, ISSUER_ORG
    projects.set_party(store, actor, project_id, "ehs_lead", {
        "organisation_id": EPC_ORG,
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    projects.set_party(store, actor, project_id, "consent_holder", {
        "organisation_id": "ORG-DEV-DEMO",
        "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
        "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    batch = cases.create_batch(store, actor, project_id=project_id,
                               opening_litres_raw="12 kL", opening_state="measured")
    revision_id = batch["revisions"][0]["id"]
    cases.set_quantity(store, actor, revision_id=revision_id, raw="12 kL",
                       state="measured",
                       measurement_source="Tank gauge (fictional)")
    cases.set_declaration_assertion(store, actor, revision_id=revision_id,
                                    assertion="none")
    submissions.seal_revision(store, actor, revision_id=revision_id,
                              destination="Utility review desk (fictional)")
    decision = signing.record_decision(
        store, actor, revision_id=revision_id, intent="EXTERNAL_AUTHORISATION",
        issuer_org_id=ISSUER_ORG, external_ref="EXT-A21 (fictional)")
    return {"batch": batch, "revision_id": revision_id,
            "decision_id": decision["id"]}


def a21_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """Replay A21 end-to-end and report each acceptance line as it is met."""
    from . import signing
    from .seed import EPC_ORG
    project_id = project_id or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    seeded_batch = store.q1("SELECT id FROM batches WHERE project_id=? "
                            "ORDER BY id LIMIT 1", (project_id,))["id"]

    # 1. comprehension: Marathi renders wholly in mr-IN, and a locale that is
    #    absent is refused with the allowed list rather than half-translated.
    mr = receipt(store, actor, seeded_batch, locale="mr-IN")
    english_leaks = [key for key, value in mr["strings"].items()
                     if value and not _is_localised(value)]
    unsupported = None
    try:
        receipt(store, actor, seeded_batch, locale="ta-IN")
    except ApiError as exc:
        unsupported = {"code": exc.code, "allowed": exc.extra.get("allowed")}

    # 2. offline withdraws every permission indicator, online may show one.
    online = receipt(store, actor, seeded_batch, locale="en-IN", online=True)
    offline = receipt(store, actor, seeded_batch, locale="mr-IN", online=False)

    # 3. the duty contact is found from the roster, including at an hour when
    #    nobody is staffed — the answer is the next window, not "unavailable".
    contact_now = find_contact(store, at="2026-12-27T10:00:00+05:30")
    quiet = _quiet_hour(store)
    contact_quiet = _closed_roster_probe(store, quiet)

    # 4. official-channel references are issuer + reference, dated and versioned.
    channel = declare_channel(
        store, actor, purpose="notification", channel="portal",
        reference="State pollution board notice PCB/A21 (fictional)",
        issued_by_org=EPC_ORG,
        labels={"en-IN": "State pollution board notice (fictional)",
                "mr-IN": "राज्य प्रदूषण मंडळ सूचना (काल्पनिक)"},
        checked_at="2026-12-01T00:00:00Z")
    repeat = declare_channel(
        store, actor, purpose="notification", channel="portal",
        reference="State pollution board notice PCB/A21 (fictional)",
        issued_by_org=EPC_ORG,
        labels={"en-IN": "State pollution board notice (fictional)",
                "mr-IN": "राज्य प्रदूषण मंडळ सूचना (काल्पनिक)"},
        checked_at="2026-12-01T00:00:00Z")

    # 5 + 6. performance by mode, and an uploaded letter that changes nothing.
    joint = _seed_jointly_signed_case(store, actor, project_id)
    signing.verify_decision(store, _verifier(store), joint["decision_id"])
    before = participation(store, actor, project_id)
    before_counts = dict(before["counts"])
    uploaded = _upload_letter(store, joint["revision_id"])
    after = participation(store, actor, project_id)

    # 7. the bundle a device was issued carries no permission, and an expired
    #    one is refused rather than downgraded.
    bundle = issue_offline_bundle(store, actor, batch_ids=[seeded_batch],
                                  locales=["mr-IN", "en-IN"])
    verified = verify_offline_bundle(store, actor, bundle_id=bundle["bundle_id"],
                                     digest=bundle["digest"])
    stale_bundle = issue_offline_bundle(store, actor, batch_ids=[seeded_batch],
                                        locales=["mr-IN"], at="2026-01-01T00:00:00Z")
    stale_verified = verify_offline_bundle(store, actor,
                                           bundle_id=stale_bundle["bundle_id"])

    checks = {
        "marathi_receipt_is_wholly_mr_IN": not english_leaks
        and mr["locale"] == "mr-IN",
        "unsupported_locale_is_refused_with_allowed": (
            unsupported or {}).get("code") == "LOCALE_UNSUPPORTED",
        "offline_withdraws_every_permission_indicator":
            offline["permission_indicators"] == []
            and bool(offline["permission_withheld"]),
        "offline_marks_the_status_as_recorded_only":
            offline["status_state"] == "RECORDED_ONLY"
            and offline["status_is_current"] is False and offline["stale"],
        "online_positive_status_may_show_one_indicator":
            len(online["permission_indicators"]) <= 1,
        "duty_contact_is_locatable_offline":
            offline["duty_contact"]["available"]
            and offline["find_contact"]["order"][0] == "staffed_now",
        "duty_contact_is_locatable_outside_staffed_hours":
            not contact_quiet["available"]
            and any(step["step"] == "next_window" and step["found"]
                    for step in contact_quiet["steps"]),
        "official_channel_is_issuer_reference_version_date":
            bool(channel["issued_by_org"]) and bool(channel["reference"])
            and channel["version"] >= 1 and bool(channel["checked_at"]),
        "official_channel_is_versioned_on_redeclaration":
            repeat["version"] == channel["version"] + 1,
        "participation_is_reported_by_mode": set(after["performance"]["by_mode"])
            == {mode for mode, _ in PARTICIPATION_MODES},
        "an_uploaded_letter_does_not_increase_the_jointly_signed_count":
            after["counts"]["jointly_signed"] == before_counts["jointly_signed"]
            and after["counts"]["jointly_signed"] == 1
            and after["excluded_upload_count"] > before["excluded_upload_count"],
        "the_excluded_upload_is_named_not_merely_uncounted":
            any(item["artefact_id"] == uploaded
                for item in after["excluded_artefacts"]),
        "a_bundle_carries_no_permission": bundle["carries_permission"] is False,
        "a_bundle_verifies_against_what_was_issued":
            verified["usable"] and verified["digest_matches_record"],
        "an_expired_bundle_is_refused": stale_verified["expired"]
            and not stale_verified["usable"],
    }
    return {
        "checks": checks,
        "passed": all(checks.values()),
        "failed": sorted(key for key, value in checks.items() if not value),
        "receipt_locale": mr["locale"],
        "english_leaks": english_leaks,
        "unsupported_locale": unsupported,
        "offline": {key: offline[key] for key in
                    ("status_state", "permission_indicators", "stale")},
        "quiet_hour": quiet,
        "contact_outside_hours": [step["step"] for step in contact_quiet["steps"]
                                  if step.get("found")],
        "counts_before": before_counts,
        "counts_after": after["counts"],
        "excluded_uploads": after["excluded_upload_count"],
        "performance": after["performance"]["by_mode"],
        "summary": ("A21 holds: the offline screen shows no permission, names "
                    "the contact it can still reach, and an uploaded letter "
                    "changes no participation mode."
                    if all(checks.values()) else
                    "A21 does not hold; see the failed checks."),
    }


def _is_localised(value: str) -> bool:
    """A Devanagari string is localised; an ASCII-only value is not (for mr-IN)."""
    import re as _re
    return bool(_re.search(r"[\u0900-\u097F]", value))


def _quiet_hour(store: Store) -> str:  # pragma: no cover - used by the replay
    """An instant at which no seeded contact is staffed, or the seed's own hour."""
    for hour in range(24):
        moment = f"2026-12-27T{hour:02d}:15:00+05:30"
        if not find_contact(store, at=moment)["available"]:
            return moment
    return "2026-12-27T23:30:00+05:30"


def _closed_roster_probe(store: Store, at: str) -> dict:  # pragma: no cover
    """Find the contact when the roster is *closed*, then put the roster back.

    The seeded roster includes a 24-hour duty portal, which is the right
    production answer and therefore never produces an unstaffed moment.  To show
    the fallback works, the replay narrows every active window to 09:00–18:00 for
    the duration of one lookup and restores the rows afterwards — no other code
    path is stubbed.
    """
    rows = store.q("SELECT id, staffed_from, staffed_to FROM operations_contacts "
                   "WHERE status='active'")
    narrowed = rows
    try:
        with store.tx() as conn:
            for row in narrowed:
                conn.execute("UPDATE operations_contacts SET staffed_from=?, "
                             "staffed_to=? WHERE id=?",
                             ("09:00", "18:00", row["id"]))
        found = find_contact(store, at=at)
        found["roster_narrowed"] = [row["id"] for row in narrowed]
        return found
    finally:
        with store.tx() as conn:
            for row in narrowed:
                conn.execute("UPDATE operations_contacts SET staffed_from=?, "
                             "staffed_to=? WHERE id=?",
                             (row["staffed_from"], row["staffed_to"], row["id"]))


def _verifier(store: Store):  # pragma: no cover - used by the replay
    from . import auth as authsvc
    from .seed import KABIR
    org = store.q1("SELECT organisation_id FROM memberships WHERE "
                   "person_id=? AND status='active' ORDER BY organisation_id",
                   (KABIR,))["organisation_id"]
    session = authsvc.create_session(store, person_id=KABIR, acting_org_id=org,
                                     mfa_verified=True)
    return authsvc.actor_from_token(store, session["token"])


def _upload_letter(store: Store, revision_id) -> str:  # pragma: no cover
    """An outside party uploads a receiver letter — evidence, not an act."""
    from .seed import EPC_ORG, FARAH
    artefact_id = new_id("ART")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO signed_artefacts(id,artefact_kind,issuer_org_id,"
            "issuer_ref,recorder_person_id,recorder_org_id,raw_digest,"
            "media_type,provider_ref,certificate_chain_digest,device_facts,"
            "validation_status,content_blob,batch_revision_id,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (artefact_id, "PARTY_ATTESTATION", "ORG-UTIL-DEMO",
             "Receiver letter RL-A21 (fictional)", FARAH, EPC_ORG, "0" * 64,
             "application/pdf", "", "", "unknown", "pending", "letter",
             revision_id, now_iso()))
    return artefact_id


# ---------------------------------------------------------------------- CLI --
def _print_a21(result: dict) -> None:  # pragma: no cover - used by the CLI
    for key, value in result["checks"].items():
        print(f"{'PASS' if value else 'FAIL'}  {key}")
    print("locale:", result["receipt_locale"],
          "| english leaks:", result["english_leaks"] or "none")
    print("offline:", result["offline"])
    print("quiet hour:", result["quiet_hour"], "-> steps that found someone:",
          " -> ".join(result["contact_outside_hours"]))
    print("counts before:", result["counts_before"],
          "| after:", result["counts_after"])
    print("excluded uploads:", result["excluded_uploads"])
    for mode, entry in result["performance"].items():
        median = entry["median_hours_seal_to_decision"]
        shown = "not measured" if median is None else f"{median}h"
        print(f"  {mode:<15} cases {entry['cases']} "
              f"share {entry['share']:.0%} median {shown} "
              f"({entry['measured_cases']} measured)")
    print("result:", result["summary"])


def _cli(argv=None) -> int:  # pragma: no cover - used by the CLI
    import argparse

    parser = argparse.ArgumentParser(prog="python3 -m app.field")
    parser.add_argument("command", nargs="?", default="a21",
                        choices=["a21", "locales", "channels"])
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    parser.add_argument("--project", default=None)
    parser.add_argument("--json", action="store_true")
    parser.epilog = ("`a21` replays the acceptance sequence; pass --db :memory: "
                     "for a throwaway run.")
    args = parser.parse_args(argv)
    if args.db == "data/pilot.db":
        # Every PR-40 command is a diagnostic over the seeded catalogue; none of
        # them writes to the pilot, and a replay from zero must not read it.
        args.db = ":memory:"
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db)
    seed_demo(store)
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=args.org, mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    if args.command == "locales":
        out = catalogue_report()
    elif args.command == "channels":
        out = channels_report(store)
    else:
        out = a21_replay(store, actor, args.project)
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0 if out.get("passed", True) else 3
    if args.command == "a21":
        _print_a21(out)
    elif args.command == "locales":
        for code, entry in out["locales"].items():
            print(f"{code:<6} {entry['label']:<12} renderable "
                  f"{entry['renderable']} ({entry['screen_keys']} keys)")
    else:
        for item in out["items"]:
            print(f"{item['purpose']:<13} {item['channel']:<8} v{item['version']} "
                  f"{item['checked_at']} stale={item['stale']} "
                  f"{item['reference']}")
    return 0 if out.get("passed", True) else 3


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
