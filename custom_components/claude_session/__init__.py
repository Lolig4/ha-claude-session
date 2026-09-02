"""The Claude Session integration."""

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .const import CONF_PING_TIMES, CONF_USAGE_INTERVAL, DOMAIN
from .coordinator import ClaudeSessionManager, ClaudeUsageCoordinator

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["sensor", "binary_sensor", "button"]


def ping_signal(entry_id: str) -> str:
    """Dispatcher signal fired after every successful ping for this entry."""
    return f"{DOMAIN}_ping_{entry_id}"


class ClaudeSessionRuntime:
    """Everything the platforms and scheduler need for one config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry,
                 manager: ClaudeSessionManager,
                 coordinator: ClaudeUsageCoordinator) -> None:
        """Initialize ClaudeSessionRuntime."""
        self.hass = hass
        self.entry = entry
        self.manager = manager
        self.coordinator = coordinator
        self.ping_unsubs: list = []
        self.last_ping = None

    async def async_ping(self) -> str:
        """Run a ping, record the timestamp and notify the last-ping sensor."""
        answer = await self.manager.async_ping()
        self.last_ping = dt_util.utcnow()
        async_dispatcher_send(self.hass, ping_signal(self.entry.entry_id))
        return answer

    async def async_apply_options(self) -> None:
        """Apply changed options live, without reloading (which would recreate every entity and make the button log a phantom press each save)."""
        _schedule_pings(self.hass, self.entry, self)

        interval = self.entry.options.get(CONF_USAGE_INTERVAL, 0)
        self.coordinator.update_interval = (
            timedelta(seconds=interval) if interval else None
        )
        if interval and self.coordinator.data is None:
            # Polling was off, so fetch once; that also starts the schedule.
            await self.coordinator.async_request_refresh()
        else:
            # Resets the refresh timer to the new interval, and stops polling
            # altogether when the interval is None.
            self.coordinator.async_set_updated_data(self.coordinator.data)


async def _async_run_ping(runtime: ClaudeSessionRuntime) -> None:
    try:
        answer = await runtime.async_ping()
        _LOGGER.info("Claude session ping ok: %r", answer.strip())
    except Exception as err:  # noqa: BLE001 - a scheduled ping must never crash HA
        _LOGGER.warning("Claude session ping failed: %s", err)


def _parse_hour_minute(value: str) -> tuple[int, int] | None:
    """Parse "HH:MM" or "HH:MM:SS" into (hour, minute); None if invalid.

    Browsers may hand back a seconds component for a time input, so we accept
    it and drop it rather than silently skipping the whole ping.
    """
    parts = str(value).strip().split(":")
    if len(parts) < 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def _schedule_pings(hass: HomeAssistant, entry: ConfigEntry,
                    runtime: ClaudeSessionRuntime) -> None:
    """(Re)register a time trigger for every configured ping time."""
    for unsub in runtime.ping_unsubs:
        unsub()
    runtime.ping_unsubs.clear()

    for value in entry.options.get(CONF_PING_TIMES, []):
        parsed = _parse_hour_minute(value)
        if parsed is None:
            _LOGGER.warning("Ignoring invalid ping time %r", value)
            continue
        hour, minute = parsed

        async def _fire(_now, _runtime=runtime):
            await _async_run_ping(_runtime)

        runtime.ping_unsubs.append(
            async_track_time_change(hass, _fire, hour=hour, minute=minute, second=0)
        )
        _LOGGER.info("Scheduled Claude ping at %02d:%02d", hour, minute)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the Claude Session integration from a config entry."""
    manager = ClaudeSessionManager(hass, entry)
    coordinator = ClaudeUsageCoordinator(hass, entry, manager)

    if coordinator.update_interval is not None:
        await coordinator.async_config_entry_first_refresh()

    runtime = ClaudeSessionRuntime(hass, entry, manager, coordinator)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = runtime

    _schedule_pings(hass, entry, runtime)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply a changed interval / ping schedule live (no reload, no phantom press)."""
    runtime: ClaudeSessionRuntime | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if runtime is not None:
        await runtime.async_apply_options()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the Claude Session integration from a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        runtime: ClaudeSessionRuntime = hass.data[DOMAIN].pop(entry.entry_id)
        for unsub in runtime.ping_unsubs:
            unsub()
    return unloaded
