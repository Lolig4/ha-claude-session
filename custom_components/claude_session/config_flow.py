"""Config and options flow for Claude Session (everything via the UI)."""

import re
from typing import Any
import uuid

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .api import LoginError, perform_login
from .const import (
    CONF_EMAIL,
    CONF_IMAP_HOST,
    CONF_IMAP_PASSWORD,
    CONF_IMAP_PASSWORD_KEEP,
    CONF_IMAP_PORT,
    CONF_ORGANIZATION_ID,
    CONF_PING_MODEL,
    CONF_PING_TIMES,
    CONF_SESSION_KEY,
    CONF_USAGE_INTERVAL,
    DEFAULT_IMAP_PORT,
    DEFAULT_PING_MODEL,
    DEFAULT_USAGE_INTERVAL,
    DOMAIN,
    MIN_USAGE_INTERVAL,
)
from .coordinator import CONF_ANONYMOUS_ID, CONF_DEVICE_ID

_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?$")


# --- helpers ---------------------------------------------------------------


def parse_ping_times(values: list[str]) -> list[str]:
    """Normalise a list of typed HH:MM(:SS) chips to deduped HH:MM.

    Empty list means auto-ping is off. Raises ValueError on a bad chip.
    """
    times: list[str] = []
    for value in values or []:
        text = str(value).strip()
        if not text:
            continue  # an added-but-unfilled time field is not an error
        match = _TIME_RE.match(text)
        if not match:
            raise ValueError(value)
        normalised = f"{int(match.group(1)):02d}:{match.group(2)}"
        if normalised not in times:
            times.append(normalised)
    return times


def _validate_usage_interval(value) -> int:
    value = int(value)
    if value < 0:
        raise ValueError
    if value and value < MIN_USAGE_INTERVAL:
        return MIN_USAGE_INTERVAL
    return value


def _imap_config(email: str, host: str | None, port, password: str) -> dict:
    """Build the IMAP config, deriving the host from the email when omitted.

    Number selectors hand back floats, so the port is coerced to int.
    """
    if not host and "@" in email:
        host = "imap." + email.split("@", 1)[1]
    return {
        "host": host,
        "port": int(port) if port else DEFAULT_IMAP_PORT,
        "user": email,
        "password": password,
    }


async def _async_try_login(hass, email, imap_cfg, anonymous_id, device_id):
    return await hass.async_add_executor_job(
        perform_login, email, imap_cfg, anonymous_id, device_id
    )


# --- schema pieces ---------------------------------------------------------

_TEXT = selector.TextSelector()
_PASSWORD = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


def _interval_selector():
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0, max=86400, step=1, mode=selector.NumberSelectorMode.BOX,
            unit_of_measurement="s",
        )
    )


def _port_selector():
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=1, max=65535, step=1, mode=selector.NumberSelectorMode.BOX
        )
    )


def _ping_times_selector():
    """Start with no field; an add button appends one time picker at a time.

    TimeSelector has no `multiple`, but a multiple text selector of type=time
    renders each entry as a real time input. Empty list = auto-ping off.
    """
    return selector.TextSelector(
        selector.TextSelectorConfig(
            type=selector.TextSelectorType.TIME, multiple=True
        )
    )


def _suggested(user_input: dict) -> dict:
    """Values used to re-populate the form after an error.

    Blank ping-time entries are dropped so an added-but-unfilled time picker
    does not reappear on the redrawn form.
    """
    values = dict(user_input)
    values[CONF_PING_TIMES] = [
        t for t in values.get(CONF_PING_TIMES) or [] if str(t).strip()
    ]
    return values


class ClaudeSessionConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Initial setup: collect credentials, then verify by logging in."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Handle the initial step where user provides credentials."""
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL]
            await self.async_set_unique_id(email.lower())
            self._abort_if_unique_id_configured()

            try:
                interval = _validate_usage_interval(user_input[CONF_USAGE_INTERVAL])
                ping_times = parse_ping_times(user_input.get(CONF_PING_TIMES, []))
            except (ValueError, TypeError):
                errors["base"] = "Enter a non-negative interval and valid HH:MM ping times"
            else:
                anonymous_id = f"claudeai.v1.{uuid.uuid4()}"
                device_id = str(uuid.uuid4())
                imap_cfg = _imap_config(
                    email,
                    user_input.get(CONF_IMAP_HOST),
                    user_input.get(CONF_IMAP_PORT),
                    user_input[CONF_IMAP_PASSWORD],
                )
                try:
                    session_key, org_id = await _async_try_login(
                        self.hass, email, imap_cfg, anonymous_id, device_id
                    )
                except LoginError:
                    errors["base"] = "Login failed - check the email address and IMAP settings"
                else:
                    return self.async_create_entry(
                        title=email,
                        data={
                            CONF_EMAIL: email,
                            CONF_IMAP_HOST: imap_cfg["host"],
                            CONF_IMAP_PORT: imap_cfg["port"],
                            CONF_IMAP_PASSWORD: user_input[CONF_IMAP_PASSWORD],
                            CONF_SESSION_KEY: session_key,
                            CONF_ORGANIZATION_ID: org_id,
                            CONF_ANONYMOUS_ID: anonymous_id,
                            CONF_DEVICE_ID: device_id,
                        },
                        options={
                            CONF_USAGE_INTERVAL: interval,
                            CONF_PING_TIMES: ping_times,
                            CONF_PING_MODEL: user_input.get(CONF_PING_MODEL, ""),
                        },
                    )

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): _TEXT,
                vol.Optional(CONF_IMAP_HOST, default=""): _TEXT,
                vol.Required(CONF_IMAP_PORT, default=DEFAULT_IMAP_PORT): _port_selector(),
                vol.Required(CONF_IMAP_PASSWORD): _PASSWORD,
                vol.Required(
                    CONF_USAGE_INTERVAL, default=DEFAULT_USAGE_INTERVAL
                ): _interval_selector(),
                vol.Optional(CONF_PING_TIMES, default=[]): _ping_times_selector(),
                vol.Optional(CONF_PING_MODEL, default=DEFAULT_PING_MODEL): _TEXT,
            }
        )
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, _suggested(user_input))
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Return an options flow handler for this config entry."""
        return ClaudeSessionOptionsFlow()


class ClaudeSessionOptionsFlow(config_entries.OptionsFlow):
    """Edit monitoring interval, ping schedule and IMAP settings from the UI.

    Home Assistant injects the read-only ``config_entry`` property for us.
    """

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Handle options flow initialization."""
        errors: dict[str, str] = {}
        data = dict(self.config_entry.data)
        options = dict(self.config_entry.options)

        if user_input is not None:
            try:
                interval = _validate_usage_interval(user_input[CONF_USAGE_INTERVAL])
                ping_times = parse_ping_times(user_input.get(CONF_PING_TIMES, []))
            except (ValueError, TypeError):
                errors["base"] = "Enter a non-negative interval and valid HH:MM ping times"
            else:
                imap_cfg = _imap_config(
                    data[CONF_EMAIL],
                    user_input.get(CONF_IMAP_HOST),
                    user_input.get(CONF_IMAP_PORT),
                    user_input.get(CONF_IMAP_PASSWORD_KEEP)
                    or data.get(CONF_IMAP_PASSWORD),
                )
                data.update(
                    {
                        CONF_IMAP_HOST: imap_cfg["host"],
                        CONF_IMAP_PORT: imap_cfg["port"],
                        CONF_IMAP_PASSWORD: imap_cfg["password"],
                    }
                )
                self.hass.config_entries.async_update_entry(self.config_entry, data=data)
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_USAGE_INTERVAL: interval,
                        CONF_PING_TIMES: ping_times,
                        CONF_PING_MODEL: user_input.get(CONF_PING_MODEL, ""),
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_USAGE_INTERVAL,
                    default=options.get(CONF_USAGE_INTERVAL, DEFAULT_USAGE_INTERVAL),
                ): _interval_selector(),
                vol.Optional(
                    CONF_PING_TIMES,
                    default=options.get(CONF_PING_TIMES, []),
                ): _ping_times_selector(),
                vol.Optional(
                    CONF_PING_MODEL,
                    default=options.get(CONF_PING_MODEL) or DEFAULT_PING_MODEL,
                ): _TEXT,
                vol.Optional(
                    CONF_IMAP_HOST, default=data.get(CONF_IMAP_HOST) or ""
                ): _TEXT,
                vol.Required(
                    CONF_IMAP_PORT, default=data.get(CONF_IMAP_PORT, DEFAULT_IMAP_PORT)
                ): _port_selector(),
                vol.Optional(CONF_IMAP_PASSWORD_KEEP): _PASSWORD,
            }
        )
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, _suggested(user_input))
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
