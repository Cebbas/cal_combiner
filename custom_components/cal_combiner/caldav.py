"""A minimal CalDAV server for two-way sync from apps that support it.

Google Calendar has no "add external CalDAV account" feature in any of its
apps (web, iOS, Android) - it can only subscribe read-only to the ICS feed
(see http.py) or import a static .ics once. That's a Google product
limitation with no workaround. Apple Calendar (macOS/iOS), Thunderbird, and
Android via DAVx5 all support adding a real CalDAV account, which is what
this gives them: create/edit/delete straight from the calendar app.

Implements the practical subset of RFC 4791 those clients actually exercise:
OPTIONS, PROPFIND (a fixed, generous property set rather than full dynamic
per-request negotiation - clients tolerate extra properties they didn't ask
for, and this avoids writing a general-purpose property-request parser),
REPORT calendar-query (a full listing; sync-collection is a possible later
addition - see IDEAS.md), and GET/PUT/DELETE for individual object
resources.

Resource model: ONE account for the whole integration, not one per merged
calendar. `/api/cal_combiner/dav` is the principal and calendar-home-set;
PROPFIND depth 1 on it lists every merged calendar the user has opted into
exposing (see the settings store below) as a child collection at
`/api/cal_combiner/dav/{entry_id}`, which is otherwise a normal
single-calendar collection exactly like earlier versions of this file
exposed at the top level. This matches how every real CalDAV account works
(one login, many calendars) instead of forcing one CalDAV account per
Cal Combiner calendar. Each event uid becomes an object resource at
`.../dav/{entry_id}/{quoted-uid}.ics`.

For the calendar's own store, a recurring event's master VEVENT and any
single-occurrence overrides are bundled as multiple VEVENTs sharing one uid
in one resource - that's how iCalendar actually represents recurrence, not
one resource per occurrence. Events merged in from external source calendars
are exposed too (read, and edits are forwarded to the real source, reusing
the exact routing `calendar.py` already uses for Home Assistant's own
dashboard) as flat one-off resources - one per occurrence, since sources
hand their events to us pre-expanded. Each occurrence's uid carries its
recurrence_id (calendar._external_uid), so occurrences never share a
resource and an edit/delete reaches exactly that occurrence in the source.

Auth is HTTP Basic (any username, one shared password for the whole account,
stored below) since that's the literal username/password form Apple
Calendar's "Other -> Add CalDAV Account" dialog and DAVx5 require - there's
no "paste a secret URL" flow like webcal subscription for CalDAV account
setup.

A Home Assistant access token (`Authorization: Bearer ...`) belonging to an
admin user is accepted too - such a token already grants full control of
Home Assistant, so this opens nothing new, but it lets scripts and
diagnostics talk to the server without knowing the CalDAV password.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta
import hashlib
import hmac
import logging
import re
import secrets
from typing import Any
from urllib.parse import quote, unquote
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from aiohttp import hdrs, web
from icalendar import Calendar
from icalendar import Event as ICalEvent

from homeassistant.components.calendar import CalendarEvent
from homeassistant.components.http import KEY_AUTHENTICATED, KEY_HASS, KEY_HASS_USER
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .calendar import _parse_merged_uid, delete_event, fetch_merged_events, update_event
from .const import CONF_FILTERS, CONF_NAME, CONF_RENAME, CONF_SOURCES, DOMAIN
from .own_calendar import (
    OwnCalendarStore,
    _as_datetime,
    _parse as parse_dt,
    occurrence_key,
    recurrence_start,
)

_LOGGER = logging.getLogger(__name__)
# Log every CalDAV request (info level) out of the box, so a sync problem can be
# read from the log without first changing the log level - that change is lost
# on every restart. An explicit `logger:` setting for this module still wins.
if _LOGGER.level == logging.NOTSET:
    _LOGGER.setLevel(logging.INFO)
_REGISTERED = "cal_combiner_caldav_registered"

BASE_PATH = "/api/cal_combiner/dav"
COLLECTION_PATH = "/api/cal_combiner/dav/{entry_id}"
OBJECT_PATH = "/api/cal_combiner/dav/{entry_id}/{uid}.ics"

# How far to look when a request carries no explicit time-range (a plain GET
# on one resource, or a REPORT/PROPFIND without a parseable filter).
#
# PROPFIND depth 1 (handle_propfind) hits this on every single client poll -
# it's how a client without sync-collection support notices additions/
# removals, and unlike REPORT it never carries a client-chosen time-range to
# narrow the window itself. Each such call re-fetches every external source
# live (see fetch_merged_events), so a wide window here means real per-source
# API latency on every poll, multiplied by every exposed calendar - wide
# enough (the previous 400/730 days) to make many-calendar setups time out
# client-side ("Kunde inte uppdatera kalendrar" on iOS) rather than an
# actual protocol requirement: clients that want a specific range already
# ask for one via REPORT's time-range filter.
_LOOKUP_PAST = timedelta(days=90)
_LOOKUP_FUTURE = timedelta(days=365)

DAV_NS = "DAV:"
CALDAV_NS = "urn:ietf:params:xml:ns:caldav"
CS_NS = "http://calendarserver.org/ns/"
APPLE_NS = "http://apple.com/ns/ical/"

STORAGE_VERSION = 1
_SETTINGS_KEY = f"{DOMAIN}_caldav_server"


# ---- server-wide settings (shared password + which calendars are exposed) ----


def _settings_store(hass: HomeAssistant) -> Store:
    return Store(hass, STORAGE_VERSION, _SETTINGS_KEY)


async def _load_settings(hass: HomeAssistant) -> dict:
    data = await _settings_store(hass).async_load()
    if not data:
        data = {"token": secrets.token_urlsafe(24), "included": [], "known": []}
    data.setdefault("token", secrets.token_urlsafe(24))
    data.setdefault("included", [])
    data.setdefault("known", [])
    data.setdefault("props", {})
    return data


async def async_get_settings(hass: HomeAssistant) -> dict:
    """Full settings dict: {"token", "included" (entry_ids), "known" (entry_ids ever seen)}."""
    return await _load_settings(hass)


async def async_ensure_entry_known(hass: HomeAssistant, entry_id: str) -> None:
    """First time a merged calendar is set up, expose it via CalDAV by default.

    Later removals from the "included" list (done explicitly in the Server
    tab) are respected on every subsequent reload/restart, since we only
    default-include a calendar the very first time we ever see its entry_id.
    """
    data = await _load_settings(hass)
    if entry_id in data["known"]:
        return
    data["known"].append(entry_id)
    if entry_id not in data["included"]:
        data["included"].append(entry_id)
    await _settings_store(hass).async_save(data)


async def async_get_color(hass: HomeAssistant, entry_id: str) -> str | None:
    """The calendar's color as #RRGGBB (set in the panel or by a CalDAV client)."""
    data = await _load_settings(hass)
    color = data["props"].get(entry_id, {}).get("calendar-color")
    return color[:7].upper() if color else None


