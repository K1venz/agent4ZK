from __future__ import annotations

import asyncio
import json
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodo.core.types import SearchHit
from dodo.memory.service import MemoryService
from dodo.settings import Settings


TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")


def _tokenize(text: str) -> list[str]:
    return [match.group(0).lower() for match in TOKEN_RE.finditer(text)]


def _embed(text: str, *, dims: int = 32) -> list[float]:
    vector = [0.0] * dims
    for token in _tokenize(text):
        index = hash(token) % dims
        vector[index] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=False))


@dataclass(slots=True)
class PgVectorBackend:
    dsn: str

    async def ensure_schema(self) -> bool:
        try:
            import psycopg
        except Exception:
            return False

        def _run() -> bool:
            try:
                with psycopg.connect(self.dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("create extension if not exists vector")
                        cursor.execute(
                            """
                            create table if not exists code_chunks (
                              chunk_id text primary key,
                              path text not null,
                              title text not null,
                              excerpt text not null,
                              embedding vector(32)
                            )
                            """
                        )
                    conn.commit()
                return True
            except Exception:
                return False

        return await asyncio.to_thread(_run)

    async def upsert_chunks(self, rows: list[dict[str, Any]]) -> int:
        try:
            import psycopg
        except Exception:
            return 0

        def _run() -> int:
            try:
                with psycopg.connect(self.dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("create extension if not exists vector")
                        cursor.execute(
                            """
                            create table if not exists code_chunks (
                              chunk_id text primary key,
                              path text not null,
                              title text not null,
                              excerpt text not null,
                              embedding vector(32)
                            )
                            """
                        )
                        for row in rows:
                            cursor.execute(
                                """
                                insert into code_chunks (chunk_id, path, title, excerpt, embedding)
                                values (%s, %s, %s, %s, %s::vector)
                                on conflict (chunk_id) do update set
                                  path = excluded.path,
                                  title = excluded.title,
                                  excerpt = excluded.excerpt,
                                  embedding = excluded.embedding
                                """,
                                (
                                    row["chunk_id"],
                                    row["path"],
                                    row["title"],
                                    row["excerpt"],
                                    json.dumps(row["embedding"]),
                                ),
                            )
                    conn.commit()
                return len(rows)
            except Exception:
                return 0

        return await asyncio.to_thread(_run)

    async def search(self, query: str, *, limit: int) -> list[SearchHit]:
        try:
            import psycopg
        except Exception:
            return []
        vector = _embed(query)

        def _run() -> list[SearchHit]:
            try:
                with psycopg.connect(self.dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute(
                            """
                            create table if not exists code_chunks (
                              chunk_id text primary key,
                              path text not null,
                              title text not null,
                              excerpt text not null,
                              embedding vector(32)
                            )
                            """
                        )
                        cursor.execute(
                            """
                            select path, title, excerpt, 1 - (embedding <=> %s::vector) as score
                            from code_chunks
                            order by embedding <=> %s::vector
                            limit %s
                            """,
                            (json.dumps(vector), json.dumps(vector), limit),
                        )
                        rows = cursor.fetchall()
            except Exception:
                return []
            return [
                SearchHit(
                    source="pgvector",
                    path=row[0],
                    title=row[1],
                    excerpt=row[2],
                    score=float(row[3] or 0.0),
                )
                for row in rows
            ]

        return await asyncio.to_thread(_run)


class SearchService:
    def __init__(
        self,
        *,
        settings: Settings,
        memory_service: MemoryService,
    ) -> None:
        self.settings = settings
        self.memory_service = memory_service
        self.workspace_root = settings.workspace_root.resolve()
        self.vector_backend = (
            PgVectorBackend(settings.search_pgvector_dsn)
            if settings.search_pgvector_dsn
            else None
        )

    async def search(
        self,
        query: str,
        *,
        limit: int | None = None,
        include_history: bool = True,
    ) -> list[SearchHit]:
        limit = limit or self.settings.search_result_limit
        lexical = await self._lexical_search(query, limit=limit)
        semantic = await self._semantic_search(query, limit=limit)
        history = await self._history_hits(query, limit=min(limit, self.settings.history_result_limit)) if include_history else []
        return self._fuse(lexical=lexical, semantic=semantic, history=history, limit=limit)

    async def index_workspace(self, *, limit_files: int | None = None) -> dict[str, Any]:
        if self.vector_backend is None:
            return {"backend": "disabled", "indexed": 0}
        ready = await self.vector_backend.ensure_schema()
        if not ready:
            return {"backend": "unavailable", "indexed": 0}
        rows: list[dict[str, Any]] = []
        indexed_files = 0
        for path in sorted(self.workspace_root.rglob("*")):
            if not path.is_file():
                continue
            if limit_files is not None and indexed_files >= limit_files:
                break
            try:
                content = path.read_text(encoding="utf-8")
            except Exception:
                continue
            relative = str(path.relative_to(self.workspace_root))
            excerpt = _excerpt(content, "")
            rows.append(
                {
                    "chunk_id": relative,
                    "path": relative,
                    "title": path.name,
                    "excerpt": excerpt,
                    "embedding": _embed(content[:4000]),
                }
            )
            indexed_files += 1
        indexed = await self.vector_backend.upsert_chunks(rows)
        return {"backend": "pgvector", "indexed": indexed}

    async def _lexical_search(self, query: str, *, limit: int) -> list[SearchHit]:
        if self.settings.enable_rg_search and shutil.which("rg"):
            hits = await asyncio.to_thread(self._lexical_with_rg, query, limit)
            if hits:
                return hits
        results: list[SearchHit] = []
        lower = query.lower()
        for path in sorted(self.workspace_root.rglob("*")):
            if not path.is_file():
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except Exception:
                continue
            if lower not in content.lower():
                continue
            results.append(
                SearchHit(
                    source="workspace",
                    path=str(path.relative_to(self.workspace_root)),
                    title=path.name,
                    excerpt=_excerpt(content, lower),
                    score=1.0,
                )
            )
            if len(results) >= limit:
                break
        return results

    def _lexical_with_rg(self, query: str, limit: int) -> list[SearchHit]:
        command = [
            "rg",
            "--no-heading",
            "--color",
            "never",
            "--line-number",
            "--ignore-case",
            "--max-count",
            str(limit),
            "--fixed-strings",
            query,
            str(self.workspace_root),
        ]
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
        except OSError:
            return []
        if completed.returncode not in {0, 1}:
            return []
        hits: list[SearchHit] = []
        for line in completed.stdout.splitlines():
            path_str, _, rest = line.partition(":")
            line_no, _, content = rest.partition(":")
            hits.append(
                SearchHit(
                    source="workspace",
                    path=str(Path(path_str).resolve().relative_to(self.workspace_root)),
                    title=Path(path_str).name,
                    excerpt=content[:280],
                    score=1.0,
                    metadata={"line": int(line_no) if line_no.isdigit() else None},
                )
            )
            if len(hits) >= limit:
                break
        return hits

    async def _semantic_search(self, query: str, *, limit: int) -> list[SearchHit]:
        if self.vector_backend is not None:
            hits = await self.vector_backend.search(query, limit=limit)
            if hits:
                return hits

        query_vector = _embed(query)
        results: list[SearchHit] = []
        for path in sorted(self.workspace_root.rglob("*")):
            if not path.is_file():
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except Exception:
                continue
            score = _cosine(query_vector, _embed(content[:4000]))
            if score <= 0:
                continue
            results.append(
                SearchHit(
                    source="semantic",
                    path=str(path.relative_to(self.workspace_root)),
                    title=path.name,
                    excerpt=_excerpt(content, query.lower()),
                    score=score,
                )
            )
        results.sort(key=lambda item: item.score, reverse=True)
        return results[:limit]

    async def _history_hits(self, query: str, *, limit: int) -> list[SearchHit]:
        pointers = await self.memory_service.search_history(query, limit=limit)
        return [
            SearchHit(
                source="history",
                path=item.path,
                title=item.title,
                excerpt=item.excerpt,
                score=0.6,
                metadata=item.metadata,
            )
            for item in pointers
        ]

    def _fuse(
        self,
        *,
        lexical: list[SearchHit],
        semantic: list[SearchHit],
        history: list[SearchHit],
        limit: int,
    ) -> list[SearchHit]:
        combined: dict[tuple[str, str], SearchHit] = {}
        for rank, item in enumerate(lexical, start=1):
            key = (item.source, item.path)
            combined[key] = item.model_copy(update={"score": item.score + (1 / (rank + 10))})
        for rank, item in enumerate(semantic, start=1):
            key = (item.source, item.path)
            existing = combined.get(key)
            boost = item.score + (1 / (rank + 20))
            if existing is None or boost > existing.score:
                combined[key] = item.model_copy(update={"score": boost})
        for rank, item in enumerate(history, start=1):
            key = (item.source, item.path)
            existing = combined.get(key)
            boost = item.score + (1 / (rank + 30))
            if existing is None or boost > existing.score:
                combined[key] = item.model_copy(update={"score": boost})
        results = sorted(combined.values(), key=lambda item: item.score, reverse=True)
        return results[:limit]


def _excerpt(content: str, needle: str, *, width: int = 240) -> str:
    lowered = content.lower()
    index = lowered.find(needle) if needle else 0
    if index < 0:
        return content[:width]
    start = max(0, index - width // 4)
    end = min(len(content), start + width)
    return content[start:end].replace("\n", " ")
