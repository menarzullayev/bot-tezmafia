# tezmafia: rules for people and agents

## Delivery
- `main` changes only through a pull request with green CI. Never push to `main` directly.
- Conventional Commits. No AI attribution in commits or pull requests.
- Before a pull request: `uv run ruff format --check .`, `uv run ruff check .`, `uv run mypy tezmafia`,
  `uv run pytest`. Coverage: total at least 80 (`fail_under` in pyproject) and changed lines at least 80
  (`diff-cover-min: 80` in the CI caller).
- Dependencies: `pyproject.toml` ranges plus `uv.lock`; install with `uv sync --locked`.
- Never start the live bot from a session or a test. The live copy runs on the production PC; tests use fakes.

## Layout (L3)
- `tezmafia/modules/<feature>/{domain,application,infrastructure,presentation}`: feature code. `domain` imports no
  framework; features do not import each other except the named pairs in `pyproject.toml`
  (`[tool.importlinter]`, each with its reason).
- `tezmafia/shared/`: framework-free helpers and observability; imports no feature module.
- `tezmafia/runtime/`: the composition root (`app.py`: App, dispatcher, `run()`; `routing.py`; `store.py`). Only the entry
  point `tezmafia/__main__.py` imports it, plus the Mini App server's type-only import (named exception).
- `tezmafia/presentation/web/`: the Mini App server and its page (`static/index.html`).
- `tezmafia/qa_catalog.py`, `tezmafia/qa_gate.py`: the CI quality gate (100 scripted tickets through the real modules).
  A test tool, not product code; the CI job `QA gate` runs it.

## Texts
- User texts live in Fluent: `tezmafia/locales/<lang>/messages.ftl`, 11 languages. Every key in `uz`, `ru` and `en`,
  with the same variables (`check_fluent.py`). Other languages fall back to `uz`.
- Operator alerts, HTTP errors and refund answers are Uzbek only (`alert.*`, `api.*`, `pay.*`); ru and en carry copies.
- Nothing is translated by a script; translators edit the `.ftl` files.

## Operations
- `/health`, `/ready`, `/metrics` on 127.0.0.1 at `OPS_PORT`. A busy port is logged and the bot goes on.
- Healthchecks heartbeat with `HC_PING_KEY` (empty: no pings, the loop still runs). Sentry with `SENTRY_DSN`
  (empty: off). Both are read from the environment or `.env`; never print them.

## Safety
- Never commit `.env` or plain secrets. Secret files use sops with the public key in `.sops.yaml`; the private key
  stays with the owner.
- Never log or report tokens, passwords or private messages.