async def async_set_color(hass: HomeAssistant, entry_id: str, color: str | None) -> None:
    """Set (#RRGGBB) or clear the color served to CalDAV clients as calendar-color."""
    data = await _load_settings(hass)
    props = data["props"].setdefault(entry_id, {})
    if color:
        # Apple clients use #RRGGBBAA; keep the alpha they already sent if any.
        alpha = (props.get("calendar-color") or "")[7:9] or "FF"
        props["calendar-color"] = color.upper() + alpha
    else:
        props.pop("calendar-color", None)
    await _settings_store(hass).async_save(data)


async def async_set_included(hass: HomeAssistant, included: list[str]) -> None:
    data = await _load_settings(hass)
    data["included"] = included
    await _settings_store(hass).async_save(data)


async def async_forget_entry(hass: HomeAssistant, entry_id: str) -> None:
    """Called when a merged calendar is deleted, to keep the settings tidy."""
    data = await _load_settings(hass)
    changed = False
    if entry_id in data["included"]:
        data["included"].remove(entry_id)
        changed = True
    if entry_id in data["known"]:
        data["known"].remove(entry_id)
        changed = True
    if data.get("props", {}).pop(entry_id, None) is not None:
        changed = True
    if changed:
        await _settings_store(hass).async_save(data)


def caldav_base_url(hass: HomeAssistant) -> str | None:
    """Server URL field for the CalDAV account (one account, many calendars)."""
    from homeassistant.helpers.network import NoURLAvailableError, get_url

    try:
        base_url = get_url(hass, allow_internal=True, allow_ip=True, prefer_external=True)
    except NoURLAvailableError:
        return None
    return f"{base_url}{BASE_PATH}/"


# ---- auth / entry resolution ----


def _entry_data(hass: HomeAssistant, entry_id: str) -> dict | None:
    return hass.data.get(DOMAIN, {}).get(entry_id)


async def _check_auth(request: web.Request, hass: HomeAssistant) -> bool:
    header = request.headers.get(hdrs.AUTHORIZATION, "")
    if header.startswith("Bearer "):
        # Home Assistant's auth middleware has already validated the token
        # (it only sets these keys, never rejects): require an admin user.
        user = request.get(KEY_HASS_USER)
        return bool(request.get(KEY_AUTHENTICATED) and user and user.is_admin)
    if not header.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(header[6:]).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    _username, _, password = decoded.partition(":")
    settings = await async_get_settings(hass)
    token = settings["token"]
    return bool(token) and hmac.compare_digest(password, token)


def _unauthorized() -> web.Response:
    return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="Cal Combiner"'})


