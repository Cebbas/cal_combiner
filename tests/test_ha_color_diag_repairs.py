"""Färg i HA:s kalendervy, diagnostik och reparation (ny inloggning för källa)."""
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cal_combiner import repairs
from custom_components.cal_combiner.calendar import MergedCalendarCoordinator
from custom_components.cal_combiner.const import (
    CONF_FILTERS,
    CONF_NAME,
    CONF_RENAME,
    CONF_SOURCES,
    CONF_TOKEN,
    DOMAIN,
)
from custom_components.cal_combiner.diagnostics import async_get_config_entry_diagnostics
from custom_components.cal_combiner.ha_color import (
    async_ensure_ha_calendar_color,
    async_set_ha_calendar_color,
)
from custom_components.cal_combiner.own_calendar import OwnCalendarStore


def _entry(hass, sources=("calendar.anna_example_com",)):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Familjen",
        data={
            CONF_NAME: "Familjen",
            CONF_TOKEN: "hemlig-token",
            CONF_SOURCES: list(sources),
            CONF_FILTERS: {sources[0]: {"any": {"include": ["Anna"]}}},
            CONF_RENAME: {},
        },
    )
    entry.add_to_hass(hass)
    return entry


def _calendar_entity(hass, entry):
    return er.async_get(hass).async_get_or_create("calendar", DOMAIN, entry.entry_id, config_entry=entry)


def _color(hass, entity_id):
    return (er.async_get(hass).async_get(entity_id).options.get("calendar") or {}).get("color")


# ---- färg ----

async def test_panel_color_is_set_and_cleared_in_ha(hass):
    entry = _entry(hass)
    ent = _calendar_entity(hass, entry)

    async_set_ha_calendar_color(hass, entry.entry_id, "#FF8800")
    assert _color(hass, ent.entity_id) == "#ff8800"

    async_set_ha_calendar_color(hass, entry.entry_id, None, previous="#FF8800")
    assert _color(hass, ent.entity_id) is None


async def test_clearing_keeps_a_color_chosen_in_ha(hass):
    entry = _entry(hass)
    ent = _calendar_entity(hass, entry)
    er.async_get(hass).async_update_entity_options(ent.entity_id, "calendar", {"color": "#123456"})

    async_set_ha_calendar_color(hass, entry.entry_id, None, previous="#FF8800")
    assert _color(hass, ent.entity_id) == "#123456"


async def test_startup_sync_only_fills_missing_color(hass):
    entry = _entry(hass)
    ent = _calendar_entity(hass, entry)
    async_ensure_ha_calendar_color(hass, entry.entry_id, "#00AA00")
    assert _color(hass, ent.entity_id) == "#00aa00"

    er.async_get(hass).async_update_entity_options(ent.entity_id, "calendar", {"color": "#123456"})
    async_ensure_ha_calendar_color(hass, entry.entry_id, "#00AA00")
    assert _color(hass, ent.entity_id) == "#123456"


# ---- diagnostik ----

async def test_diagnostics_redacts_token_sources_filters_and_name(hass):
    entry = _entry(hass)
    store = OwnCalendarStore(hass, entry.entry_id)
    await store.async_load()
    coordinator = MergedCalendarCoordinator(hass, entry, store)
    coordinator._fail_streaks = {"calendar.anna_example_com": 3}
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {"coordinator": coordinator, "own_store": store}

    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = str(diag)
    for secret in ("hemlig-token", "anna_example_com", "Anna", "Familjen"):
        assert secret not in text
    assert diag["source_count"] == 1
    assert diag["sources_with_filter"] == 1
    assert diag["own_event_count"] == 0
    assert diag["coordinator"]["failing_source_streaks"] == [3]


# ---- reparation: ny inloggning för källans integration ----

class _ReauthFlow(config_entries.ConfigFlow):
    VERSION = 1

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        return self.async_show_form(step_id="reauth_confirm")


async def _setup_failing_google_source(hass):
    google = MockConfigEntry(domain="google_test", title="anna@example.com")
    google.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "calendar", "google_test", "anna", config_entry=google, suggested_object_id="anna_jobb"
    )
    entry = _entry(hass, sources=("calendar.anna_jobb",))
    store = OwnCalendarStore(hass, entry.entry_id)
    await store.async_load()
    coordinator = MergedCalendarCoordinator(hass, entry, store)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {"coordinator": coordinator, "own_store": store}

    async def _fake(*_a, **_k):
        return [], ["calendar.anna_jobb"]

    with patch("custom_components.cal_combiner.calendar.fetch_all_events", side_effect=_fake):
        await coordinator._async_update_data()
        await coordinator._async_update_data()
    return google, entry


async def test_issue_is_fixable_and_starts_reauth_for_source_integration(hass):
    with patch.object(repairs, "_supports_reauth", return_value=True), patch.dict(
        config_entries.HANDLERS, {"google_test": _ReauthFlow}
    ):
        google, entry = await _setup_failing_google_source(hass)
        issue = ir.async_get(hass).async_get_issue(DOMAIN, f"failed_sources_{entry.entry_id}")
        assert issue.is_fixable
        assert issue.translation_key == "failed_sources_reauth"
        assert "anna@example.com" in issue.translation_placeholders["sources"]

        flow = await repairs.async_create_fix_flow(hass, issue.issue_id, issue.data)
        flow.hass = hass
        flow.handler = DOMAIN
        flow.issue_id = issue.issue_id
        form = await flow.async_step_init()
        assert form["type"] == "form"
        assert "anna@example.com" in form["description_placeholders"]["integrations"]

        with patch.object(google, "async_start_reauth") as start:
            result = await flow.async_step_confirm({})
        assert result["type"] == "abort" and result["reason"] == "reauth_started"
        start.assert_called_once()


async def test_issue_not_fixable_when_source_has_no_reauth(hass):
    with patch.object(repairs, "_supports_reauth", return_value=False):
        _google, entry = await _setup_failing_google_source(hass)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"failed_sources_{entry.entry_id}")
    assert not issue.is_fixable
    assert issue.translation_key == "failed_sources"
