"""iOS/macOS Calendar compatibility details of the CalDAV server that the
`caldav` library interop test doesn't exercise: calendar-multiget, DTSTAMP,
and no synthetic fixed-offset TZIDs on EXDATE/RECURRENCE-ID."""
import base64
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from icalendar import Calendar

from custom_components.cal_combiner.caldav import (
    _own_item_to_ics,
    async_get_settings,
)
from custom_components.cal_combiner.own_calendar import occurrence_key
from homeassistant.util import dt as dt_util

import pytest

from .test_caldav_interop import _setup_entry

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

RECURRING_ITEM = {
    "uid": "serie-1",
    "summary": "Träning",
    "start": "2026-08-18T17:00:00+02:00",
    "end": "2026-08-18T18:00:00+02:00",
    "rrule": "FREQ=WEEKLY;COUNT=20",
    "exdates": ["2026-08-25T17:00:00+02:00"],
    "overrides": {"2026-09-01T17:00:00+02:00": {"summary": "Match"}},
}


@pytest.fixture
async def stockholm(hass):
    await hass.config.async_set_time_zone("Europe/Stockholm")


async def test_recurring_item_is_served_in_named_zone_with_vtimezone(hass, stockholm):
    text = _own_item_to_ics(RECURRING_ITEM)
    assert 'TZID="UTC' not in text and "TZID=UTC" not in text
    assert "BEGIN:VTIMEZONE" in text
    assert "DTSTART;TZID=Europe/Stockholm:20260818T170000" in text
    vevents = list(Calendar.from_ical(text).walk("VEVENT"))
    assert len(vevents) == 2
    assert all(v.get("dtstamp") is not None for v in vevents)
    override = next(v for v in vevents if v.get("recurrence-id"))
    assert override.get("recurrence-id").dt == datetime(2026, 9, 1, 15, 0, tzinfo=dt_util.UTC)


async def test_client_recurrence_id_maps_to_canonical_key(hass, stockholm):
    stored = "2026-09-01T17:00:00+02:00"
    assert occurrence_key(datetime(2026, 9, 1, 15, 0, tzinfo=dt_util.UTC)) == stored
    assert occurrence_key(datetime(2026, 9, 1, 17, 0, tzinfo=ZoneInfo("Europe/Stockholm"))) == stored
    # Winter: same wall time, different offset.
    assert occurrence_key(datetime(2026, 11, 3, 16, 0, tzinfo=dt_util.UTC)) == "2026-11-03T17:00:00+01:00"


async def test_calendar_multiget_returns_requested_hrefs_only(hass, aiohttp_client, socket_enabled):
    entry = await _setup_entry(hass)
    store = hass.data["cal_combiner"][entry.entry_id]["own_store"]
    start = dt_util.now().replace(microsecond=0)
    await store.async_put_master(
        "abc", summary="Tandläkare", description=None, location=None,
        start=start, end=start + timedelta(hours=1),
        rrule=None, exdates=[], overrides={},
    )
    await store.async_put_master(
        "other", summary="Annat", description=None, location=None,
        start=start, end=start + timedelta(hours=1), rrule=None, exdates=[], overrides={},
    )
    client = await aiohttp_client(hass.http.app)
    token = (await async_get_settings(hass))["token"]
    col = f"/api/cal_combiner/dav/{entry.entry_id}/"
    body = (
        '<?xml version="1.0"?><c:calendar-multiget xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        "<d:prop><d:getetag/><c:calendar-data/></d:prop>"
        f"<d:href>{col}abc.ics</d:href><d:href>{col}missing.ics</d:href></c:calendar-multiget>"
    )
    resp = await client.request(
        "REPORT", col, data=body,
        headers={"Authorization": "Basic " + base64.b64encode(f"u:{token}".encode()).decode(), "Depth": "1"},
    )
    assert resp.status == 207
    text = await resp.text()
    assert "Tandläkare" in text
    assert "Annat" not in text
    assert "missing.ics</D:href><D:status>HTTP/1.1 404" in text


async def test_admin_bearer_token_is_accepted(
    hass, aiohttp_client, socket_enabled, hass_access_token, hass_read_only_access_token
):
    """A Home Assistant admin token works as an alternative to the Basic password
    (for diagnostics); a non-admin token, a bad token and no auth are rejected."""
    await _setup_entry(hass)
    client = await aiohttp_client(hass.http.app)

    async def propfind(headers):
        resp = await client.request("PROPFIND", "/api/cal_combiner/dav/", headers={"Depth": "0", **headers})
        return resp.status

    assert await propfind({"Authorization": f"Bearer {hass_access_token}"}) == 207
    assert await propfind({"Authorization": f"Bearer {hass_read_only_access_token}"}) == 401
    assert await propfind({"Authorization": "Bearer not-a-token"}) == 401
    assert await propfind({}) == 401