async def _authorize_root(request: web.Request):
    """Preamble for the account-level (principal) routes: just checks auth."""
    hass = request.app[KEY_HASS]
    if not await _check_auth(request, hass):
        return _unauthorized()
    return hass


async def _authorize_collection(request: web.Request):
    """Preamble for one calendar's routes: auth + must be an exposed calendar.

    Returns (hass, entry, store) on success, or a web.Response to return as-is.
    """
    hass = request.app[KEY_HASS]
    if not await _check_auth(request, hass):
        return _unauthorized()

    entry_id = request.match_info["entry_id"]
    settings = await async_get_settings(hass)
    if entry_id not in settings["included"]:
        return web.Response(status=404)

    data = _entry_data(hass, entry_id)
    if not data or "own_store" not in data:
        return web.Response(status=404)
    return hass, data["entry"], data["own_store"]


# ---- uid / href helpers ----


def _collection_href(entry_id: str) -> str:
    return COLLECTION_PATH.format(entry_id=entry_id) + "/"


def _object_href(entry_id: str, uid: str) -> str:
    return OBJECT_PATH.format(entry_id=entry_id, uid=quote(uid, safe=""))


def _etag_for_item(item: dict[str, Any]) -> str:
    payload = "|".join(
        str(item.get(k))
        for k in ("uid", "summary", "description", "location", "start", "end", "rrule", "exdates", "overrides")
    )
    return hashlib.sha1(payload.encode()).hexdigest()


def _etag_for_event(ev: CalendarEvent) -> str:
    payload = f"{ev.uid}|{ev.summary}|{ev.start}|{ev.end}|{ev.description}|{ev.location}"
    return hashlib.sha1(payload.encode()).hexdigest()


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


# ---- iCalendar serialization ----


def _ics_dt(value):
    """Normalize an outgoing datetime to UTC before handing it to icalendar.

    A datetime with a fixed-offset tzinfo (e.g. from a CalDAV client's own
    local timezone, once round-tripped through our own storage) has no IANA
    zone name. icalendar then invents a synthetic TZID like "UTC-07:00" with
    no matching VTIMEZONE component - which other clients (including our own
    PUT handler, re-parsing what we just served) can't resolve and silently
    downgrade to a naive/floating time. Converting to UTC ('Z' suffix, no
    TZID needed) sidesteps the ambiguity entirely and is always correct: the
    represented instant is unchanged, and every client already renders it in
    the viewer's own local time regardless of the DTSTART's declared zone.
    date (all-day) values pass through unchanged.
    """
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(dt_util.UTC)
    return value


def _new_ics_event(uid: str) -> ICalEvent:
    vevent = ICalEvent()
    vevent.add("uid", uid)
    # Required by RFC 5545 in every VEVENT; strict clients reject it missing.
    vevent.add("dtstamp", dt_util.utcnow().replace(microsecond=0))
    return vevent


def _own_item_to_ics(item: dict[str, Any]) -> str:
    cal = Calendar()
    cal.add("prodid", "-//Cal Combiner//Home Assistant//")
    cal.add("version", "2.0")

    master_start = parse_dt(item["start"])
    master_end = parse_dt(item["end"])
    rrule = item.get("rrule")

    # A series must be expressed in a named zone: with a UTC (or fixed
    # offset) DTSTART the client expands the RRULE at that offset and every
    # occurrence across a DST switch lands an hour off. One-off events stay
    # in UTC (see _ics_dt). The matching VTIMEZONE is added at the end.
    series_dt = recurrence_start if rrule else _ics_dt

    master = _new_ics_event(item["uid"])
    master.add("summary", item.get("summary") or "")
    master.add("dtstart", series_dt(master_start))
    master.add("dtend", series_dt(master_end))
    if item.get("description"):
        master.add("description", item["description"])
    if item.get("location"):
        master.add("location", item["location"])
    if rrule:
        master.add("rrule", rrule)
        for exd in item.get("exdates") or []:
            # Same zone as DTSTART. handle_put() maps whatever the client
            # echoes back onto the stored key by instant (occurrence_key).
            master.add("exdate", recurrence_start(parse_dt(exd)))
    cal.add_component(master)

    if rrule:
        duration = _as_datetime(master_end) - _as_datetime(master_start)
        for occ_key, override in (item.get("overrides") or {}).items():
            ov = _new_ics_event(item["uid"])
            ov.add("recurrence-id", recurrence_start(parse_dt(occ_key)))
            occ_start = parse_dt(override["start"]) if "start" in override else parse_dt(occ_key)
            occ_end = parse_dt(override["end"]) if "end" in override else occ_start + duration
            ov.add("dtstart", _ics_dt(occ_start))
            ov.add("dtend", _ics_dt(occ_end))
            ov.add("summary", override.get("summary", item.get("summary")) or "")
            description = override.get("description", item.get("description"))
            if description:
                ov.add("description", description)
            location = override.get("location", item.get("location"))
            if location:
                ov.add("location", location)
            cal.add_component(ov)

    if rrule and hasattr(cal, "add_missing_timezones"):
        cal.add_missing_timezones()
    return cal.to_ical().decode("utf-8")


