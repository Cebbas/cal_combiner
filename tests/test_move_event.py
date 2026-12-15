"""move_event: flytta en händelse mellan källor i en sammanslagen kalender."""
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components.calendar import CalendarEntityFeature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
import pytest

from custom_components.cal_combiner.calendar import OWN_SOURCE_MARKER, move_event
from custom_components.cal_combiner.own_calendar import OwnCalendarStore


@pytest.fixture(autouse=True)
def _stub_activity_log():
    with patch("custom_components.cal_combiner.calendar.async_log", new=AsyncMock()):
        yield


def _entry(sources=("calendar.anna", "calendar.jobb")):
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {"name": "Familj", "sources": list(sources)}
    return entry


def _source(create=True, delete=True):
    src = MagicMock()
    f = 0
    if create:
        f |= CalendarEntityFeature.CREATE_EVENT
    if delete:
        f |= CalendarEntityFeature.DELETE_EVENT
    src.supported_features = f
    src.async_create_event = AsyncMock()
    src.async_delete_event = AsyncMock()
    return src


def _hass(real_hass, **sources):
    component = MagicMock()
    component.get_entity = MagicMock(side_effect=lambda eid: sources.get(eid))
    real_hass.data["calendar"] = component
    return real_hass


def _event():
    start = dt_util.now().replace(microsecond=0) + timedelta(days=1)
    return {"dtstart": start, "dtend": start + timedelta(hours=1), "summary": "Fotboll", "location": "Plan 2"}


async def _store(hass):
    store = OwnCalendarStore(hass, "e1")
    await store.async_load()
    return store


async def test_move_between_two_sources_creates_then_deletes(hass):
    anna, jobb = _source(), _source()
    _hass(hass, **{"calendar.anna": anna, "calendar.jobb": jobb})
    store = await _store(hass)

    new_uid = await move_event(hass, _entry(), store, "calendar.anna::abc", "calendar.jobb", _event())

    jobb.async_create_event.assert_awaited_once()
    assert jobb.async_create_event.await_args.kwargs["summary"] == "Fotboll"
    anna.async_delete_event.assert_awaited_once_with("abc")
    assert new_uid is None


async def test_move_source_event_to_own_calendar(hass):
    anna = _source()
    _hass(hass, **{"calendar.anna": anna})
    store = await _store(hass)

    new_uid = await move_event(hass, _entry(), store, "calendar.anna::abc", OWN_SOURCE_MARKER, _event())

    assert new_uid.startswith(f"{OWN_SOURCE_MARKER}::")
    assert [e["summary"] for e in store.events] == ["Fotboll"]
    anna.async_delete_event.assert_awaited_once_with("abc")


async def test_move_own_event_to_source(hass):
    jobb = _source()
    _hass(hass, **{"calendar.jobb": jobb})
    store = await _store(hass)
    created = await store.async_create_event(**_event())

    await move_event(hass, _entry(), store, f"{OWN_SOURCE_MARKER}::{created.uid}", "calendar.jobb", _event())

    jobb.async_create_event.assert_awaited_once()
    assert store.events == []


async def test_nothing_is_created_when_origin_cannot_delete(hass):
    anna, jobb = _source(delete=False), _source()
    _hass(hass, **{"calendar.anna": anna, "calendar.jobb": jobb})
    store = await _store(hass)
    with pytest.raises(HomeAssistantError):
        await move_event(hass, _entry(), store, "calendar.anna::abc", "calendar.jobb", _event())
    jobb.async_create_event.assert_not_awaited()


async def test_target_must_be_a_configured_source(hass):
    anna, other = _source(), _source()
    _hass(hass, **{"calendar.anna": anna, "calendar.privat": other})
    store = await _store(hass)
    with pytest.raises(HomeAssistantError):
        await move_event(hass, _entry(), store, "calendar.anna::abc", "calendar.privat", _event())
    other.async_create_event.assert_not_awaited()
    anna.async_delete_event.assert_not_awaited()


