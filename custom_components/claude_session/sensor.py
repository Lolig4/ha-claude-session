"""Sensors for Claude Session: one per usage window, plus a last-ping sensor."""

from datetime import UTC, datetime

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ping_signal
from .const import DOMAIN, USAGE_WINDOW_LABELS


def _device_info(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=f"Claude Session ({entry.title})",
        manufacturer="Anthropic",
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """"Set up the usage and last-ping sensors for one config entry."""
    runtime = hass.data[DOMAIN][entry.entry_id]
    coordinator = runtime.coordinator

    data = coordinator.data or {}
    windows = [
        key for key, value in data.items()
        if isinstance(value, dict) and "utilization" in value
    ]

    entities = [ClaudeUsageSensor(coordinator, entry, window) for window in windows]
    entities.append(ClaudeLastPingSensor(runtime, entry))
    async_add_entities(entities)


class ClaudeUsageSensor(CoordinatorEntity, SensorEntity):
    """Utilization percentage of one usage window."""

    _attr_native_unit_of_measurement = "%"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:chart-donut"

    def __init__(self, coordinator, entry: ConfigEntry, window: str) -> None:
        """Initialize the usage sensor for a specific window."""
        super().__init__(coordinator)
        self._window = window
        self._attr_unique_id = f"{entry.entry_id}_usage_{window}"
        label = USAGE_WINDOW_LABELS.get(window, window.replace("_", " ").title())
        self._attr_name = f"Claude usage {label}"
        self._attr_device_info = _device_info(entry)

    def _window_data(self) -> dict:
        return (self.coordinator.data or {}).get(self._window) or {}

    @property
    def native_value(self):
        """Return the utilization percentage for this usage window."""
        value = self._window_data().get("utilization")
        return round(float(value), 1) if value is not None else None

    @property
    def extra_state_attributes(self):
        """Return extra state attributes for the usage sensor."""
        window = self._window_data()
        attrs: dict = {}
        resets_at = window.get("resets_at")
        if resets_at:
            attrs["resets_at"] = resets_at
            try:
                remaining = datetime.fromisoformat(resets_at) \
                    - datetime.now(UTC)
                attrs["resets_in_minutes"] = max(0, int(remaining.total_seconds() // 60))
            except ValueError:
                pass
        for key in ("used_dollars", "limit_dollars", "remaining_dollars", "locked_reason"):
            if window.get(key) is not None:
                attrs[key] = window[key]
        return attrs


class ClaudeLastPingSensor(RestoreSensor):
    """Timestamp of the most recent ping (scheduled or manual).

    Restores across reloads/restarts so saving options keeps the value instead
    of resetting it to unknown.
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:message-flash"

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        """Initialize the last ping sensor."""
        self._runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_last_ping"
        self._attr_name = "Claude last ping"
        self._attr_device_info = _device_info(entry)

    @property
    def native_value(self):
        """Return the timestamp of the most recent ping."""
        return self._runtime.last_ping

    async def async_added_to_hass(self) -> None:
        """Called when the entity is added to Home Assistant.

        Restores last ping time from storage and connects to ping signal.
        """
        if self._runtime.last_ping is None:
            last = await self.async_get_last_sensor_data()
            if last is not None and last.native_value is not None:
                self._runtime.last_ping = last.native_value
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                ping_signal(self._runtime.entry.entry_id),
                self._handle_ping,
            )
        )

    @callback
    def _handle_ping(self) -> None:
        self.async_write_ha_state()