def _external_event_to_ics(ev: CalendarEvent) -> str:
    cal = Calendar()
    cal.add("prodid", "-//Cal Combiner//Home Assistant//")
    cal.add("version", "2.0")
    vevent = _new_ics_event(ev.uid)
    vevent.add("summary", ev.summary or "")
    vevent.add("dtstart", _ics_dt(ev.start))
    vevent.add("dtend", _ics_dt(ev.end))
    if ev.description:
        vevent.add("description", ev.description)
    if ev.location:
        vevent.add("location", ev.location)
    cal.add_component(vevent)
    return cal.to_ical().decode("utf-8")


# ---- XML building ----


# Without current-user-privilege-set Apple Calendar treats every calendar as
# read-only and tries to MKCALENDAR a writable one of its own - which fails and
# leaves the account showing "Kunde inte uppdatera kalendrar".
_PRIVILEGES_XML = (
    "<D:current-user-privilege-set>"
    + "".join(
        f"<D:privilege><D:{p}/></D:privilege>"
        for p in ("read", "write", "write-properties", "write-content", "bind", "unbind", "read-current-user-privilege-set")
    )
    + "<D:privilege><C:read-free-busy/></D:privilege>"
    + "</D:current-user-privilege-set>"
)


def _principal_propstat_xml(href: str, child_hrefs: list[str]) -> str:
    href_x = xml_escape(href)
    return f"""<D:response>
<D:href>{href_x}</D:href>
<D:propstat><D:prop>
<D:resourcetype><D:collection/></D:resourcetype>
<D:displayname>Cal Combiner</D:displayname>
<D:current-user-principal><D:href>{href_x}</D:href></D:current-user-principal>
<C:calendar-home-set><D:href>{href_x}</D:href></C:calendar-home-set>
<D:principal-URL><D:href>{href_x}</D:href></D:principal-URL>
{_PRIVILEGES_XML}
</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>
</D:response>"""


def _collection_propstat_xml(href: str, name: str, ctag: int, props: dict | None = None) -> str:
    href_x, name_x = xml_escape(href), xml_escape(name)
    props = props or {}
    extra = "".join(
        f"<A:{tag}>{xml_escape(props[tag])}</A:{tag}>"
        for tag in _APPLE_PROPS
        if props.get(tag)
    )
    return f"""<D:response>
<D:href>{href_x}</D:href>
<D:propstat><D:prop>
<D:resourcetype><D:collection/><C:calendar/></D:resourcetype>
<D:displayname>{name_x}</D:displayname>
<C:supported-calendar-component-set><C:comp name="VEVENT"/></C:supported-calendar-component-set>
<CS:getctag>{ctag}</CS:getctag>{extra}
<D:owner><D:href>{xml_escape(BASE_PATH + "/")}</D:href></D:owner>
{_PRIVILEGES_XML}
<D:supported-report-set><D:supported-report><D:report><C:calendar-query/></D:report></D:supported-report><D:supported-report><D:report><C:calendar-multiget/></D:report></D:supported-report></D:supported-report-set>
</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>
</D:response>"""


def _object_propstat_xml(href: str, etag: str) -> str:
    href_x = xml_escape(href)
    return f"""<D:response>
<D:href>{href_x}</D:href>
<D:propstat><D:prop>
<D:getetag>"{etag}"</D:getetag>
<D:resourcetype/>
</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>
</D:response>"""


def _object_data_xml(href: str, etag: str, ics_text: str) -> str:
    href_x, ics_x = xml_escape(href), xml_escape(ics_text)
    return f"""<D:response>
<D:href>{href_x}</D:href>
<D:propstat><D:prop>
<D:getetag>"{etag}"</D:getetag>
<C:calendar-data>{ics_x}</C:calendar-data>
</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>
</D:response>"""


def _multistatus(inner: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<D:multistatus xmlns:D="{DAV_NS}" xmlns:C="{CALDAV_NS}" xmlns:CS="{CS_NS}" xmlns:A="{APPLE_NS}">'
        + inner
        + "</D:multistatus>"
    )


def _parse_time_range(body: bytes):
    now = dt_util.now()
    default_start, default_end = now - _LOOKUP_PAST, now + _LOOKUP_FUTURE
    if not body:
        return default_start, default_end
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return default_start, default_end
    for el in root.iter():
        if el.tag.endswith("time-range"):
            start = dt_util.parse_datetime(el.get("start") or "")
            end = dt_util.parse_datetime(el.get("end") or "")
            if start and end:
                return start, end
    return default_start, default_end


