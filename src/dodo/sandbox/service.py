from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path
from typing import Any

from dodo.settings import Settings


class SandboxService:
    def __init__(self, workspace_root: Path, settings: Settings) -> None:
        self.workspace_root = workspace_root
        self.settings = settings

    async def status(self) -> dict[str, Any]:
        docker_path = shutil.which("docker")
        docker_installed = docker_path is not None
        docker_available = False
        docker_version: str | None = None
        error: str | None = None

        if docker_installed:
            docker_available, docker_version, error = await asyncio.to_thread(
                self._probe_docker,
                docker_path,
            )

        return {
            "sandbox": {
                "provider": "docker",
                "workspace_root": str(self.workspace_root),
                "installed": docker_installed,
                "available": docker_available,
                "version": docker_version,
                "error": error,
            }
        }

    def _probe_docker(self, docker_path: str) -> tuple[bool, str | None, str | None]:
        try:
            process = subprocess.run(
                [docker_path, "version", "--format", "{{.Server.Version}}"],
                check=False,
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            return False, None, str(exc)
        if process.returncode != 0:
            message = (process.stderr or process.stdout or "docker unavailable").strip()
            return False, None, message
        return True, (process.stdout or "").strip() or None, None
