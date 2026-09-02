"""Button for Claude Session: send a ping now."""

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Set up Claude ping button entity."""
    runtime = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([ClaudePingButton(runtime, entry)])


class ClaudePingButton(ButtonEntity):
    """Send the minimal ping message on demand."""

    _attr_icon = "mdi:message-flash"

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        """Initialize the Claude ping button."""
        self._runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_ping_now"
        self._attr_name = "Claude ping now"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Claude Session ({entry.title})",
            manufacturer="Anthropic",
        )

    async def async_internal_added_to_hass(self) -> None:
        """Skip restoring the last-pressed timestamp.

        A restored timestamp is written as the button's initial state on every
        reload, which the logbook renders as a phantom press. We only want real
        presses to show, so don't restore the state.
        """
        await RestoreEntity.async_internal_added_to_hass(self)

    async def async_press(self) -> None:
        """Send a ping message to Claude."""
        try:
            answer = await self._runtime.async_ping()
        except Exception as err:
            _LOGGER.warning("Manual ping failed: %s", err)
            raise HomeAssistantError(f"Claude ping failed: {err}") from err
        _LOGGER.info("Manual ping ok: %r", answer.strip())