# ---- HTTP method handlers: account root (principal / calendar-home-set) ----


async def handle_root_options(request: web.Request) -> web.Response:
    return web.Response(
        status=200,
        headers={
            "DAV": "1, 2, 3, calendar-access",
            "Allow": "OPTIONS, PROPFIND, PROPPATCH",
        },
    )


async def handle_root_propfind(request: web.Request) -> web.Response:
    hass = await _authorize_root(request)
    if isinstance(hass, web.Response):
        return hass

    depth = request.headers.get("Depth", "0")
    href = BASE_PATH + "/"
    responses = [_principal_propstat_xml(href, [])]

    if depth == "1":
        settings = await async_get_settings(hass)
        for entry_id in settings["included"]:
            data = _entry_data(hass, entry_id)
            if not data or "own_store" not in data:
                continue
            entry = data["entry"]
            store: OwnCalendarStore = data["own_store"]
            responses.append(
                _collection_propstat_xml(
                    _collection_href(entry_id),
                    entry.data.get(CONF_NAME, "Cal Combiner"),
                    store.ctag,
                    settings["props"].get(entry_id),
                )
            )

    return web.Response(status=207, content_type="application/xml", charset="utf-8", text=_multistatus("".join(responses)))


# ---- HTTP method handlers: one calendar collection ----


async def handle_options(request: web.Request) -> web.Response:
    return web.Response(
        status=200,
        headers={
            "DAV": "1, 2, 3, calendar-access",
            "Allow": "OPTIONS, GET, HEAD, PUT, DELETE, PROPFIND, PROPPATCH, REPORT",
        },
    )


async def handle_propfind(request: web.Request) -> web.Response:
    auth = await _authorize_collection(request)
    if isinstance(auth, web.Response):
        return auth
    hass, entry, store = auth
    entry_id = request.match_info["entry_id"]
    depth = request.headers.get("Depth", "0")

    href = _collection_href(entry_id)
    settings = await async_get_settings(hass)
    responses = [
        _collection_propstat_xml(
            href, entry.data.get(CONF_NAME, "Cal Combiner"), store.ctag, settings["props"].get(entry_id)
        )
    ]

    if depth == "1":
        now = dt_util.now()
        start, end = now - _LOOKUP_PAST, now + _LOOKUP_FUTURE
        for item in store.masters_overlapping(start, end):
            responses.append(_object_propstat_xml(_object_href(entry_id, item["uid"]), _etag_for_item(item)))
        external_events, _failed = await fetch_merged_events(
            hass,
            entry.data.get(CONF_SOURCES, []),
            start,
            end,
            entry.data.get(CONF_FILTERS, {}),
            entry.data.get(CONF_RENAME, {}),
        )
        for ev in external_events:
            responses.append(_object_propstat_xml(_object_href(entry_id, ev.uid), _etag_for_event(ev)))

    return web.Response(status=207, content_type="application/xml", charset="utf-8", text=_multistatus("".join(responses)))


async def handle_report(request: web.Request) -> web.Response:
    auth = await _authorize_collection(request)
    if isinstance(auth, web.Response):
        return auth
    hass, entry, store = auth
    entry_id = request.match_info["entry_id"]

    body = await request.read()
    multiget_hrefs = _parse_multiget_hrefs(body)
    if multiget_hrefs is not None:
        return await _handle_multiget(hass, entry, store, entry_id, multiget_hrefs)
    start, end = _parse_time_range(body)

    responses = []
    for item in store.masters_overlapping(start, end):
        responses.append(
            _object_data_xml(_object_href(entry_id, item["uid"]), _etag_for_item(item), _own_item_to_ics(item))
        )
    # Same filters AND renames as PROPFIND/GET/the HA dashboard - without the
    # renames a REPORT-syncing client showed raw source titles.
    external_events, _failed = await fetch_merged_events(
        hass,
        entry.data.get(CONF_SOURCES, []),
        start,
        end,
        entry.data.get(CONF_FILTERS, {}),
        entry.data.get(CONF_RENAME, {}),
    )
    for ev in external_events:
        responses.append(
            _object_data_xml(_object_href(entry_id, ev.uid), _etag_for_event(ev), _external_event_to_ics(ev))
        )

    return web.Response(status=207, content_type="application/xml", charset="utf-8", text=_multistatus("".join(responses)))


def _parse_multiget_hrefs(body: bytes) -> list[str] | None:
    """The requested hrefs if this REPORT is a calendar-multiget, else None."""
    if not body:
        return None
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    if root.tag != f"{{{CALDAV_NS}}}calendar-multiget":
        return None
    return [el.text.strip() for el in root.iter(f"{{{DAV_NS}}}href") if el.text]


