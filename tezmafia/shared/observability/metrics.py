"""Prometheus metrics. No user_id or chat_id labels: their cardinality is unbounded."""

from prometheus_client import Gauge

LAST_TELEGRAM_SUCCESS = Gauge("bot_telegram_last_success_timestamp_seconds", "Last successful Telegram API call")
