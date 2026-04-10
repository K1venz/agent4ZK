from __future__ import annotations

import json
from pathlib import Path

import pytest

from dodo.memory.service import MemoryService
from dodo.settings import Settings


def _build_service(tmp_path: Path) -> MemoryService:
    memory_root = tmp_path / "memory"
    memory_root.mkdir(parents=True, exist_ok=True)
    return MemoryService(
        Settings(
            memory_root=memory_root,
            object_store_root=tmp_path / "object_store",
            workspace_root=tmp_path / "workspace",
        )
    )


@pytest.mark.asyncio
async def test_hot_memory_truncates_by_line_and_bytes(tmp_path: Path) -> None:
    service = _build_service(tmp_path)
    line = "x" * 400
    content = "\n".join(f"{idx}:{line}" for idx in range(260))
    (service.memory_root / "MEMORY.md").write_text(content, encoding="utf-8")

    loaded = await service.load_hot_memory()

    assert "WARNING: MEMORY.md truncated" in loaded
    assert len(loaded.encode("utf-8")) <= 25 * 1024 + 120
    assert len(loaded.splitlines()) <= 202
    body = loaded.split("WARNING: MEMORY.md truncated", 1)[0]
    assert body.endswith("\n") or body.endswith("\r\n")


@pytest.mark.asyncio
async def test_hot_memory_warns_when_code_like_blocks_exist(tmp_path: Path) -> None:
    service = _build_service(tmp_path)
    (service.memory_root / "MEMORY.md").write_text(
        "# Memory Index\n\n```python\nprint('hello')\n```\n",
        encoding="utf-8",
    )

    loaded = await service.load_hot_memory()

    assert "WARNING: MEMORY.md should remain pointer-only" in loaded


@pytest.mark.asyncio
async def test_topic_selection_skips_usage_docs_for_active_tools_and_prefers_pitfalls(tmp_path: Path) -> None:
    service = _build_service(tmp_path)
    topic_root = service.topic_root
    topic_root.mkdir(parents=True, exist_ok=True)
    (topic_root / "git-commit-usage.md").write_text(
        "---\nkind: usage\ntags: git, docs\n---\nHow to use git_commit safely.\n",
        encoding="utf-8",
    )
    (topic_root / "git-commit-known-pitfalls.md").write_text(
        "---\nkind: pitfalls\ntags: git, known-pitfalls\n---\nWhen using git_commit, never assume git_push is allowed.\n",
        encoding="utf-8",
    )
    (topic_root / "architecture.md").write_text(
        "# Architecture\nUse RunService as the shared entry point.\n",
        encoding="utf-8",
    )

    pointers = await service.load_topic_pointers(
        "Please help me commit the workspace changes",
        active_tool_names={"git_commit"},
    )

    titles = [pointer.title for pointer in pointers]
    assert "git-commit-usage" not in titles
    assert "git-commit-known-pitfalls" in titles
    assert pointers[0].metadata["kind"] == "pitfalls"
    assert pointers[0].metadata["related_active_tools"] == ["git_commit"]


@pytest.mark.asyncio
async def test_topic_selection_ignores_code_heavy_memory_and_caps_at_five(tmp_path: Path) -> None:
    service = _build_service(tmp_path)
    topic_root = service.topic_root
    topic_root.mkdir(parents=True, exist_ok=True)
    for index in range(7):
        (topic_root / f"preference-{index}.md").write_text(
            f"# Preference {index}\nStore stable preference pointer {index}.\n",
            encoding="utf-8",
        )
    (topic_root / "code-snippets.md").write_text(
        "```python\n"
        "def demo():\n"
        "    return 1\n"
        "```\n"
        "```python\n"
        "def second():\n"
        "    return 2\n"
        "```\n"
        "```python\n"
        "def third():\n"
        "    return 3\n"
        "```\n",
        encoding="utf-8",
    )

    pointers = await service.load_topic_pointers("preference pointer")

    assert len(pointers) == 5
    assert all(pointer.title != "code-snippets" for pointer in pointers)


@pytest.mark.asyncio
async def test_assemble_memory_pointers_loads_full_hot_memory_and_tool_aware_topics(tmp_path: Path) -> None:
    service = _build_service(tmp_path)
    (service.memory_root / "MEMORY.md").write_text(
        "# Dodo Memory Index\n- topics/architecture.md\n- topics/known-pitfalls.md\n",
        encoding="utf-8",
    )
    (service.topic_root / "run-test-known-pitfalls.md").write_text(
        "---\nkind: pitfalls\n---\nrun_test can fail if the framework command is unavailable.\n",
        encoding="utf-8",
    )

    pointers = await service.assemble_memory_pointers(
        "please validate this change",
        recent_tool_names={"run_test"},
    )

    assert pointers[0].title == "MEMORY.md"
    assert "topics/architecture.md" in pointers[0].excerpt
    assert any(pointer.title == "run-test-known-pitfalls" for pointer in pointers[1:])


@pytest.mark.asyncio
async def test_history_search_reads_archived_jsonl(tmp_path: Path) -> None:
    service = _build_service(tmp_path)
    history_root = service.history_root / "sess_1"
    history_root.mkdir(parents=True)
    with (history_root / "run_1.jsonl").open("w", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "event_id": "evt_1",
                    "event_type": "tool_completed",
                    "payload": {"content": "Needle appears in archived history"},
                },
                ensure_ascii=False,
            )
        )
        handle.write("\n")

    hits = await service.search_history("Needle")

    assert hits
    assert hits[0].source == "history_archive"
