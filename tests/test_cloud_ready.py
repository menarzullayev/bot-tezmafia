"""Cloud-safe operation: only production polls, /health for deploy checks, auto-deploy decisions."""

from __future__ import annotations

import subprocess

import pytest
from aiohttp.test_utils import TestClient, TestServer

from scripts.windows import autodeploy
from scripts.windows.autodeploy import decide
from tezmafia.runtime import app as app_mod
from tezmafia.runtime import app as runtime_app


@pytest.mark.asyncio
async def test_bot_refuses_to_poll_without_the_production_flag(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here: a cloud copy with only the token
    monkeypatch.setenv("BOT_TOKEN", "1:TEST")
    monkeypatch.delenv("TEZMAFIA_PRODUCTION", raising=False)
    polled = []
    monkeypatch.setattr(runtime_app, "Bot", lambda *a, **k: polled.append("bot"))
    with pytest.raises(SystemExit) as exit_info:
        await app_mod.run()
    assert exit_info.value.code == app_mod.NOT_PRODUCTION != app_mod.ALREADY_RUNNING  # supervisor keeps retrying
    assert polled == []
    assert not (tmp_path / "data").exists()


@pytest.mark.asyncio
async def test_health_reports_commit_and_uptime(tmp_path, monkeypatch) -> None:
    from tests.test_bot_e2e import FakeBot, _settings
    from tezmafia.presentation.web.server import build_app
    from tezmafia.runtime.app import App
    from tezmafia.runtime.store import Store

    monkeypatch.chdir(tmp_path)
    store = Store(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await store.init()
    async with TestClient(TestServer(build_app(App(_settings(), store, FakeBot())))) as client:  # type: ignore[arg-type]
        r = await client.get("/health")
        body = await r.json()
        assert r.status == 200
        assert body["ok"] is True
        assert body["commit"]
        assert body["uptime_s"] >= 0
        assert r.headers["Cache-Control"] == "no-store"
        assert set(body) == {"ok", "commit", "started_at", "uptime_s"}  # nothing about users or config
    await store.engine.dispose()


@pytest.mark.parametrize(
    ("head", "remote", "touches_bot", "ci", "expected"),
    [
        ("a", "a", True, "success", "idle"),
        ("a", "b", False, "none", "pull"),  # docs or another project: pull without restarting the bot
        ("a", "b", True, "success", "deploy"),
        ("a", "b", True, "pending", "wait"),
        ("a", "b", True, "none", "wait"),  # CI not started yet
        ("a", "b", True, "failure", "skip"),  # red CI never reaches production
        ("a", "b", True, "cancelled", "skip"),
    ],
)
def test_autodeploy_only_ships_green_bot_changes(head, remote, touches_bot, ci, expected) -> None:
    assert decide(head, remote, touches_bot, ci) == expected


# ---- local test gate (no CI service) ------------------------------------------------------------------------


class _Done:
    def __init__(self, code: int, out: str = "") -> None:
        self.returncode, self.stdout, self.stderr = code, out, ""


def _gate_env(monkeypatch, tmp_path, git_calls):
    logs: list[str] = []
    monkeypatch.setattr(autodeploy, "log", logs.append)
    monkeypatch.setattr(autodeploy, "sh", lambda *cmd, **kw: git_calls.append(cmd) or "")
    monkeypatch.setattr(autodeploy.tempfile, "mkdtemp", lambda prefix="": str(tmp_path))
    return logs


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        (["docs/x.md"], False),
        (["README.md", "docs/decisions/D1.md", "design/a.png"], False),
        ([".github/workflows/ci.yml"], False),
        (["tezmafia/engine.py"], True),
        (["pyproject.toml"], True),
        (["docs/x.md", "tezmafia/locales/uz/messages.ftl"], True),  # one code file is enough
        (["scripts/windows/supervisor.py"], True),
        ([], False),
    ],
)
def test_touches_bot_ignores_only_docs_and_design(changed, expected) -> None:
    assert autodeploy.touches_bot(changed) is expected


