"""Diagnostics för Cal Combiner (Inställningar → Enheter & tjänster → Ladda ner diagnostik).

Exporten hamnar ofta i ett GitHub-ärende, så allt som kan peka ut en person
eller ge åtkomst maskeras:
- `token` (lösenordet för ICS-länken/CalDAV-servern)
- källkalendrarnas entitets-id (kan innehålla en e-postadress, t.ex.
  calendar.anna_example_com), filter- och byt-namn-regler (fritext som kan
  innehålla namn), kalenderns namn och bild
Kvar blir det som behövs för felsökning: antal källor, hur många som just nu
inte svarar och hur länge, antal egna händelser och koordinatorns status.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_FILTERS,
    CONF_NAME,
    CONF_PICTURE,
    CONF_RENAME,
    CONF_SOURCES,
    CONF_TOKEN,
    DOMAIN,
)

TO_REDACT = {CONF_TOKEN, CONF_SOURCES, CONF_FILTERS, CONF_RENAME, CONF_NAME, CONF_PICTURE, "title"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Felsökningsdata för en sammanslagen kalender."""
    entry_data = (hass.data.get(DOMAIN) or {}).get(entry.entry_id) or {}
    coordinator = entry_data.get("coordinator")
    store = entry_data.get("own_store")

    sources = list(entry.data.get(CONF_SOURCES) or [])
    coordinator_info: dict[str, Any] | None = None
    if coordinator is not None:
        streaks = dict(getattr(coordinator, "_fail_streaks", {}) or {})
        coordinator_info = {
            "last_update_success": coordinator.last_update_success,
            "update_interval_seconds": (
                coordinator.update_interval.total_seconds() if coordinator.update_interval else None
            ),
            "failing_source_count": len(streaks),
            # Hur många pollningar i rad varje felande källa misslyckats - utan källans id.
            "failing_source_streaks": sorted(streaks.values(), reverse=True),
            "repair_issue_active": bool(getattr(coordinator, "_last_notified_failed", None)),
        }

    return {
        "entry": async_redact_data(
            {
                "title": entry.title,
                "version": entry.version,
                "state": str(entry.state),
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            TO_REDACT,
        ),
        "source_count": len(sources),
        "sources_with_filter": len([s for s in sources if (entry.data.get(CONF_FILTERS) or {}).get(s)]),
        "sources_with_rename": len([s for s in sources if (entry.data.get(CONF_RENAME) or {}).get(s)]),
        "own_event_count": len(store.events) if store is not None else None,
        "coordinator": coordinator_info,
    }
