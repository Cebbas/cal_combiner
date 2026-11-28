"""The Cal Combiner integration."""
from __future__ import annotations

import logging

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .caldav import async_ensure_entry_known, async_register_caldav
from .const import CONF_NAME, CONF_TOKEN, DOMAIN, PLATFORMS
from .http import async_setup_feed_view
from .panel import async_register_panel
from .ws_api import async_register_ws_api

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    async_register_ws_api(hass)
    await async_register_panel(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})

    if CONF_TOKEN not in entry.data:
        # Pre-0.0.7 "activity sensor" entries never got a token (only merged
        # calendars did) and that entry type no longer exists here - it moved
        # to the standalone Cal Activity Sensors integration. Setting one of
        # these up as a merge calendar would crash (no token) or misbehave
        # (different data shape), so remove it instead.
        hass.async_create_task(_async_remove_legacy_activity_entry(hass, entry))
        return False

    hass.data[DOMAIN][entry.entry_id] = {"entry": entry}

    await async_setup_feed_view(hass)
    async_register_caldav(hass)
    await async_ensure_entry_known(hass, entry.entry_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _notify_feed_url(hass, entry)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_remove_legacy_activity_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    name = entry.data.get(CONF_NAME, entry.title)
    await hass.config_entries.async_remove(entry.entry_id)
    persistent_notification.async_create(
        hass,
        (
            f'Aktivitetssensorn "{name}" byggde på en funktion som tagits bort ur Cal '
            "Combiner och har därför tagits bort automatiskt. Motsvarande funktionalitet "
            'finns numera i den fristående integrationen "Cal Activity Sensors" – '
            "installera den separat om du vill ha kvar sensorn."
        ),
        title="Cal Combiner: gammal aktivitetssensor borttagen",
        notification_id=f"cal_combiner_legacy_removed_{entry.entry_id}",
    )


def _notify_feed_url(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Tell the admin the calendar is ready - without the secret feed link.

    Persistent notifications are visible to every Home Assistant user, so
    the feed URL (which carries the calendar's secret token) is only shown
    in the admin-only Cal Combiner panel. Reusing the same notification_id
    also replaces an older notification that still contained the token.
    """
    persistent_notification.async_create(
        hass,
        (
            "Kalendern är klar. Prenumerationslänken (för Google Kalender, Apple "
            "Kalender, Outlook m.fl.) och CalDAV-inloggningen finns i "
            "[Cal Combiner-panelen](/cal-combiner) - den är bara synlig för "
            "administratörer eftersom länken innehåller en hemlig token."
        ),
        title=f"Cal Combiner: {entry.data.get(CONF_NAME, 'Merged Calendar')} är klar",
        notification_id=f"cal_combiner_{entry.entry_id}",
    )


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok
