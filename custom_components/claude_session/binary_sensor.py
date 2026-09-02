"""Session-validity binary sensor for Claude Session."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Set up Claude session valid binary sensor from a config entry."""
    runtime = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([ClaudeSessionValidSensor(runtime, entry)])


class ClaudeSessionValidSensor(CoordinatorEntity, BinarySensorEntity):
    """On while the claude.ai session cookie is accepted."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_icon = "mdi:key-chain"

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        """Initialize the Claude session valid sensor."""
        super().__init__(runtime.coordinator)
        self._manager = runtime.manager
        self._attr_unique_id = f"{entry.entry_id}_session_valid"
        self._attr_name = "Claude session valid"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Claude Session ({entry.title})",
            manufacturer="Anthropic",
        )

    @property
    def is_on(self) -> bool:
        """Return True if the Claude session is valid."""
        return self._manager.session_valid

    @property
    def extra_state_attributes(self):
        """Return extra state attributes with last login error if available."""
        if self._manager.last_login_error:
            return {"last_login_error": self._manager.last_login_error}
        return {}
