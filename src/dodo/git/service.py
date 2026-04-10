from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodo.settings import Settings


class GitOperationError(RuntimeError):
    """Raised when a git command fails."""


class GitNotRepositoryError(GitOperationError):
    """Raised when the workspace is not a git repository."""


@dataclass(slots=True)
class GitCommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class GitService:
    def __init__(self, workspace_root: Path, settings: Settings) -> None:
        self.workspace_root = workspace_root.resolve()
        self.settings = settings

    async def is_repository(self) -> bool:
        result = await self._run("rev-parse", "--show-toplevel", check=False)
        return result.ok

    async def status(self) -> dict[str, Any]:
        await self._ensure_repository()
        branch_result = await self._run("branch", "--show-current")
        status_result = await self._run("status", "--short", "--branch")
        branch = branch_result.stdout.strip() or "HEAD"
        entries = [_parse_status_line(line) for line in status_result.stdout.splitlines()[1:] if line.strip()]
        return {
            "branch": branch,
            "is_clean": len(entries) == 0,
            "entries": entries,
            "raw": status_result.stdout.strip(),
        }

    async def diff(self, *, staged: bool = False, path: str | None = None) -> dict[str, Any]:
        await self._ensure_repository()
        args = ["diff", "--no-ext-diff", "--submodule=short"]
        if staged:
            args.append("--staged")
        if path:
            args.extend(["--", self._normalize_relative_path(path)])
        result = await self._run(*args)
        return {
            "staged": staged,
            "path": path,
            "diff": result.stdout.strip(),
        }

    async def branches(self) -> dict[str, Any]:
        await self._ensure_repository()
        result = await self._run("branch", "--list", "--no-color")
        branches: list[dict[str, Any]] = []
        current = None
        for raw in result.stdout.splitlines():
            line = raw.rstrip()
            if not line:
                continue
            is_current = line.startswith("*")
            name = line[2:] if is_current else line.strip()
            branches.append({"name": name, "current": is_current})
            if is_current:
                current = name
        return {"current": current, "branches": branches}

    async def create_branch(self, *, name: str, checkout: bool = True) -> dict[str, Any]:
        await self._ensure_repository()
        if not self.settings.git_allow_branch_create:
            raise GitOperationError("Branch creation is disabled by configuration.")
        branch_name = _validate_branch_name(name)
        if checkout:
            await self._run("switch", "-c", branch_name)
        else:
            await self._run("branch", branch_name)
        return {
            "branch": branch_name,
            "checked_out": checkout,
            "current": branch_name if checkout else (await self.branches())["current"],
        }

    async def checkout(self, *, ref: str) -> dict[str, Any]:
        await self._ensure_repository()
        target = ref.strip()
        if not target:
            raise GitOperationError("A branch or ref is required for checkout.")
        await self._run("switch", target)
        return {
            "current": (await self.branches())["current"],
        }

    async def commit(
        self,
        *,
        message: str,
        add_all: bool = True,
        paths: list[str] | None = None,
    ) -> dict[str, Any]:
        await self._ensure_repository()
        if not self.settings.git_auto_commit_enabled:
            raise GitOperationError("Auto-commit is disabled by configuration.")

        cleaned_message = message.strip()
        if not cleaned_message:
            raise GitOperationError("Commit message is required.")

        normalized_paths = [self._normalize_relative_path(path) for path in (paths or [])]
        if add_all:
            await self._run("add", "--all")
        elif normalized_paths:
            await self._run("add", "--", *normalized_paths)

        staged_check = await self._run("diff", "--cached", "--quiet", check=False)
        if staged_check.returncode == 0:
            raise GitOperationError("No staged changes available to commit.")
        if staged_check.returncode not in {0, 1}:
            raise GitOperationError(staged_check.stderr or staged_check.stdout or "Unable to inspect staged changes.")

        env = os.environ.copy()
        env.setdefault("GIT_AUTHOR_NAME", self.settings.git_author_name)
        env.setdefault("GIT_AUTHOR_EMAIL", self.settings.git_author_email)
        env.setdefault("GIT_COMMITTER_NAME", self.settings.git_author_name)
        env.setdefault("GIT_COMMITTER_EMAIL", self.settings.git_author_email)

        await self._run("commit", "-m", cleaned_message, env=env)
        rev = await self._run("rev-parse", "HEAD")
        return {
            "commit": rev.stdout.strip(),
            "message": cleaned_message,
        }

    async def blame(
        self,
        *,
        path: str,
        start_line: int = 1,
        end_line: int | None = None,
    ) -> dict[str, Any]:
        await self._ensure_repository()
        normalized = self._normalize_relative_path(path)
        start = max(1, int(start_line))
        end = max(start, int(end_line or start))
        result = await self._run("blame", "-L", f"{start},{end}", "--", normalized)
        return {
            "path": normalized,
            "start_line": start,
            "end_line": end,
            "content": result.stdout.strip(),
        }

    async def _ensure_repository(self) -> None:
        if not await self.is_repository():
            raise GitNotRepositoryError(
                f"Workspace {self.workspace_root} is not an initialized git repository."
            )

    async def _run(
        self,
        *args: str,
        check: bool = True,
        env: dict[str, str] | None = None,
    ) -> GitCommandResult:
        process = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=str(self.workspace_root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await process.communicate()
        result = GitCommandResult(
            args=tuple(args),
            returncode=process.returncode,
            stdout=stdout.decode("utf-8", errors="ignore"),
            stderr=stderr.decode("utf-8", errors="ignore"),
        )
        if check and not result.ok:
            message = result.stderr.strip() or result.stdout.strip() or "Git command failed."
            if "not a git repository" in message.lower():
                raise GitNotRepositoryError(message)
            raise GitOperationError(message)
        return result

    def _normalize_relative_path(self, value: str) -> str:
        raw = value.strip()
        if not raw:
            raise GitOperationError("Path is required.")
        candidate = (self.workspace_root / raw).resolve()
        if not candidate.is_relative_to(self.workspace_root):
            raise GitOperationError(f"Path escapes workspace: {value}")
        return str(candidate.relative_to(self.workspace_root))


def _parse_status_line(raw: str) -> dict[str, Any]:
    code = raw[:2]
    path = raw[3:].strip()
    return {
        "path": path,
        "index_status": code[:1].strip() or " ",
        "worktree_status": code[1:2].strip() or " ",
        "raw_status": code,
    }


def _validate_branch_name(value: str) -> str:
    branch = value.strip()
    if not branch:
        raise GitOperationError("Branch name is required.")
    if branch.startswith("-") or " " in branch or ".." in branch or branch.endswith("/"):
        raise GitOperationError(f"Invalid branch name: {value}")
    return branch
