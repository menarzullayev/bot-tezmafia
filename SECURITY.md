# Security

Report a vulnerability privately to the repository owner (GitHub: **Security → Report a vulnerability** when enabled).
Do not open a public issue.

If a token, key or session file leaks: revoke it first (BotFather `/revoke`, Telegram **Devices**), then remove it from
the history. The bot token, the Healthchecks ping key and the Sentry DSN are secrets; they live in `.env` or in sops
files, never in the repository, logs or error reports (the Sentry scrubber redacts the token and passwords in URLs).
