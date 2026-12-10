"""The startup alert shows the commit of the running code (L3 PR 6: the path was one level too high before)."""

from pathlib import Path

from tezmafia.runtime.app import REPO_ROOT, _build_label


def _repo(tmp_path: Path, head: str, ref_file: str | None = None, sha: str | None = None) -> Path:
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text(head, encoding="utf-8")
    if ref_file and sha:
        (git / ref_file).write_text(sha + "\n", encoding="utf-8")
    return tmp_path


def test_branch_head_gives_short_commit(tmp_path: Path) -> None:
    root = _repo(tmp_path, "ref: refs/heads/main\n", "refs/heads/main", "0123456789abcdef0123456789abcdef01234567")
    assert _build_label(root) == "0123456"


def test_detached_head_gives_short_commit(tmp_path: Path) -> None:
    root = _repo(tmp_path, "fedcba9876543210fedcba9876543210fedcba98\n")
    assert _build_label(root) == "fedcba9"


def test_missing_git_is_unknown(tmp_path: Path) -> None:
    assert _build_label(tmp_path) == "unknown"


def test_default_root_is_the_repository_root() -> None:
    assert (REPO_ROOT / "pyproject.toml").is_file()
    assert (REPO_ROOT / "tezmafia" / "runtime" / "app.py").is_file()
