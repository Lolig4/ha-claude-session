"""Session manager and usage coordinator for Claude Session."""

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ClaudeApiError, ClaudeClient, LoginError, perform_login
from .const import (
    CONF_EMAIL,
    CONF_IMAP_HOST,
    CONF_IMAP_PASSWORD,
    CONF_IMAP_PORT,
    CONF_ORGANIZATION_ID,
    CONF_PING_MODEL,
    CONF_SESSION_KEY,
    CONF_USAGE_INTERVAL,
    DEFAULT_IMAP_PORT,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

# The reusable throwaway ping chat, kept in the entry so it is created once.
CONF_PING_CONVERSATION = "ping_conversation_id"
CONF_ANONYMOUS_ID = "anonymous_id"
CONF_DEVICE_ID = "device_id"

PING_PROMPT = "Reply only: 1"
PING_CHAT_NAME = "PING"


class ClaudeSessionManager:
    """Holds the session and transparently re-logs-in when the cookie dies."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the session manager."""
        self.hass = hass
        self.entry = entry
        self.session_valid = True
        self.last_login_error: str | None = None

    @property
    def _data(self) -> dict:
        return dict(self.entry.data)

    def _client(self) -> ClaudeClient:
        data = self._data
        return ClaudeClient(
            data.get(CONF_SESSION_KEY),
            data.get(CONF_ORGANIZATION_ID),
            model=self.entry.options.get(CONF_PING_MODEL) or None,
        )

    def _imap_cfg(self) -> dict:
        data = self._data
        return {
            "host": data.get(CONF_IMAP_HOST),
            "port": data.get(CONF_IMAP_PORT, DEFAULT_IMAP_PORT),
            "user": data.get(CONF_EMAIL),
            "password": data.get(CONF_IMAP_PASSWORD),
        }

    def _relogin_blocking(self) -> tuple[str, str]:
        data = self._data
        if not data.get(CONF_IMAP_HOST) or not data.get(CONF_IMAP_PASSWORD):
            raise LoginError("IMAP is not configured, cannot renew the session")
        return perform_login(
            data.get(CONF_EMAIL),
            self._imap_cfg(),
            data.get(CONF_ANONYMOUS_ID),
            data.get(CONF_DEVICE_ID),
        )

    async def _async_store_session(self, session_key: str, org_id: str | None) -> None:
        data = self._data
        data[CONF_SESSION_KEY] = session_key
        if org_id:
            data[CONF_ORGANIZATION_ID] = org_id
        self.hass.config_entries.async_update_entry(self.entry, data=data)

    async def async_relogin(self) -> None:
        """Fetch a fresh session cookie via the magic-link flow and store it."""
        _LOGGER.info("Renewing claude.ai session for %s", self._data.get(CONF_EMAIL))
        session_key, org_id = await self.hass.async_add_executor_job(self._relogin_blocking)
        await self._async_store_session(session_key, org_id)
        self.session_valid = True
        self.last_login_error = None

    async def async_run(self, func):
        """Run a blocking client call; on an invalid session relogin and retry once.

        `func` takes a ClaudeClient and returns a value.
        """
        try:
            result = await self.hass.async_add_executor_job(func, self._client())
            self.session_valid = True
        except ClaudeApiError as err:
            if not err.session_invalid:
                raise
            _LOGGER.warning("Session cookie rejected, attempting relogin")
            self.session_valid = False
        else:
            return result

        try:
            await self.async_relogin()
        except LoginError as err:
            self.last_login_error = str(err)
            raise UpdateFailed(f"Session expired and relogin failed: {err}") from err

        return await self.hass.async_add_executor_job(func, self._client())

    async def async_get_usage(self) -> dict:
        """Fetch current usage statistics, with automatic session renewal if needed."""
        return await self.async_run(lambda client: client.get_usage())

    async def async_ping(self) -> str:
        """Send the minimal ping message, creating the throwaway chat once."""
        conv_id = self._data.get(CONF_PING_CONVERSATION)

        if not conv_id:
            created = await self.async_run(
                lambda client: client.create_conversation(name=PING_CHAT_NAME)
            )
            conv_id = created["uuid"]
            data = self._data
            data[CONF_PING_CONVERSATION] = conv_id
            self.hass.config_entries.async_update_entry(self.entry, data=data)

        return await self.async_run(
            lambda client: client.send_message(
                conv_id, PING_PROMPT, effort="low", thinking_mode="off"
            )
        )


class ClaudeUsageCoordinator(DataUpdateCoordinator):
    """Polls usage windows at the configured interval (0 disables polling)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, manager: ClaudeSessionManager) -> None:
        """Initialize the usage coordinator."""
        self.manager = manager
        interval = entry.options.get(CONF_USAGE_INTERVAL, 0)
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval) if interval else None,
        )

    async def _async_update_data(self) -> dict:
        try:
            return await self.manager.async_get_usage()
        except ClaudeApiError as err:
            raise UpdateFailed(str(err)) from err
