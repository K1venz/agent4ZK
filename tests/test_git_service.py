from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dodo.git.service import GitService
from dodo.settings import Settings


def _git(cwd: Path, *args: str) -> str:
    process = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return process.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")


@pytest.mark.asyncio
async def test_git_service_status_and_diff(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("hello\nworld\n", encoding="utf-8")

    settings = Settings(workspace_root=repo)
    service = GitService(repo, settings)

    status = await service.status()
    diff = await service.diff()

    assert status["branch"] == "main"
    assert status["is_clean"] is False
    assert status["entries"][0]["path"] == "README.md"
    assert "+world" in diff["diff"]


@pytest.mark.asyncio
async def test_git_service_branch_checkout_and_commit(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "feature.txt").write_text("draft\n", encoding="utf-8")

    settings = Settings(
        workspace_root=repo,
        git_author_name="Dodo",
        git_author_email="dodo@example.com",
    )
    service = GitService(repo, settings)

    created = await service.create_branch(name="feature/runtime-store")
    commit = await service.commit(message="add feature", add_all=True)
    branches = await service.branches()

    assert created["branch"] == "feature/runtime-store"
    assert created["current"] == "feature/runtime-store"
    assert len(commit["commit"]) == 40
    assert branches["current"] == "feature/runtime-store"
    assert any(item["name"] == "feature/runtime-store" for item in branches["branches"])
