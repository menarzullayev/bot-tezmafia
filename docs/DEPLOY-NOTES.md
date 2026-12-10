# Deploy notes (PR #37 and the closing PR)

- **Minimum SHA for a deploy:** the head of the first commit on `main` that contains PR #37 (operations: probes,
  heartbeat, Sentry scrubbing). PR #37 head at the time of writing: `68df539`. Earlier heads do not have the probes.
- **New variables** (all optional, empty or default = off): `HC_PING_KEY` (Healthchecks ping key), `SENTRY_DSN`
  (Sentry DSN), `OPS_PORT` (default `8797`, probes on `127.0.0.1` only). Defined in `.env.example`.
- **Port:** `OPS_PORT` (8797) for `/health`, `/ready`, `/metrics` on 127.0.0.1. The Mini App keeps `WEBAPP_PORT`
  (8796) and its own `/health`, reached through the tunnel. `scripts/webapp_preview.py` moved to 8798.
- **Not deployed:** nothing in these PRs is deployed by this session. No deploy, no restart of the live bot.
- **Live bot on this PC:** runs an older version. AutoDeploy is disabled (task `TezMafia AutoDeploy`, state
  `Disabled`). The update is a manual, owner-approved step after the merge.
- **Checks before a deploy:** CI green on the minimum SHA; `/health` returns 200 on the new process; `/ready` returns
  200 after the first Telegram call (within about a minute of start); one Healthchecks check turns green.
