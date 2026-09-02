"""Self-contained claude.ai client and magic-link login for Home Assistant.

Ported from the standalone claude_client.py / login.py so the integration has
no external file dependencies. All network and IMAP calls are blocking and are
meant to be run inside the executor by the coordinator.
"""

import base64
import email as email_lib
from email.header import decode_header
import imaplib
import json
import re
import secrets
import time
import uuid

import cloudscraper

from .const import LOGIN_FROM, LOGIN_SUBJECT

BASE_URL = "https://claude.ai/api"
AUTH_BASE = "https://claude.ai/api/auth"
DEFAULT_MODEL = "claude-opus-4-8"
DEFAULT_TIMEZONE = "Europe/Berlin"
DEFAULT_LOCALE = "en-US"

RATE_LIMIT_RETRIES = 4
RATE_LIMIT_BACKOFF = 15

# The API only checks that these are present, never their exact content.
HCAPTCHA_TOKEN = "DUMMY_TOKEN_TEST"
CLIENT_PLATFORM = "web_claude_ai"
CLIENT_VERSION = "1.0.0"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"
)

MAGIC_LINK_RE = re.compile(
    r"https://claude\.ai/magic-link#[^\s\"'<>]*?\b([0-9a-f]{32})\b"
)
IMAP_POLL_SECONDS = 2
IMAP_TIMEOUT_SECONDS = 180

# Per-request network timeout (connect+read). A stalled request must not
# block a Home Assistant executor thread forever. Streamed completions read
# many chunks, so they get a longer ceiling.
REQUEST_TIMEOUT = 30
STREAM_TIMEOUT = 120
IMAP_SOCKET_TIMEOUT = 30


class ClaudeApiError(RuntimeError):
    """A claude.ai API call returned an error status."""

    def __init__(self, status_code, body, url=""):
        """Initialize the ClaudeApiError with status code, body, and optional URL."""
        self.status_code = status_code
        self.body = body
        super().__init__(f"HTTP {status_code} at {url}: {body}")

    @property
    def session_invalid(self):
        """True when the error means the session cookie is no longer valid."""
        return self.status_code in (401, 403) and "account_session_invalid" in (self.body or "")


class LoginError(RuntimeError):
    """The magic-link login could not complete."""


def new_message_uuid():
    """UUIDv7 the way the browser generates them for turn_message_uuids."""
    generator = getattr(uuid, "uuid7", None)
    if generator is not None:
        return str(generator())
    timestamp_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    value = (
        (timestamp_ms << 80)
        | (0x7 << 76)
        | (secrets.randbits(12) << 64)
        | (0b10 << 62)
        | secrets.randbits(62)
    )
    return str(uuid.UUID(int=value))


# --- API client ------------------------------------------------------------