def _not_found_xml(href: str) -> str:
    return f"<D:response><D:href>{xml_escape(href)}</D:href><D:status>HTTP/1.1 404 Not Found</D:status></D:response>"


async def _handle_multiget(hass, entry, store: OwnCalendarStore, entry_id: str, hrefs: list[str]) -> web.Response:
    """calendar-multiget: return exactly the requested resources (404 for unknown ones).

    iOS/macOS Calendar use this after a PROPFIND to fetch only the resources
    whose etag changed. Answering it like a calendar-query (everything in the
    default window) both wastes time and omits requested resources outside
    that window without saying so; a per-href 404 tells the client cleanly
    that the resource is gone.
    """
    external_by_uid: dict[str, CalendarEvent] | None = None
    responses = []
    for href in hrefs:
        # Clients may send absolute URLs or paths; the uid is the last segment.
        last = href.rstrip("/").rsplit("/", 1)[-1]
        if not last.endswith(".ics"):
            responses.append(_not_found_xml(href))
            continue
        uid = unquote(last[: -len(".ics")])
        item = store.get_master(uid)
        if item is not None:
            responses.append(_object_data_xml(href, _etag_for_item(item), _own_item_to_ics(item)))
            continue
        if _parse_merged_uid(uid) is not None:
            if external_by_uid is None:
                now = dt_util.now()
                external_events, _failed = await fetch_merged_events(
                    hass,
                    entry.data.get(CONF_SOURCES, []),
                    now - _LOOKUP_PAST,
                    now + _LOOKUP_FUTURE,
                    entry.data.get(CONF_FILTERS, {}),
                    entry.data.get(CONF_RENAME, {}),
                )
                external_by_uid = {ev.uid: ev for ev in external_events}
            ev = external_by_uid.get(uid)
            if ev is not None:
                responses.append(_object_data_xml(href, _etag_for_event(ev), _external_event_to_ics(ev)))
                continue
        responses.append(_not_found_xml(href))

    return web.Response(status=207, content_type="application/xml", charset="utf-8", text=_multistatus("".join(responses)))


async def _lookup_object(hass, entry, store: OwnCalendarStore, uid: str) -> tuple[str, str] | None:
    """(ics_text, etag) for one object resource, or None if it doesn't exist."""
    item = store.get_master(uid)
    if item is not None:
        return _own_item_to_ics(item), _etag_for_item(item)

    if _parse_merged_uid(uid) is not None:
        now = dt_util.now()
        external_events, _failed = await fetch_merged_events(
            hass,
            entry.data.get(CONF_SOURCES, []),
            now - _LOOKUP_PAST,
            now + _LOOKUP_FUTURE,
            entry.data.get(CONF_FILTERS, {}),
            entry.data.get(CONF_RENAME, {}),
        )
        match = next((e for e in external_events if e.uid == uid), None)
        if match is not None:
            return _external_event_to_ics(match), _etag_for_event(match)
    return None


async def handle_get(request: web.Request) -> web.Response:
    auth = await _authorize_collection(request)
    if isinstance(auth, web.Response):
        return auth
    hass, entry, store = auth
    found = await _lookup_object(hass, entry, store, unquote(request.match_info["uid"]))
    if found is None:
        return web.Response(status=404)
    ics_text, etag = found
    return web.Response(
        text=ics_text, content_type="text/calendar", charset="utf-8", headers={"ETag": f'"{etag}"'}
    )


async def handle_object_propfind(request: web.Request) -> web.Response:
    """PROPFIND on a single event resource (clients use it to check an etag)."""
    auth = await _authorize_collection(request)
    if isinstance(auth, web.Response):
        return auth
    hass, entry, store = auth
    entry_id = request.match_info["entry_id"]
    uid = unquote(request.match_info["uid"])
    found = await _lookup_object(hass, entry, store, uid)
    if found is None:
        return web.Response(status=404)
    return web.Response(
        status=207,
        content_type="application/xml",
        charset="utf-8",
        text=_multistatus(_object_propstat_xml(_object_href(entry_id, uid), found[1])),
    )


# ---- PROPPATCH (calendar color/order from Apple clients) ----

# Apple Calendar stores each calendar's color and sort order on the server
# with PROPPATCH and treats a refusal as a failed sync ("Kunde inte uppdatera
# kalendrar"), retried on every refresh. These two are persisted per calendar
# and served back in PROPFIND; any other property is acknowledged without
# being stored.
_APPLE_PROPS = ("calendar-color", "calendar-order")