def _basic(token):
    return {"Authorization": "Basic " + base64.b64encode(f"u:{token}".encode()).decode()}


async def test_proppatch_color_is_stored_and_served(hass, aiohttp_client, socket_enabled):
    """Apple Calendar PROPPATCHes calendar-color/order; a 405 there made iOS show
    "Kunde inte uppdatera kalendrar" on every refresh."""
    entry = await _setup_entry(hass)
    client = await aiohttp_client(hass.http.app)
    auth = _basic((await async_get_settings(hass))["token"])
    col = f"/api/cal_combiner/dav/{entry.entry_id}/"
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<A:propertyupdate xmlns:A="DAV:"><A:set><A:prop>'
        '<B:calendar-color xmlns:B="http://apple.com/ns/ical/">#FF2968FF</B:calendar-color>'
        '<B:calendar-order xmlns:B="http://apple.com/ns/ical/">3</B:calendar-order>'
        '<C:calendar-timezone xmlns:C="urn:ietf:params:xml:ns:caldav">x</C:calendar-timezone>'
        "</A:prop></A:set></A:propertyupdate>"
    )
    resp = await client.request("PROPPATCH", col, data=body, headers=auth)
    assert resp.status == 207
    text = await resp.text()
    assert text.count("HTTP/1.1 200 OK") == 1 and "calendar-timezone" in text

    resp = await client.request("PROPFIND", col, headers={**auth, "Depth": "0"})
    text = await resp.text()
    assert "<A:calendar-color>#FF2968FF</A:calendar-color>" in text
    assert "<A:calendar-order>3</A:calendar-order>" in text

    resp = await client.request("PROPFIND", "/api/cal_combiner/dav/", headers={**auth, "Depth": "1"})
    assert "#FF2968FF" in await resp.text()

    # Unauthenticated PROPPATCH is refused.
    resp = await client.request("PROPPATCH", col, data=body)
    assert resp.status == 401


async def test_object_propfind_and_unmatched_requests(hass, aiohttp_client, socket_enabled, caplog):
    entry = await _setup_entry(hass)
    store = hass.data["cal_combiner"][entry.entry_id]["own_store"]
    start = dt_util.now().replace(microsecond=0)
    await store.async_put_master(
        "abc", summary="X", description=None, location=None,
        start=start, end=start + timedelta(hours=1), rrule=None, exdates=[], overrides={},
    )
    client = await aiohttp_client(hass.http.app)
    auth = _basic((await async_get_settings(hass))["token"])
    col = f"/api/cal_combiner/dav/{entry.entry_id}/"

    resp = await client.request("PROPFIND", col + "abc.ics", headers={**auth, "Depth": "0"})
    assert resp.status == 207 and "getetag" in await resp.text()
    resp = await client.request("PROPFIND", col + "nope.ics", headers={**auth, "Depth": "0"})
    assert resp.status == 404

    # Specific routes still win over the catch-all.
    resp = await client.request("REPORT", col, headers={**auth, "Depth": "1"})
    assert resp.status == 207

    resp = await client.request("MKCALENDAR", col, headers=auth)
    assert resp.status == 405
    resp = await client.request("PROPFIND", col + "inbox/x/", headers=auth)
    assert resp.status == 404
    assert "unhandled MKCALENDAR" in caplog.text and "unhandled PROPFIND" in caplog.text


async def test_calendars_advertise_write_privileges(hass, aiohttp_client, socket_enabled):
    """Without current-user-privilege-set iOS thinks every calendar is read-only and
    sends MKCALENDAR to make its own (405 -> "Kunde inte uppdatera kalendrar")."""
    entry = await _setup_entry(hass)
    client = await aiohttp_client(hass.http.app)
    auth = _basic((await async_get_settings(hass))["token"])
    for path in ("/api/cal_combiner/dav/", f"/api/cal_combiner/dav/{entry.entry_id}/"):
        resp = await client.request("PROPFIND", path, headers={**auth, "Depth": "1"})
        assert resp.status == 207
        root = ET.fromstring(await resp.text())
        for response in root.findall("{DAV:}response"):
            privs = response.find(".//{DAV:}current-user-privilege-set")
            assert privs is not None, response.find("{DAV:}href").text
            names = {p[0].tag for p in privs.findall("{DAV:}privilege")}
            assert {"{DAV:}read", "{DAV:}write", "{DAV:}write-content", "{DAV:}bind", "{DAV:}unbind"} <= names