class ClaudeClient:
    """Minimal client: usage, create conversation, send a ping message."""

    def __init__(self, session_key, organization_id, model=None,
                 timezone=DEFAULT_TIMEZONE, locale=DEFAULT_LOCALE):
        """Initialize Claude API client with session credentials and preferences."""
        self.session_key = session_key
        self.organization_id = organization_id
        self.model = model or DEFAULT_MODEL
        self.timezone = timezone
        self.locale = locale
        self.scraper = cloudscraper.create_scraper()
        self.headers = {
            "Cookie": f"sessionKey={session_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": "https://claude.ai",
            "Referer": "https://claude.ai/chats",
            "anthropic-client-platform": CLIENT_PLATFORM,
        }

    def _org_url(self, *parts):
        return "/".join(
            [f"{BASE_URL}/organizations/{self.organization_id}", *(str(p) for p in parts)]
        )

    @staticmethod
    def _read_body(response):
        body = response.text
        if body:
            return body
        try:
            return b"".join(response.iter_content()).decode("utf-8", errors="replace")
        except (OSError, AssertionError, NotImplementedError):
            return ""

    @classmethod
    def _check(cls, response, url=""):
        if response.status_code >= 400:
            body = cls._read_body(response)[:1000]
            response.close()
            raise ClaudeApiError(response.status_code, body, url)
        return response

    def get_usage(self):
        """Usage windows (five_hour, seven_day, ...) with utilization and reset."""
        url = self._org_url("usage")
        response = self.scraper.get(url, headers=self.headers, timeout=REQUEST_TIMEOUT)
        self._check(response, url)
        return response.json()

    def create_conversation(self, name="", model=None):
        """Create a new conversation."""
        url = self._org_url("chat_conversations")
        payload = {
            "uuid": str(uuid.uuid4()),
            "name": name,
            "include_conversation_preferences": True,
        }
        model = model or self.model
        if model:
            payload["model"] = model
        response = self.scraper.post(url, headers=self.headers, json=payload, timeout=REQUEST_TIMEOUT)
        self._check(response, url)
        return response.json()

    def send_message(self, conversation_id, prompt, model=None,
                     effort="high", thinking_mode="auto"):
        """Send a message and consume the SSE response; return the answer text."""
        url = self._org_url("chat_conversations", conversation_id, "completion")
        payload = {
            "prompt": prompt,
            "timezone": self.timezone,
            "locale": self.locale,
            "model": model or self.model,
            "effort": effort,
            "thinking_mode": thinking_mode,
            "rendering_mode": "messages",
            "turn_message_uuids": {
                "human_message_uuid": new_message_uuid(),
                "assistant_message_uuid": new_message_uuid(),
            },
        }
        headers = {**self.headers, "Accept": "text/event-stream"}
        response = self._post_with_backoff(url, headers, payload)
        self._check(response, url)
        try:
            return self._consume_stream(response)
        finally:
            response.close()

    def _post_with_backoff(self, url, headers, payload):
        delay = RATE_LIMIT_BACKOFF
        for _ in range(RATE_LIMIT_RETRIES):
            response = self.scraper.post(url, headers=headers, json=payload, stream=True, timeout=STREAM_TIMEOUT)
            if response.status_code != 429:
                return response
            response.close()
            time.sleep(delay)
            delay *= 2
        return self.scraper.post(url, headers=headers, json=payload, stream=True, timeout=STREAM_TIMEOUT)

    @staticmethod
    def _consume_stream(response):
        parts = []
        for raw_line in response.iter_lines():
            if isinstance(raw_line, bytes):
                raw_line = raw_line.decode("utf-8", errors="replace")
            if not raw_line or not raw_line.startswith("data:"):
                continue
            data = raw_line[len("data:"):].strip()
            if not data or data == "[DONE]":
                continue
            try:
                event = json.loads(data)
            except json.JSONDecodeError:
                continue
            if "completion" in event:
                parts.append(event.get("completion") or "")
                continue
            if event.get("type") == "content_block_delta":
                delta = event.get("delta", {})
                if delta.get("type") == "text_delta":
                    parts.append(delta.get("text") or "")
        return "".join(parts)


# --- magic-link login ------------------------------------------------------


def _login_headers(anonymous_id, device_id):
    return {
        "Origin": "https://claude.ai",
        "Referer": "https://claude.ai/login",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "anthropic-anonymous-id": anonymous_id,
        "anthropic-device-id": device_id,
        "anthropic-client-platform": CLIENT_PLATFORM,
        "anthropic-client-version": CLIENT_VERSION,
        "x-activity-session-id": str(uuid.uuid4()),
    }


def _decode(value):
    out = ""
    for text, enc in decode_header(value or ""):
        out += text.decode(enc or "utf-8", "replace") if isinstance(text, bytes) else text
    return out


def _message_bodies(msg):
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        if part.get_content_type() in ("text/plain", "text/html"):
            payload = part.get_payload(decode=True)
            if payload:
                yield payload.decode("utf-8", "replace")


def nonce_from_text(text):
    """Extract nonce from text using MAGIC_LINK_RE pattern; return None if not found."""
    match = MAGIC_LINK_RE.search(text)
    return match.group(1) if match else None


