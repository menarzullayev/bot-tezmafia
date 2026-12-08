"""Auto-deploy on the production PC: when origin/main moves and its local test gate is green, pull, restart, verify.

Runs hidden as the "TezMafia AutoDeploy" scheduled task (pythonw). Cloud sessions merge PRs; this is the only
thing that touches the live bot. The gate does not depend on a CI service: it runs the same checks CI runs
(ruff, pytest, the QA gate) on a throwaway checkout of the new commit. Steps and outcomes go to data/logs/autodeploy.log; a failed deploy DMs the owner
once per commit. The supervisor restarts the bot after we stop it, so a deploy is: pull, stop, wait for /health to
report the new commit.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # the repository root
REPO = ROOT
LOGS = ROOT / "data" / "logs"
STATE = ROOT / "data" / "autodeploy.json"
HEALTH = "http://127.0.0.1:8796/health"
INTERVAL = 90
HEALTH_TIMEOUT = 150
GATE_TIMEOUT = 1500  # seconds per check
GATE_ENV = {"BOT_TOKEN": "0000000000:AAFakeTokenForCiOnlyNotReal", "DATABASE_URL": "sqlite+aiosqlite:///:memory:"}
NON_BOT_PREFIXES = ("docs/", "design/", ".github/")  # changes that never need a restart, with any *.md
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(line: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / "autodeploy.log", "a", encoding="utf-8") as fh:
        fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {line}\n")


def sh(*cmd: str, cwd: Path = REPO, timeout: int = 300) -> str:
    out = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
    if out.returncode:
        raise RuntimeError(f"{' '.join(cmd)}: {out.stderr.strip() or out.stdout.strip()}")
    return out.stdout.strip()


def decide(head: str, remote: str, touches_bot: bool, ci: str) -> str:
    """What to do with origin/main: idle | pull (docs/other projects only) | wait | skip | deploy."""
    if head == remote:
        return "idle"
    if not touches_bot:
        return "pull"
    return {"success": "deploy", "pending": "wait", "none": "wait"}.get(ci, "skip")


def touches_bot(changed: list[str]) -> bool:
    """True when any changed file can alter the running bot (docs, design files, workflows and *.md cannot)."""
    return any(not (p.startswith(NON_BOT_PREFIXES) or p.endswith(".md")) for p in changed)


def gate_commands(py: str) -> list[list[str]]:
    """The checks CI runs: lint, the test suite, the 100-ticket QA gate."""
    return [
        [py, "-m", "ruff", "check", "tezmafia", "tests", "scripts"],
        [py, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"],
        [py, "-m", "tezmafia.qa_gate"],
    ]


def local_gate(sha: str, runner=subprocess.run) -> str:
    """success | failure for a commit, judged by running the checks on a throwaway checkout (no CI service needed).

    Never runs against the live checkout or the live database, and never carries the production flag or token.
    """
    work = Path(tempfile.mkdtemp(prefix="tezmafia-gate-"))
    try:
        sh("git", "worktree", "add", "--detach", "--force", str(work), sha)
        py = str(ROOT / ".venv-win" / "Scripts" / "python.exe")
        env = {**os.environ, **GATE_ENV, "PYTHONPATH": str(work)}
        env.pop("TEZMAFIA_PRODUCTION", None)
        for cmd in gate_commands(py):
            name = " ".join(cmd[1:4])
            try:
                done = runner(
                    cmd,
                    cwd=work,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=GATE_TIMEOUT,
                    creationflags=NO_WINDOW,
                )
            except subprocess.TimeoutExpired:
                log(f"gate {sha[:7]}: timeout in {name}")
                return "failure"
            if done.returncode:
                tail = " | ".join((done.stdout + done.stderr).strip().splitlines()[-5:])
                log(f"gate {sha[:7]}: FAILED {name}: {tail}")
                return "failure"
        return "success"
    except RuntimeError as exc:
        log(f"gate {sha[:7]}: could not check out: {exc}")
        return "failure"
    finally:
        try:
            sh("git", "worktree", "remove", "--force", str(work))
        except RuntimeError:
            pass
        shutil.rmtree(work, ignore_errors=True)


def install_locked() -> None:
    """Install uv.lock's versions into the live venv. Not `uv sync`: that rebuilds a venv under the running bot."""
    LOGS.mkdir(parents=True, exist_ok=True)
    req = LOGS / "requirements.lock.txt"
    sh("uv", "export", "--frozen", "--no-emit-project", "-q", "-o", str(req), cwd=ROOT)
    py = str(ROOT / ".venv-win" / "Scripts" / "python.exe")
    sh("uv", "pip", "install", "-q", "--python", py, "-r", str(req), cwd=ROOT)
    sh("uv", "pip", "install", "-q", "--python", py, "--no-deps", "-e", ".", cwd=ROOT)


def env_value(key: str) -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def notify(text: str) -> None:
    token, owner = env_value("BOT_TOKEN"), env_value("OWNER_ID")
    if not (token and owner):
        return
    data = urllib.parse.urlencode({"chat_id": owner, "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=20).read()
    except OSError as exc:
        log(f"notify failed: {exc!r}")


def health_commit() -> str:
    try:
        with urllib.request.urlopen(HEALTH, timeout=5) as r:
            return json.loads(r.read()).get("commit", "")
    except OSError, ValueError:
        return ""


def stop_bot() -> None:
    # The bot runs as pythonw.exe (venv launcher + base interpreter); match the command line, not the name.
    sh(
        "powershell",
        "-NoProfile",
        "-Command",
        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '-m tezmafia\"?\\s*$' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }",
    )


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state), encoding="utf-8")


def step(state: dict) -> None:
    sh("git", "fetch", "-q", "origin", "main")
    head, remote = sh("git", "rev-parse", "HEAD"), sh("git", "rev-parse", "origin/main")
    if head == remote:
        return
    if state.get("failed") == remote:
        return  # already judged and reported; a newer commit is needed
    changed = sh("git", "diff", "--name-only", head, remote).splitlines()
    bot_changed = touches_bot(changed)
    ci = local_gate(remote) if bot_changed else "none"
    action = decide(head, remote, bot_changed, ci)
    if action == "wait":
        return
    if action == "skip":
        if state.get("failed") != remote:
            log(f"skip {remote[:7]}: gate {ci}")
            notify(f"⚠️ TezMafia: {remote[:7]} not deployed, local gate is {ci}. See data/logs/autodeploy.log.")
            state["failed"] = remote
            save_state(state)
        return
    sh("git", "pull", "--ff-only", "-q", "origin", "main")
    if action == "pull":
        log(f"pulled {remote[:7]} (no bot changes, no restart)")
        return
    if "pyproject.toml" in changed or "uv.lock" in changed:
        install_locked()
    log(f"deploy {head[:7]} -> {remote[:7]}")
    stop_bot()
    deadline = time.time() + HEALTH_TIMEOUT
    while time.time() < deadline:
        time.sleep(5)
        if remote.startswith(health_commit() or "-"):
            log(f"live {remote[:7]}")
            state.pop("failed", None)
            save_state(state)
            return
    log(f"health check failed for {remote[:7]}")
    notify(
        f"❌ TezMafia: deployed {remote[:7]} but /health does not report it after {HEALTH_TIMEOUT}s. Check data/logs."
    )
    state["failed"] = remote
    save_state(state)


def main() -> int:
    state = load_state()
    log("autodeploy started")
    while True:
        try:
            step(state)
        except Exception as exc:  # keep the loop alive; a broken step is logged and retried next round
            log(f"error: {exc!r}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    sys.exit(main())