async def test_recurring_occurrence_cannot_be_moved(hass):
    anna, jobb = _source(), _source()
    _hass(hass, **{"calendar.anna": anna, "calendar.jobb": jobb})
    store = await _store(hass)
    with pytest.raises(HomeAssistantError):
        await move_event(hass, _entry(), store, "calendar.anna::abc::rid::20261216", "calendar.jobb", _event())
    jobb.async_create_event.assert_not_awaited()


async def test_recurring_own_event_cannot_be_moved(hass):
    jobb = _source()
    _hass(hass, **{"calendar.jobb": jobb})
    store = await _store(hass)
    created = await store.async_create_event(**_event(), rrule="FREQ=WEEKLY")
    with pytest.raises(HomeAssistantError):
        await move_event(hass, _entry(), store, f"{OWN_SOURCE_MARKER}::{created.uid}", "calendar.jobb", _event())
    assert len(store.events) == 1


async def test_same_target_is_rejected(hass):
    anna = _source()
    _hass(hass, **{"calendar.anna": anna})
    store = await _store(hass)
    with pytest.raises(HomeAssistantError):
        await move_event(hass, _entry(), store, "calendar.anna::abc", "calendar.anna", _event())


# ---- websocket: event_sources / move_event ----

from homeassistant.helpers import entity_registry as er  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.cal_combiner import ws_api  # noqa: E402
from custom_components.cal_combiner.const import DOMAIN  # noqa: E402


class _Conn:
    def __init__(self):
        self.result = None
        self.error = None

    def send_result(self, _id, data=None):
        self.result = data

    def send_error(self, _id, code, message):
        self.error = (code, message)


async def _merged(hass, sources):
    entry = MockConfigEntry(domain=DOMAIN, title="Familj", data={"name": "Familj", "sources": sources, "token": "t"})
    entry.add_to_hass(hass)
    ent = er.async_get(hass).async_get_or_create("calendar", DOMAIN, entry.entry_id, config_entry=entry)
    store = await _store(hass)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {"entry": entry, "own_store": store}
    return entry, ent.entity_id, store


async def test_ws_event_sources_lists_own_and_sources_with_capabilities(hass):
    _hass(hass, **{"calendar.anna": _source(), "calendar.skola": _source(create=False, delete=False)})
    hass.states.async_set("calendar.anna", "off", {"friendly_name": "Anna"})
    _entry_, entity_id, _store_ = await _merged(hass, ["calendar.anna", "calendar.skola"])

    conn = _Conn()
    await ws_api.ws_event_sources.__wrapped__(hass, conn, {"id": 1, "entity_id": entity_id})
    sources = conn.result["sources"]
    assert [s["id"] for s in sources] == [OWN_SOURCE_MARKER, "calendar.anna", "calendar.skola"]
    assert sources[1]["name"] == "Anna" and sources[1]["can_create"]
    assert not sources[2]["can_create"]

    conn = _Conn()
    await ws_api.ws_event_sources.__wrapped__(hass, conn, {"id": 2, "entity_id": "calendar.anna"})
    assert conn.error[0] == "not_found"


async def test_ws_move_event_moves_to_own(hass):
    anna = _source()
    _hass(hass, **{"calendar.anna": anna})
    _entry_, entity_id, store = await _merged(hass, ["calendar.anna"])
    ev = _event()
    conn = _Conn()
    await ws_api.ws_move_event.__wrapped__(
        hass,
        conn,
        {
            "id": 1,
            "entity_id": entity_id,
            "uid": "calendar.anna::abc",
            "target": OWN_SOURCE_MARKER,
            "event": {"dtstart": ev["dtstart"].isoformat(), "dtend": ev["dtend"].isoformat(), "summary": "Fotboll"},
        },
    )
    assert conn.error is None, conn.error
    assert conn.result["uid"].startswith(OWN_SOURCE_MARKER)
    assert [e["summary"] for e in store.events] == ["Fotboll"]
