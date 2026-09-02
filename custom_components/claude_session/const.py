"""Constants for the Claude Session integration."""

DOMAIN = "claude_session"

# Field labels double as the storage keys (davinci style): with no translation
# files, Home Assistant shows the schema key itself as the field label, so these
# strings are what the user reads in the config/options dialog. Avoid angle
# brackets here — the frontend treats them as HTML tags.
CONF_EMAIL = "claude.ai email address"
CONF_IMAP_HOST = "IMAP host (optional, defaults to imap. plus the email domain)"
CONF_IMAP_PORT = "IMAP port"
CONF_IMAP_PASSWORD = "IMAP password"
# UI-only key for the options form, where the field may be left blank.
# What the user types is stored under CONF_IMAP_PASSWORD.
CONF_IMAP_PASSWORD_KEEP = "IMAP password (leave empty to keep the current one)"
CONF_USAGE_INTERVAL = "Usage poll interval in seconds (0 = off)"
CONF_PING_TIMES = "Ping times (add a time to auto-resume the session)"
CONF_PING_MODEL = "Model used for ping (claude-sonnet-5, claude-opus-4-8)"

# Internal data keys, never shown in the UI.
CONF_SESSION_KEY = "session_key"
CONF_ORGANIZATION_ID = "organization_id"

DEFAULT_IMAP_PORT = 993
DEFAULT_USAGE_INTERVAL = 300             # 5 minutes
MIN_USAGE_INTERVAL = 1                   # 0 disables, otherwise at least 1 s
DEFAULT_PING_MODEL = "claude-opus-4-8"   # matches api.py DEFAULT_MODEL

# HA device pages have no ordering field: they sort entities alphabetically by
# display name. Names are therefore picked so that alphabetical order is the
# order we want (digits sort before letters):
#   Claude usage 5-hour
#   Claude usage 7-day
#   Claude usage credits percent
#   Claude usage credits spent
# Unknown windows fall back to a title-cased name and sort after these.
USAGE_WINDOW_LABELS = {
    "five_hour": "5-hour",
    "seven_day": "7-day",
}

# extra_usage is the money-denominated credit pool and gets its own EUR and
# percent sensors; nimbus_quill is a per-model bucket the user does not want.
HIDDEN_USAGE_WINDOWS = {"extra_usage", "nimbus_quill"}

# The credit pool is reported both as a window and as a top-level spend block.
CREDIT_WINDOW = "extra_usage"

# The magic-link login (const carried over from login.py).
LOGIN_FROM = "mail.anthropic.com"
LOGIN_SUBJECT = "Your secure link to Claude.ai is here"
