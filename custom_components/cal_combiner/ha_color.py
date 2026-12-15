"""Färgen i Home Assistants egen kalendervy.

HA:s kalendervy och kalenderkort färgar varje kalender*entitet* (inte varje
händelse) efter entitetens alternativ `calendar.color` i entitetsregistret -
samma som man väljer under entitetens inställningar. Den färg som väljs i
Cal Combiners panel (samma som skickas till CalDAV-appar och Family Planner)
sätts därför även där, så den sammanslagna kalendern har samma färg överallt.

Källornas egna färger kan inte visas inuti en sammanslagen kalender: HA ger
alla händelser i en entitet samma färg.
"""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

CALENDAR_OPTIONS_DOMAIN = "calendar"


def _calendar_entities(hass: HomeAssistant, entry_id: str) -> list[er.RegistryEntry]:
    return [
        ent
        for ent in er.async_entries_for_config_entry(er.async_get(hass), entry_id)
        if ent.domain == "calendar"
    ]


def _current(ent: er.RegistryEntry) -> str | None:
    return (ent.options.get(CALENDAR_OPTIONS_DOMAIN) or {}).get("color")


def _write(reg: er.EntityRegistry, ent: er.RegistryEntry, color: str | None) -> None:
    options = dict(ent.options.get(CALENDAR_OPTIONS_DOMAIN) or {})
    if color:
        options["color"] = color
    else:
        options.pop("color", None)
    reg.async_update_entity_options(ent.entity_id, CALENDAR_OPTIONS_DOMAIN, options or None)


def async_set_ha_calendar_color(
    hass: HomeAssistant, entry_id: str, color: str | None, previous: str | None = None
) -> None:
    """Sätt (eller ta bort) färgen i HA:s kalendervy efter ett val i panelen.

    Tas färgen bort i panelen rörs HA-färgen bara om den fortfarande är den
    som panelen satte (`previous`) - en färg man själv valt i HA:s
    entitetsinställningar lämnas orörd.
    """
    reg = er.async_get(hass)
    for ent in _calendar_entities(hass, entry_id):
        current = _current(ent)
        if color:
            if (current or "").lower() != color.lower():
                _write(reg, ent, color.lower())
        elif current and previous and current.lower() == previous.lower():
            _write(reg, ent, None)


def async_ensure_ha_calendar_color(hass: HomeAssistant, entry_id: str, color: str | None) -> None:
    """Vid start: ge kalendern panelfärgen i HA om den inte redan har en färg där.

    Skriver aldrig över en färg som redan finns i HA (vald där eller tidigare
    satt härifrån) - det är bara för kalendrar som fick sin färg innan HA-
    synken fanns.
    """
    if not color:
        return
    reg = er.async_get(hass)
    for ent in _calendar_entities(hass, entry_id):
        if not _current(ent):
            _write(reg, ent, color.lower())
