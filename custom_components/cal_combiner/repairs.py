"""Reparation när en källkalender slutat svara: starta ny inloggning för källan.

Cal Combiner äger inte källornas inloggning - en Google-källa loggas in av
Google-integrationen, inte av oss. Därför finns ingen egen reauth här, utan
repair-issuen "En källkalender svarar inte" (calendar.py) pekar ut vilken
integration varje felande källa tillhör, och blir åtgärdbar ("Åtgärda") om
någon av dem har stöd för ny inloggning. Åtgärden startar då den
integrationens egen reauth-flow (`ConfigEntry.async_start_reauth`), som
syns under Inställningar → Enheter & tjänster som "Autentisera igen".
"""
from __future__ import annotations

from dataclasses import dataclass
import logging

import voluptuous as vol

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.config_entries import HANDLERS, SOURCE_REAUTH, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.loader import async_get_integration

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


@dataclass
class FailedSource:
    entity_id: str
    label: str  # "Annas jobb (Google Kalender: anna@…)"
    source_entry: ConfigEntry | None
    can_reauth: bool


async def _supports_reauth(hass: HomeAssistant, domain: str) -> bool:
    """Har integrationens config flow ett reauth-steg?"""
    try:
        integration = await async_get_integration(hass, domain)
        await integration.async_get_platform("config_flow")
    except Exception:  # noqa: BLE001 - ingen config flow = ingen reauth
        return False
    handler = HANDLERS.get(domain)
    return handler is not None and hasattr(handler, "async_step_reauth")


async def async_failed_source_details(hass: HomeAssistant, entity_ids: list[str]) -> list[FailedSource]:
    ent_reg = er.async_get(hass)
    result: list[FailedSource] = []
    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        name = (state.attributes.get("friendly_name") if state else None) or entity_id
        ent = ent_reg.async_get(entity_id)
        source_entry = (
            hass.config_entries.async_get_entry(ent.config_entry_id) if ent and ent.config_entry_id else None
        )
        if source_entry is None or source_entry.domain == DOMAIN:
            result.append(FailedSource(entity_id, name, None, False))
            continue
        can_reauth = await _supports_reauth(hass, source_entry.domain)
        result.append(
            FailedSource(entity_id, f"{name} ({source_entry.title})", source_entry, can_reauth)
        )
    return result


def _failing_sources(hass: HomeAssistant, entry_id: str) -> list[str]:
    coordinator = ((hass.data.get(DOMAIN) or {}).get(entry_id) or {}).get("coordinator")
    return sorted(getattr(coordinator, "_last_notified_failed", None) or [])


class FailedSourcesRepairFlow(RepairsFlow):
    """Bekräfta → starta ny inloggning för de felande källornas integrationer."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(self, user_input=None) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input=None) -> data_entry_flow.FlowResult:
        details = await async_failed_source_details(self.hass, _failing_sources(self.hass, self._entry_id))
        reauthable: dict[str, ConfigEntry] = {
            d.source_entry.entry_id: d.source_entry for d in details if d.can_reauth and d.source_entry
        }
        if not reauthable:
            return self.async_abort(reason="nothing_to_reauth")

        names = "\n".join(f"- {e.title}" for e in reauthable.values())
        if user_input is None:
            issue = ir.async_get(self.hass).async_get_issue(self.handler, self.issue_id)
            placeholders = dict((issue.translation_placeholders if issue else None) or {})
            placeholders.setdefault("name", "")
            placeholders["sources"] = "\n".join(f"- {d.label}" for d in details)
            placeholders["integrations"] = names
            return self.async_show_form(
                step_id="confirm",
                data_schema=vol.Schema({}),
                description_placeholders=placeholders,
            )

        for source_entry in reauthable.values():
            if not any(source_entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})):
                source_entry.async_start_reauth(self.hass)
        # Abort (inte create_entry) så att issuen ligger kvar tills källan
        # faktiskt svarar igen - då tar koordinatorn bort den själv.
        return self.async_abort(reason="reauth_started", description_placeholders={"integrations": names})


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, str | int | float | None] | None
) -> RepairsFlow:
    return FailedSourcesRepairFlow(str((data or {}).get("entry_id") or ""))