def test_gate_runs_the_same_three_checks_as_ci() -> None:
    cmds = autodeploy.gate_commands("py")
    assert [c[2] for c in cmds] == ["ruff", "pytest", "tezmafia.qa_gate"]
    assert cmds[0][3:] == ["check", "tezmafia", "tests", "scripts"]  # the exact lint scope CI uses


def test_gate_passes_only_when_every_check_passes(monkeypatch, tmp_path) -> None:
    git_calls: list = []
    _gate_env(monkeypatch, tmp_path, git_calls)
    seen: list = []
    monkeypatch.setenv("TEZMAFIA_PRODUCTION", "1")  # the real flag must never reach the tests

    def runner(cmd, **kw):
        seen.append((cmd, kw))
        return _Done(0)

    assert autodeploy.local_gate("abcdef1234", runner) == "success"
    assert len(seen) == 3
    env = seen[0][1]["env"]
    assert "TEZMAFIA_PRODUCTION" not in env
    assert env["BOT_TOKEN"].startswith("0000000000:")
    assert env["DATABASE_URL"].endswith(":memory:")
    assert seen[0][1]["cwd"] == tmp_path  # never the live checkout
    assert any(c[:3] == ("git", "worktree", "remove") for c in git_calls)  # the throwaway checkout is cleaned up


@pytest.mark.parametrize("failing", [0, 1, 2])
def test_gate_fails_on_any_failing_check_and_stops_there(monkeypatch, tmp_path, failing) -> None:
    git_calls: list = []
    logs = _gate_env(monkeypatch, tmp_path, git_calls)
    ran: list = []

    def runner(cmd, **kw):
        ran.append(cmd)
        return _Done(1 if len(ran) - 1 == failing else 0, "boom detail")

    assert autodeploy.local_gate("abcdef1234", runner) == "failure"
    assert len(ran) == failing + 1  # later checks are not run
    assert any("FAILED" in line and "boom detail" in line for line in logs)
    assert any(c[:3] == ("git", "worktree", "remove") for c in git_calls)


def test_gate_fails_on_timeout_and_on_checkout_error(monkeypatch, tmp_path) -> None:
    git_calls: list = []
    logs = _gate_env(monkeypatch, tmp_path, git_calls)

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    assert autodeploy.local_gate("abcdef1234", slow) == "failure"
    assert any("timeout" in line for line in logs)

    def broken_sh(*cmd, **kw):
        if cmd[:3] == ("git", "worktree", "add"):
            raise RuntimeError("bad object")
        return ""

    monkeypatch.setattr(autodeploy, "sh", broken_sh)
    assert autodeploy.local_gate("abcdef1234", lambda *a, **k: _Done(0)) == "failure"
    assert any("could not check out" in line for line in logs)


def test_step_does_not_rerun_the_gate_for_a_commit_already_judged(monkeypatch) -> None:
    answers = {("git", "rev-parse", "HEAD"): "aaa", ("git", "rev-parse", "origin/main"): "bbb"}
    monkeypatch.setattr(autodeploy, "sh", lambda *cmd, **kw: answers.get(cmd, ""))

    def must_not_run(*a, **k):
        raise AssertionError("gate re-run for a commit that already failed")

    monkeypatch.setattr(autodeploy, "local_gate", must_not_run)
    autodeploy.step({"failed": "bbb"})  # returns quietly
    monkeypatch.setattr(autodeploy, "local_gate", lambda sha: "failure")
    monkeypatch.setattr(autodeploy, "notify", lambda text: None)
    monkeypatch.setattr(autodeploy, "log", lambda line: None)
    monkeypatch.setattr(autodeploy, "save_state", lambda state: None)
    answers[("git", "diff", "--name-only", "aaa", "bbb")] = "tezmafia/engine.py"
    state: dict = {}
    autodeploy.step(state)  # a different new commit is judged: red gate -> reported once, not deployed
    assert state["failed"] == "bbb"