def _parse_proppatch(body: bytes) -> tuple[dict[str, str | None], list[str]] | None:
    """({apple prop: value or None to remove}, [every touched prop as Clark name])."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    updates: dict[str, str | None] = {}
    touched: list[str] = []
    for action in root:
        if action.tag not in (f"{{{DAV_NS}}}set", f"{{{DAV_NS}}}remove"):
            continue
        for prop in action.iter(f"{{{DAV_NS}}}prop"):
            for child in prop:
                touched.append(child.tag)
                ns, _, local = child.tag[1:].partition("}")
                if ns == APPLE_NS and local in _APPLE_PROPS:
                    updates[local] = (
                        (child.text or "").strip() if action.tag.endswith("set") else None
                    )
    return updates, touched


def _proppatch_response(href: str, touched: list[str]) -> web.Response:
    props = ""
    for i, tag in enumerate(touched):
        ns, _, local = tag[1:].partition("}")
        props += f'<X{i}:{local} xmlns:X{i}="{xml_escape(ns)}"/>'
    inner = (
        f"<D:response><D:href>{xml_escape(href)}</D:href>"
        f"<D:propstat><D:prop>{props}</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>"
        "</D:response>"
    )
    return web.Response(status=207, content_type="application/xml", charset="utf-8", text=_multistatus(inner))


async def handle_proppatch(request: web.Request) -> web.Response:
    auth = await _authorize_collection(request)
    if isinstance(auth, web.Response):
        return auth
    hass, _entry, _store = auth
    entry_id = request.match_info["entry_id"]
    parsed = _parse_proppatch(await request.read())
    if parsed is None:
        return web.Response(status=400)
    updates, touched = parsed
    if updates:
        data = await _load_settings(hass)
        props = data["props"].setdefault(entry_id, {})
        for key, value in updates.items():
            if value:
                props[key] = value
            else:
                props.pop(key, None)
        await _settings_store(hass).async_save(data)
    return _proppatch_response(_collection_href(entry_id), touched)


async def handle_root_proppatch(request: web.Request) -> web.Response:
    hass = await _authorize_root(request)
    if isinstance(hass, web.Response):
        return hass
    parsed = _parse_proppatch(await request.read())
    if parsed is None:
        return web.Response(status=400)
    return _proppatch_response(BASE_PATH + "/", parsed[1])


_KNOWN_PATH = re.compile(r"^/api/cal_combiner/dav(/[^/]+(/[^/]+\.ics|/)?)?/?$")


WELL_KNOWN_PATH = "/.well-known/caldav"


async def handle_well_known(request: web.Request) -> web.Response:
    """RFC 6764 discovery: send clients from the bare host to the server root.

    Apple Calendar probes this when an account is verified with just the host
    name; without it the probe 404s, iOS falls back to other ports and reports
    "Kan inte ansluta med SSL".
    """
    return web.Response(status=301, headers={hdrs.LOCATION: BASE_PATH + "/"})


async def handle_unmatched(request: web.Request) -> web.Response:
    """Anything under the CalDAV prefix no specific route took.

    Without this aiohttp answers 404/405 by itself and nothing is logged, so a
    method a client needs but we don't implement is invisible in the log.
    """
    status = 405 if _KNOWN_PATH.match(request.path) else 404
    _LOGGER.warning(
        "CalDAV: unhandled %s %s -> %s (please report this at the Cal Combiner repository)",
        request.method,
        request.path,
        status,
    )
    return web.Response(status=status)


async def handle_put(request: web.Request) -> web.Response:
    auth = await _authorize_collection(request)
    if isinstance(auth, web.Response):
        return auth
    hass, entry, store = auth
    uid = unquote(request.match_info["uid"])

    body = await request.text()
    try:
        parsed = Calendar.from_ical(body)
    except ValueError as err:
        return web.Response(status=400, text=f"Kunde inte tolka iCalendar-data: {err}")

    components = list(parsed.walk("VEVENT"))
    if not components:
        return web.Response(status=400, text="Ingen VEVENT hittades i iCalendar-datan")

    # An existing external-sourced event: forward the edit to its real source,
    # same as editing it via Home Assistant's own calendar dashboard would.
    # New events always go to the own store - mirroring create_event's rule.
    if store.get_master(uid) is None and _parse_merged_uid(uid) is not None:
        master = components[0]
        event_dict: dict[str, Any] = {
            "summary": str(master.get("summary", "")),
            "dtstart": master.get("dtstart").dt,
            "dtend": master.get("dtend").dt,
        }
        if master.get("description"):
            event_dict["description"] = str(master.get("description"))
        if master.get("location"):
            event_dict["location"] = str(master.get("location"))
        try:
            await update_event(hass, entry, store, uid, event_dict)
        except HomeAssistantError as err:
            return web.Response(status=409, text=str(err))
        return web.Response(status=204)

    master = next((c for c in components if c.get("recurrence-id") is None), components[0])
    override_components = [c for c in components if c.get("recurrence-id") is not None]

    summary = str(master.get("summary", ""))
    description = str(master.get("description")) if master.get("description") else None
    location = str(master.get("location")) if master.get("location") else None
    dtstart = master.get("dtstart").dt
    dtend = master.get("dtend").dt
    rrule_prop = master.get("rrule")
    rrule = rrule_prop.to_ical().decode() if rrule_prop else None
    exdates = [
        occurrence_key(d.dt) for wrapper in _as_list(master.get("exdate")) for d in wrapper.dts
    ]

    overrides: dict[str, dict[str, Any]] = {}
    for ov in override_components:
        occ_key = occurrence_key(ov.get("recurrence-id").dt)
        override: dict[str, Any] = {"summary": str(ov.get("summary", summary))}
        if ov.get("description"):
            override["description"] = str(ov.get("description"))
        if ov.get("location"):
            override["location"] = str(ov.get("location"))
        if ov.get("dtstart"):
            override["start"] = ov.get("dtstart").dt.isoformat()
        if ov.get("dtend"):
            override["end"] = ov.get("dtend").dt.isoformat()
        overrides[occ_key] = override

    await store.async_put_master(
        uid,
        summary=summary,
        description=description,
        location=location,
        start=dtstart,
        end=dtend,
        rrule=rrule,
        exdates=exdates,
        overrides=overrides,
    )
    return web.Response(status=201)


async def handle_delete(request: web.Request) -> web.Response:
    auth = await _authorize_collection(request)
    if isinstance(auth, web.Response):
        return auth
    hass, entry, store = auth
    uid = unquote(request.match_info["uid"])

    if store.get_master(uid) is not None:
        await store.async_delete_event(uid)
        return web.Response(status=204)

    if _parse_merged_uid(uid) is not None:
        try:
            await delete_event(hass, entry, store, uid)
        except HomeAssistantError as err:
            return web.Response(status=404, text=str(err))
        return web.Response(status=204)

    return web.Response(status=404)


def _logged(handler):
    """Wrap a handler to log every incoming CalDAV request at info level.

    Requests never reaching this point (blocked upstream, e.g. by a remote
    proxy stripping WebDAV methods) won't show here either - that absence is
    itself the diagnostic signal.
    """

    async def wrapper(request: web.Request) -> web.Response:
        response = await handler(request)
        _LOGGER.info("CalDAV %s %s -> %s", request.method, request.path, response.status)
        return response

    return wrapper


def async_register_caldav(hass: HomeAssistant) -> None:
    """Register the CalDAV routes directly on the aiohttp router.

    HomeAssistantView.register() only wires up a fixed method allowlist
    (get/post/delete/put/patch/head/options) - PROPFIND/REPORT aren't in it,
    so a normal view subclass can't handle them. hass.http.app is a real
    aiohttp.web.Application, so routes for the WebDAV-specific methods (and,
    for consistency, everything else here too) are added directly on its
    router instead. Home Assistant's own auth middleware only *sets*
    request[KEY_AUTHENTICATED] based on Bearer tokens/signed URLs and never
    itself rejects a request - enforcement is normally the view wrapper's
    job, which we're bypassing, so every handler above does its own Basic
    Auth check via _check_auth().
    """
    if hass.data.get(_REGISTERED):
        return
    hass.data[_REGISTERED] = True

    router = hass.http.app.router
    # Collections conventionally have a trailing slash, and clients aren't
    # consistent about whether they keep it, so both variants are registered -
    # aiohttp treats ".../dav" and ".../dav/" as distinct routes with no
    # automatic normalization.
    for base in (BASE_PATH, f"{BASE_PATH}/"):
        router.add_route("OPTIONS", base, _logged(handle_root_options))
        router.add_route("PROPFIND", base, _logged(handle_root_propfind))
    for base in (COLLECTION_PATH, f"{COLLECTION_PATH}/"):
        router.add_route("OPTIONS", base, _logged(handle_options))
        router.add_route("PROPFIND", base, _logged(handle_propfind))
        router.add_route("REPORT", base, _logged(handle_report))
        router.add_route("PROPPATCH", base, _logged(handle_proppatch))
    for base in (BASE_PATH, f"{BASE_PATH}/"):
        router.add_route("PROPPATCH", base, _logged(handle_root_proppatch))
    router.add_route("OPTIONS", OBJECT_PATH, _logged(handle_options))
    router.add_route("PROPFIND", OBJECT_PATH, _logged(handle_object_propfind))
    router.add_route("GET", OBJECT_PATH, _logged(handle_get))
    router.add_route("PUT", OBJECT_PATH, _logged(handle_put))
    router.add_route("DELETE", OBJECT_PATH, _logged(handle_delete))
    # Must come last: aiohttp tries routes in registration order and only
    # falls through to this when no specific (path, method) above matched.
    router.add_route("*", BASE_PATH + "{tail:.*}", handle_unmatched)
    for path in (WELL_KNOWN_PATH, WELL_KNOWN_PATH + "/"):
        router.add_route("*", path, _logged(handle_well_known))
