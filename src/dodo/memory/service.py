from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from dodo.core.types import MemoryPointer
from dodo.settings import Settings


def _tokenize(text: str) -> set[str]:
    return {token.lower() for token in re.findall(r"[A-Za-z0-9_]{2,}", text)}


def _normalize_text(value: str) -> str:
    return value.strip().lower()


def _topic_priority(path: Path) -> int:
    stem = path.stem.lower()
    if any(fragment in stem for fragment in ("known-pitfalls", "known_pitfalls", "known-issues", "known_issues")):
        return 6
    if any(fragment in stem for fragment in ("architecture", "coding-style", "coding_style")):
        return 3
    return 0


CODE_FENCE_RE = re.compile(r"(^|\n)```")
CODE_LINE_RE = re.compile(
    r"^\s*(def |class |function |const |let |var |if |for |while |return |import |from |"
    r"export |async |await |try:|except |elif |with |SELECT |INSERT |UPDATE |DELETE )"
)
FRONTMATTER_RE = re.compile(r"\A---\n(?P<meta>.*?)\n---\n?", re.DOTALL)
USAGE_TAGS = {"usage", "guide", "manual", "reference", "docs", "documentation", "playbook"}
PITFALL_TAGS = {"pitfall", "pitfalls", "issue", "issues", "known-pitfalls", "known-issues", "gotchas"}
POINTER_ONLY_WARNING = (
    "WARNING: MEMORY.md should remain pointer-only; code or long content blocks were detected."
)


@dataclass(slots=True)
class TopicDocument:
    path: Path
    title: str
    content: str
    kind: str
    tags: set[str] = field(default_factory=set)
    metadata: dict[str, str] = field(default_factory=dict)


def _contains_code_like_memory(content: str) -> bool:
    if CODE_FENCE_RE.search(content):
        return True
    lines = [line.rstrip() for line in content.splitlines() if line.strip()]
    if not lines:
        return False

    code_like = 0
    inspected = lines[:80]
    for line in inspected:
        stripped = line.strip()
        if CODE_LINE_RE.match(stripped):
            code_like += 1
            continue
        punctuation = sum(1 for char in stripped if char in "{}[]();=<>:" or char == "`")
        if punctuation >= 6 and len(stripped) >= 24:
            code_like += 1
    return code_like >= 8 and code_like / max(len(inspected), 1) >= 0.35


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    match = FRONTMATTER_RE.match(raw)
    if not match:
        return {}, raw

    metadata: dict[str, str] = {}
    for line in match.group("meta").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        metadata[_normalize_text(key)] = value.strip()
    return metadata, raw[match.end() :]


def _split_csv(value: str | None) -> set[str]:
    if not value:
        return set()
    return {_normalize_text(item) for item in value.split(",") if item.strip()}


def _infer_topic_kind(path: Path, metadata: dict[str, str], content: str) -> str:
    explicit = _normalize_text(metadata.get("kind", ""))
    if explicit:
        return explicit

    blob = _normalize_text(f"{path.stem}\n{metadata.get('tags', '')}\n{content[:400]}")
    if any(tag in blob for tag in PITFALL_TAGS):
        return "pitfalls"
    if any(tag in blob for tag in USAGE_TAGS):
        return "usage"
    if "architecture" in blob:
        return "architecture"
    if "preference" in blob or "style" in blob:
        return "preference"
    return "topic"


def _build_topic_document(path: Path) -> TopicDocument | None:
    raw = path.read_text(encoding="utf-8")
    metadata, content = _parse_frontmatter(raw)
    content = content.strip()
    if not content or _contains_code_like_memory(content):
        return None

    return TopicDocument(
        path=path,
        title=metadata.get("title", "").strip() or path.stem,
        content=content,
        kind=_infer_topic_kind(path, metadata, content),
        tags=_split_csv(metadata.get("tags")),
        metadata=metadata,
    )


def _tool_name_variants(tool_name: str) -> set[str]:
    normalized = _normalize_text(tool_name)
    if not normalized:
        return set()
    return {
        normalized,
        normalized.replace("_", "-"),
        normalized.replace("_", " "),
    }


def _topic_mentions_tool(document: TopicDocument, tool_name: str) -> bool:
    haystack = _normalize_text(f"{document.title}\n{document.content}")
    return any(variant in haystack for variant in _tool_name_variants(tool_name))