async def test_well_known_caldav_redirects_to_server_root(hass, aiohttp_client, socket_enabled):
    """iOS verifies an account via /.well-known/caldav (RFC 6764)."""
    await _setup_entry(hass)
    client = await aiohttp_client(hass.http.app)
    for method in ("PROPFIND", "GET"):
        for path in ("/.well-known/caldav", "/.well-known/caldav/"):
            resp = await client.request(method, path, allow_redirects=False)
            assert resp.status == 301
            assert resp.headers["Location"] == "/api/cal_combiner/dav/"


async def test_color_set_in_panel_is_served_and_phone_alpha_kept(hass, aiohttp_client, socket_enabled):
    from custom_components.cal_combiner.caldav import async_get_color, async_set_color

    entry = await _setup_entry(hass)
    client = await aiohttp_client(hass.http.app)
    auth = _basic((await async_get_settings(hass))["token"])
    col = f"/api/cal_combiner/dav/{entry.entry_id}/"

    assert await async_get_color(hass, entry.entry_id) is None
    await async_set_color(hass, entry.entry_id, "#a1b2c3")
    resp = await client.request("PROPFIND", col, headers={**auth, "Depth": "0"})
    assert "<A:calendar-color>#A1B2C3FF</A:calendar-color>" in await resp.text()

    # A color set on the phone (with its own alpha) is visible to the panel...
    body = (
        '<?xml version="1.0"?><d:propertyupdate xmlns:d="DAV:"><d:set><d:prop>'
        '<x:calendar-color xmlns:x="http://apple.com/ns/ical/">#00FF0080</x:calendar-color>'
        "</d:prop></d:set></d:propertyupdate>"
    )
    await client.request("PROPPATCH", col, data=body, headers=auth)
    assert await async_get_color(hass, entry.entry_id) == "#00FF00"
    # ...and a panel change keeps that alpha.
    await async_set_color(hass, entry.entry_id, "#112233")
    resp = await client.request("PROPFIND", col, headers={**auth, "Depth": "0"})
    assert "#11223380" in await resp.text()

    await async_set_color(hass, entry.entry_id, None)
    resp = await client.request("PROPFIND", col, headers={**auth, "Depth": "0"})
    assert "calendar-color" not in await resp.text()



async def test_panel_color_is_pushed_to_family_planner(hass):
    """The color goes through Family Planner's service, never its storage directly."""
    from homeassistant.core import SupportsResponse
    from homeassistant.helpers import entity_registry as er
    from custom_components.cal_combiner.ws_api import push_color_to_family_planner

    entry = await _setup_entry(hass)
    # No Family Planner installed (or one older than 0.5.2): nothing happens.
    assert await push_color_to_family_planner(hass, entry.entry_id, "#E91E63") == []

    er.async_get(hass).async_get_or_create(
        "calendar", "cal_combiner", entry.entry_id, config_entry=entry, suggested_object_id="nadine"
    )
    calls = []

    async def _set_color(call):
        calls.append(dict(call.data))
        return {"changed": ["Nadine", "Nadines"]}

    hass.services.async_register(
        "family_planner", "set_calendar_color", _set_color, supports_response=SupportsResponse.OPTIONAL
    )

    assert await push_color_to_family_planner(hass, entry.entry_id, "#E91E63") == ["Nadine", "Nadines"]
    assert calls == [{"entity_id": ["calendar.nadine"], "color": "#e91e63"}]


async def test_failing_family_planner_service_does_not_break_the_panel(hass):
    from homeassistant.core import SupportsResponse
    from homeassistant.helpers import entity_registry as er
    from custom_components.cal_combiner.ws_api import push_color_to_family_planner

    entry = await _setup_entry(hass)
    er.async_get(hass).async_get_or_create(
        "calendar", "cal_combiner", entry.entry_id, config_entry=entry, suggested_object_id="nadine"
    )

    async def _boom(call):
        raise RuntimeError("trasig")

    hass.services.async_register(
        "family_planner", "set_calendar_color", _boom, supports_response=SupportsResponse.OPTIONAL
    )
    assert await push_color_to_family_planner(hass, entry.entry_id, "#E91E63") == []
