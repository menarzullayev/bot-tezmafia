"""Error reporting to Sentry, without tokens, passwords, user ids or message text (L3 PR 9).

Only the message template of a log line is sent (no arguments), and no local variables, breadcrumbs, request data
or automatic integrations. The bot token is redacted as a literal value and as a token-shaped string.
"""

import logging
import re
from typing import Any

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.types import Event, Hint

_TOKEN = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")
_URL_PASSWORD = re.compile(r"(://[^:/@\s]*:)[^@\s/]+(@)")
_secrets: list[str] = []


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        for secret in _secrets:
            value = value.replace(secret, "[token]")
        value = _TOKEN.sub("[token]", value)
        return _URL_PASSWORD.sub(r"\1[password]\2", value)
    if isinstance(value, dict):
        return {key: _redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def scrub(event: Event, hint: Hint) -> Event:
    # Log arguments carry user and chat ids: keep only the message template.
    entry = event.get("logentry")
    if entry:
        record = hint.get("log_record")
        if record is not None and isinstance(record.msg, dict):
            message = str(record.msg.get("event", ""))  # structlog: the event name only
        else:
            message = str(entry.get("message", ""))
        event["logentry"] = {"message": message}
        if "message" in event:  # the SDK also copies the formatted text to the top level
            event["message"] = message
    event.pop("extra", None)
    cleaned: Event = _redact(event)
    return cleaned


def init_error_reporting(dsn: str, environment: str, bot_token: str, transport: Any = None) -> None:
    """Start Sentry when a DSN is set; an empty DSN turns error reporting off."""
    if not dsn:
        return
    _secrets[:] = [bot_token] if bot_token else []
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        before_send=scrub,
        # Handlers and aiogram log and swallow errors: only ERROR records become events.
        integrations=[LoggingIntegration(level=None, event_level=logging.ERROR)],
        data_collection={
            "user_info": False,
            "stack_frame_variables": False,
            "http_bodies": [],
            "cookies": {"mode": "off"},
            "url_query_params": {"mode": "off"},
            "database_query_data": False,
            "queues": False,
        },
        max_breadcrumbs=0,
        auto_enabling_integrations=False,
        transport=transport,  # tests pass a fake transport; production leaves it None
    )