def _truncate_topic_excerpt(content: str, *, max_lines: int, max_bytes: int) -> str:
    lines = content.splitlines()
    trimmed = "\n".join(lines[:max_lines])
    encoded = trimmed.encode("utf-8")
    if len(encoded) <= max_bytes:
        return trimmed.strip()

    encoded = encoded[:max_bytes]
    last_newline = encoded.rfind(b"\n")
    if last_newline != -1:
        encoded = encoded[:last_newline]
    return encoded.decode("utf-8", errors="ignore").strip()


class MemoryService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.memory_root = settings.memory_root
        self.hot_memory_path = self.memory_root / "MEMORY.md"
        self.topic_root = self.memory_root / "topics"
        self.history_root = self.memory_root / "history"
        self.topic_root.mkdir(parents=True, exist_ok=True)
        self.history_root.mkdir(parents=True, exist_ok=True)

    async def load_hot_memory(self) -> str:
        if not self.hot_memory_path.exists():
            return ""
        raw = self.hot_memory_path.read_text(encoding="utf-8")
        truncated = _truncate_hot_memory(
            raw,
            max_lines=self.settings.hot_memory_max_lines,
            max_bytes=self.settings.hot_memory_max_bytes,
        )
        if _contains_code_like_memory(raw) and POINTER_ONLY_WARNING not in truncated:
            truncated = truncated.rstrip() + "\n" + POINTER_ONLY_WARNING
        return truncated

    async def load_topic_pointers(
        self,
        query: str,
        *,
        limit: int | None = None,
        active_tool_names: set[str] | None = None,
    ) -> list[MemoryPointer]:
        limit = min(limit or self.settings.topic_memory_limit, self.settings.topic_memory_limit)
        tokens = _tokenize(query)
        active_tool_names = {_normalize_text(name) for name in (active_tool_names or set()) if name.strip()}
        candidates: list[tuple[int, MemoryPointer]] = []
        for path in sorted(self.topic_root.glob("*.md")):
            document = _build_topic_document(path)
            if document is None:
                continue

            related_active_tools = sorted(
                tool_name
                for tool_name in active_tool_names
                if _topic_mentions_tool(document, tool_name)
            )
            if document.kind == "usage" and related_active_tools:
                continue

            score = len(tokens & _tokenize(f"{document.title} {document.content}"))
            score += _topic_priority(path)
            if related_active_tools:
                if document.kind == "pitfalls":
                    score += 12 * len(related_active_tools)
                else:
                    score += 2 * len(related_active_tools)
            if score == 0 and not (document.kind == "pitfalls" and related_active_tools):
                continue

            excerpt = _truncate_topic_excerpt(
                document.content,
                max_lines=self.settings.topic_memory_excerpt_max_lines,
                max_bytes=self.settings.topic_memory_excerpt_max_bytes,
            )
            candidates.append(
                (
                    score,
                    MemoryPointer(
                        source="topic_file",
                        title=document.title,
                        path=str(path),
                        excerpt=excerpt,
                        metadata={
                            "kind": document.kind,
                            "related_active_tools": related_active_tools,
                        },
                    ),
                )
            )
        candidates.sort(key=lambda item: (-item[0], item[1].title))
        return [item[1] for item in candidates[:limit]]

    async def search_history(
        self,
        query: str,
        *,
        limit: int = 5,
    ) -> list[MemoryPointer]:
        if not query.strip():
            return []
        limit = min(limit, self.settings.history_result_limit)
        if self.settings.enable_rg_search and shutil.which("rg"):
            hits = await asyncio.to_thread(self._search_history_with_rg, query, limit)
            if hits:
                return hits

        needles = _tokenize(query)
        hits: list[MemoryPointer] = []
        for path in sorted(self.history_root.rglob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                payload = json.loads(line)
                haystack = json.dumps(payload, ensure_ascii=False)
                if needles and not any(token in haystack.lower() for token in needles):
                    continue
                hits.append(
                    MemoryPointer(
                        source="history_archive",
                        title=payload.get("event_type", path.stem),
                        path=str(path),
                        excerpt=haystack[:300],
                        metadata={"event_id": payload.get("event_id")},
                    )
                )
                if len(hits) >= limit:
                    return hits
        return hits

    async def assemble_memory_pointers(
        self,
        query: str,
        *,
        recent_tool_names: set[str] | None = None,
    ) -> list[MemoryPointer]:
        pointers: list[MemoryPointer] = []
        hot = await self.load_hot_memory()
        if hot:
            pointers.append(
                MemoryPointer(
                    source="hot_memory",
                    title="MEMORY.md",
                    path=str(self.hot_memory_path),
                    excerpt=hot,
                )
            )
        pointers.extend(
            await self.load_topic_pointers(
                query,
                active_tool_names=recent_tool_names,
            )
        )
        return pointers

    async def load_session_replay(
        self,
        session_id: str,
        *,
        exclude_run_id: str | None = None,
        run_limit: int | None = None,
        event_limit: int | None = None,
    ) -> str:
        session_dir = self.history_root / session_id
        if not session_dir.exists():
            return ""

        run_limit = run_limit or self.settings.session_replay_run_limit
        event_limit = event_limit or self.settings.session_replay_event_limit
        run_files = sorted(
            session_dir.glob("*.jsonl"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if exclude_run_id is not None:
            run_files = [path for path in run_files if path.stem != exclude_run_id]
        run_files = run_files[:run_limit]
        if not run_files:
            return ""

        lines: list[str] = []
        for path in reversed(run_files):
            try:
                raw_lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            entries = []
            for line in raw_lines:
                if not line.strip():
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            replay_entries = [self._summarize_replay_entry(entry) for entry in entries]
            replay_entries = [entry for entry in replay_entries if entry]
            if not replay_entries:
                continue
            lines.append(f"run {path.stem}:")
            for entry in replay_entries[-event_limit:]:
                lines.append(f"- {entry}")

        if not lines:
            return ""
        return "[session_replay]\n" + "\n".join(lines)

    def _search_history_with_rg(self, query: str, limit: int) -> list[MemoryPointer]:
        command = [
            "rg",
            "--fixed-strings",
            "--ignore-case",
            "--line-number",
            "--no-heading",
            "--color",
            "never",
            "--max-count",
            str(limit),
            query,
            str(self.history_root),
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
        hits: list[MemoryPointer] = []
        for line in completed.stdout.splitlines():
            if not line.strip():
                continue
            path_str, _, rest = line.partition(":")
            line_no, _, content = rest.partition(":")
            path = Path(path_str)
            hits.append(
                MemoryPointer(
                    source="history_archive",
                    title=path.stem,
                    path=str(path),
                    excerpt=content[:300],
                    metadata={"line": int(line_no) if line_no.isdigit() else None},
                )
            )
            if len(hits) >= limit:
                break
        return hits

    def _summarize_replay_entry(self, entry: dict) -> str | None:
        event_type = str(entry.get("event_type", ""))
        payload = entry.get("payload", {}) or {}

        if event_type == "tool_completed":
            tool_name = payload.get("tool_name", "tool")
            content = str(payload.get("content", "")).strip().replace("\n", " ")
            excerpt = content[:160] if content else "completed"
            return f"tool_completed({tool_name}): {excerpt}"
        if event_type == "safety_decision":
            return (
                f"safety_decision({payload.get('tool_name', 'tool')}): "
                f"{payload.get('decision', 'unknown')}"
            )
        if event_type == "compaction_applied":
            return f"compaction_applied: {payload.get('level', 'unknown')}"
        if event_type in {"run_completed", "run_failed"}:
            output = str(payload.get("output") or payload.get("error") or "").strip()
            excerpt = output[:160] if output else event_type
            return f"{event_type}: {excerpt}"
        if event_type == "approval_recorded":
            status = payload.get("status")
            approved = payload.get("approved")
            if status is not None:
                return f"approval_recorded: {status}"
            if approved is not None:
                return f"approval_recorded: approved={approved}"
        return None


def _truncate_hot_memory(content: str, *, max_lines: int, max_bytes: int) -> str:
    lines = content.splitlines()
    trimmed = "\n".join(lines[:max_lines])
    encoded = trimmed.encode("utf-8")
    truncated = len(lines) > max_lines

    if len(encoded) > max_bytes:
        encoded = encoded[:max_bytes]
        last_newline = encoded.rfind(b"\n")
        if last_newline != -1:
            encoded = encoded[:last_newline]
        trimmed = encoded.decode("utf-8", errors="ignore")
        truncated = True

    if truncated:
        trimmed = f"{trimmed}\nWARNING: MEMORY.md truncated to respect safety limits."
    return trimmed
