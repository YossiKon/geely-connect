"""Geely number entities - so far the radius of Proximity Lock alone."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_PROXIMITY_PHONES, DOMAIN


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    if entry.options.get(CONF_PROXIMITY_PHONES):
        from .proximity_settings import GeelyProximityRadius
        add_entities([GeelyProximityRadius(hass.data[DOMAIN][entry.entry_id])])
