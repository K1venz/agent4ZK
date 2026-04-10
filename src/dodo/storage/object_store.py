from __future__ import annotations

from hashlib import sha256
from pathlib import Path


class FileObjectStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    async def put_text(
        self,
        namespace: str,
        content: str,
        key: str | None = None,
    ) -> str:
        digest = key or sha256(content.encode("utf-8")).hexdigest()
        directory = self.root / namespace
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{digest}.txt"
        path.write_text(content, encoding="utf-8")
        return f"{namespace}/{path.name}"

    async def get_text(self, handle: str) -> str:
        path = self.root / handle
        return path.read_text(encoding="utf-8")

    async def put_bytes(
        self,
        namespace: str,
        content: bytes,
        *,
        suffix: str = ".bin",
        key: str | None = None,
    ) -> str:
        digest = key or sha256(content).hexdigest()
        directory = self.root / namespace
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{digest}{suffix}"
        path.write_bytes(content)
        return f"{namespace}/{path.name}"

    async def get_bytes(self, handle: str) -> bytes:
        path = self.root / handle
        return path.read_bytes()

    def path_for(self, handle: str) -> Path:
        return self.root / handle