def _fetch_nonce(imap_cfg, send_time, timeout=IMAP_TIMEOUT_SECONDS):
    """Poll IMAP for the fresh login email and return its nonce; mark it read."""
    deadline = time.monotonic() + timeout
    with imaplib.IMAP4_SSL(imap_cfg["host"], int(imap_cfg["port"]), timeout=IMAP_SOCKET_TIMEOUT) as imap:
        imap.login(imap_cfg["user"], imap_cfg["password"])
        while time.monotonic() < deadline:
            imap.select("INBOX")
            _, data = imap.search(None, "FROM", LOGIN_FROM)
            for email_id in reversed(data[0].split() if data and data[0] else []):
                typ, raw = imap.fetch(email_id, "(RFC822)")
                if typ != "OK" or not raw or not raw[0]:
                    continue
                msg = email_lib.message_from_bytes(raw[0][1])
                if LOGIN_SUBJECT not in _decode(msg.get("Subject")):
                    continue
                date = email_lib.utils.parsedate_to_datetime(msg.get("Date"))
                if date and date.timestamp() < send_time - 30:
                    continue
                for text in _message_bodies(msg):
                    nonce = nonce_from_text(text)
                    if nonce:
                        imap.store(email_id, "+FLAGS", "\\Deleted")
                        imap.expunge()
                        return nonce
            time.sleep(IMAP_POLL_SECONDS)
    raise LoginError("No login email with a usable nonce arrived in time.")


def perform_login(email, imap_cfg, anonymous_id, device_id):
    """Run the whole magic-link flow; return (session_key, organization_id).

    Blocking: sends the email, waits for it over IMAP, verifies the nonce.
    """
    scraper = cloudscraper.create_scraper()
    headers = _login_headers(anonymous_id, device_id)

    methods = scraper.get(
        f"{AUTH_BASE}/login_methods",
        params={"email": email, "source": "claude-ai"},
        headers=headers,
        timeout=REQUEST_TIMEOUT,
    )
    if methods.status_code != 200:
        raise LoginError(f"login_methods failed: HTTP {methods.status_code}")
    if "magic_link" not in methods.json().get("methods", []):
        raise LoginError(f"magic_link login not available for {email}")

    send_time = time.time()
    send_body = {
        "utc_offset": -120,
        "email_address": email,
        "login_intent": None,
        "locale": "en-US",
        "return_to": None,
        "client_attestation": {"hcaptcha_token": HCAPTCHA_TOKEN},
        "source": "claude",
    }
    delay = RATE_LIMIT_BACKOFF
    for _ in range(RATE_LIMIT_RETRIES):
        send = scraper.post(f"{AUTH_BASE}/send_magic_link", headers=headers, json=send_body, timeout=REQUEST_TIMEOUT)
        if send.status_code != 429:
            break
        time.sleep(delay)
        delay *= 2
    if send.status_code != 200:
        raise LoginError(f"send_magic_link failed: HTTP {send.status_code} {send.text[:200]}")

    nonce = _fetch_nonce(imap_cfg, send_time)

    verify = scraper.post(
        f"{AUTH_BASE}/verify_magic_link",
        headers={**headers, "Referer": "https://claude.ai/"},
        timeout=REQUEST_TIMEOUT,
        json={
            "credentials": {
                "method": "nonce",
                "nonce": nonce,
                "encoded_email_address": base64.b64encode(email.encode()).decode(),
            },
            "locale": "en-US",
            "client_attestation": {"hcaptcha_token": HCAPTCHA_TOKEN},
            "source": "claude",
        },
    )
    if verify.status_code != 200:
        raise LoginError(f"verify_magic_link failed: HTTP {verify.status_code} {verify.text[:200]}")

    session_key = scraper.cookies.get("sessionKey")
    if not session_key:
        raise LoginError("verify succeeded but no sessionKey cookie was set")

    account = (verify.json().get("account") or {})
    org_id = None
    for membership in account.get("memberships") or []:
        org = membership.get("organization") or {}
        if "chat" in (org.get("capabilities") or []):
            org_id = org.get("uuid")
            break
    if not org_id and account.get("memberships"):
        org_id = (account["memberships"][0].get("organization") or {}).get("uuid")

    return session_key, org_id
