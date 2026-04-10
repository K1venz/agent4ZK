from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

from dodo.core.types import ContextModifier, ToolObservation
from dodo.editing.service import EditPreviewInput
from dodo.git.service import GitNotRepositoryError, GitOperationError, GitService
from dodo.testing.service import TestFrameworkNotDetectedError, TestServiceError
from dodo.tools.base import ToolExecutionContext, build_tool


def _resolve_path(workspace_root: Path, value: str) -> Path:
    path = (workspace_root / value).resolve()
    root = workspace_root.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"path escapes workspace: {value}")
    return path


def _summarize_paths(arguments: dict, key: str = "path") -> str:
    value = arguments.get(key)
    if isinstance(value, list):
        return ", ".join(str(item) for item in value[:6])
    if value is None:
        return ""
    return str(value)


def _classifier_input_from_command(arguments: dict) -> str:
    return str(arguments.get("command", "")).strip()


def _classifier_input_from_write(arguments: dict) -> str:
    path = _summarize_paths(arguments)
    content = str(arguments.get("content", ""))
    return (
        f"path={path}; append={bool(arguments.get('append', False))}; "
        f"content_chars={len(content)}"
    )


def _classifier_input_from_patch(arguments: dict) -> str:
    path = _summarize_paths(arguments)
    old_text = str(arguments.get("old_text", ""))
    new_text = str(arguments.get("new_text", ""))
    return (
        f"path={path}; replace_all={bool(arguments.get('replace_all', False))}; "
        f"old_chars={len(old_text)}; new_chars={len(new_text)}"
    )


def _classifier_input_from_edit(arguments: dict) -> str:
    path = _summarize_paths(arguments)
    return (
        f"path={path}; replace_all={bool(arguments.get('replace_all', False))}; "
        f"append={bool(arguments.get('append', False))}; reason={arguments.get('reason', '')}"
    )


def _classifier_input_from_git_commit(arguments: dict) -> str:
    return (
        f"message={arguments.get('message', '')}; "
        f"add_all={bool(arguments.get('add_all', True))}; "
        f"paths={_summarize_paths(arguments, 'paths')}"
    )


def _classifier_input_from_git_ref(arguments: dict) -> str:
    return json.dumps(arguments, ensure_ascii=False, sort_keys=True)


def _classifier_input_from_test(arguments: dict) -> str:
    return (
        f"target={arguments.get('target', '')}; "
        f"coverage={bool(arguments.get('coverage', False))}"
    )


async def _read_file(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    path = _resolve_path(context.workspace_root, arguments["path"])
    content = path.read_text(encoding="utf-8")
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="read_file",
        success=True,
        content=content,
        context_modifier=ContextModifier(
            summary=f"Read file {path.name}",
            writes_context=False,
        ),
    )


async def _search_text(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    query = str(arguments.get("pattern") or arguments.get("query") or "").strip()
    base = _resolve_path(context.workspace_root, arguments.get("path", "."))
    output_mode = str(arguments.get("output_mode", "content"))
    glob = arguments.get("glob")
    head_limit = int(arguments.get("head_limit", context.settings.search_result_limit))
    offset = max(0, int(arguments.get("offset", 0)))
    case_sensitive = bool(arguments.get("case_sensitive", False))
    matches: list[str] = []

    if not query:
        return ToolObservation(
            call_id=arguments["_call_id"],
            tool_name="search_text",
            success=False,
            content="No search query provided.",
            context_modifier=ContextModifier(summary="Skipped empty search query"),
        )

    if query and context.settings.enable_rg_search and shutil.which("rg"):
        command = [
            "rg",
            "--no-heading",
            "--color",
            "never",
            "--line-number",
        ]
        if not case_sensitive:
            command.append("--ignore-case")
        if glob:
            command.extend(["--glob", str(glob)])
        if output_mode == "files_with_matches":
            command.append("--files-with-matches")
        elif output_mode == "count":
            command.append("--count")
        command.extend(
            [
                "--max-count",
                str(max(1, head_limit + offset)),
                "--fixed-strings",
                query,
                str(base),
            ]
        )
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(context.workspace_root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _stderr = await process.communicate()
        lines = stdout.decode("utf-8", errors="ignore").splitlines()
        matches = lines[offset : offset + head_limit]

    if not matches:
        lowered = query.lower()
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            if glob and not path.match(str(glob)):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue

            relative = path.relative_to(context.workspace_root)
            file_matches: list[str] = []
            count = 0
            for line_no, line in enumerate(text.splitlines(), start=1):
                haystack = line if case_sensitive else line.lower()
                needle = query if case_sensitive else lowered
                if needle and needle not in haystack:
                    continue
                count += 1
                if output_mode == "files_with_matches":
                    file_matches = [str(relative)]
                    break
                if output_mode == "count":
                    continue
                file_matches.append(f"{relative}:{line_no}:{line.strip()}")
            if output_mode == "count" and count:
                file_matches = [f"{relative}:{count}"]
            matches.extend(file_matches)
            if len(matches) >= head_limit + offset:
                break
        matches = matches[offset : offset + head_limit]

    content = "\n".join(matches) if matches else "No matches found."
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="search_text",
        success=True,
        content=content,
        context_modifier=ContextModifier(summary=f"Searched text for '{query}'"),
    )


async def _list_files(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    base = _resolve_path(context.workspace_root, arguments.get("path", "."))
    pattern = arguments.get("pattern", "*")
    files = sorted(
        str(path.relative_to(context.workspace_root))
        for path in base.rglob(pattern)
        if path.is_file()
    )
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="list_files",
        success=True,
        content="\n".join(files[:200]) if files else "No files found.",
        context_modifier=ContextModifier(summary=f"Listed files under {base.name}"),
    )


async def _open_file_chunk(
    arguments: dict,
    context: ToolExecutionContext,
) -> ToolObservation:
    path = _resolve_path(context.workspace_root, arguments["path"])
    start = max(1, int(arguments.get("start_line", 1)))
    end = max(start, int(arguments.get("end_line", start + 50)))
    lines = path.read_text(encoding="utf-8").splitlines()
    chunk = "\n".join(f"{idx}: {line}" for idx, line in enumerate(lines[start - 1 : end], start=start))
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="open_file_chunk",
        success=True,
        content=chunk or "Empty chunk.",
        context_modifier=ContextModifier(summary=f"Opened {path.name}:{start}-{end}"),
    )


async def _write_file(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    path = _resolve_path(context.workspace_root, arguments["path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    content = arguments["content"]
    if arguments.get("append", False):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(content)
    else:
        path.write_text(content, encoding="utf-8")
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="write_file",
        success=True,
        content=f"Wrote {len(content)} chars to {path.relative_to(context.workspace_root)}",
        context_modifier=ContextModifier(
            summary=f"Wrote file {path.name}",
            writes_context=True,
        ),
    )


async def _apply_patch(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    path = _resolve_path(context.workspace_root, arguments["path"])
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    old_text = arguments.get("old_text", "")
    new_text = arguments.get("new_text", "")
    if old_text and old_text in original:
        updated = original.replace(old_text, new_text, 1)
    elif arguments.get("replace_all", False):
        updated = new_text
    else:
        updated = original + new_text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(updated, encoding="utf-8")
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="apply_patch",
        success=True,
        content=f"Patched {path.relative_to(context.workspace_root)}",
        context_modifier=ContextModifier(
            summary=f"Patched file {path.name}",
            writes_context=True,
        ),
    )


async def _apply_edit(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    preview = await context.edit_service.preview_edit(
        EditPreviewInput(
            path=arguments["path"],
            reason=arguments.get("reason"),
            run_id=context.state.run_id,
            session_id=context.state.session_id,
            old_text=arguments.get("old_text"),
            new_text=arguments.get("new_text"),
            content=arguments.get("content"),
            replace_all=bool(arguments.get("replace_all", False)),
            append=bool(arguments.get("append", False)),
        )
    )
    committed = await context.edit_service.commit_edit(preview.edit_id)
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="apply_edit",
        success=True,
        content=committed.diff_text,
        data={
            "edit_id": committed.edit_id,
            "path": committed.path,
            "status": committed.status.value,
        },
        context_modifier=ContextModifier(
            summary=f"Applied edit to {committed.path}",
            writes_context=True,
        ),
    )


async def _run_command(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    command = arguments["command"]
    process = await asyncio.create_subprocess_shell(
        command,
        cwd=str(context.workspace_root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    content = stdout.decode("utf-8", errors="ignore")
    errors = stderr.decode("utf-8", errors="ignore")
    if errors:
        content = f"{content}\nSTDERR:\n{errors}".strip()
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="run_command",
        success=process.returncode == 0,
        content=content or f"Exit code {process.returncode}",
        data={"returncode": process.returncode},
        context_modifier=ContextModifier(
            summary=f"Ran command: {command}",
            writes_context=True,
        ),
    )


async def _search_history(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    query = arguments["query"]
    hits = await context.memory_service.search_history(query)
    content = "\n\n".join(f"{item.title}: {item.excerpt}" for item in hits) or "No history hits."
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="search_history",
        success=True,
        content=content,
        context_modifier=ContextModifier(summary=f"Searched history for '{query}'"),
    )


async def _load_topic_memory(
    arguments: dict,
    context: ToolExecutionContext,
) -> ToolObservation:
    query = arguments["query"]
    pointers = await context.memory_service.load_topic_pointers(query)
    content = "\n\n".join(f"{item.title}: {item.excerpt}" for item in pointers) or "No topic memory."
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="load_topic_memory",
        success=True,
        content=content,
        context_modifier=ContextModifier(summary=f"Loaded topic memory for '{query}'"),
    )


async def _tool_search(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    query = str(arguments.get("query", "")).strip()
    limit = max(1, min(int(arguments.get("limit", context.settings.tool_search_result_limit)), context.settings.tool_search_result_limit))
    results = context.registry.search(query, limit=limit)
    if not results:
        content = "No matching tools found."
    else:
        blocks = []
        matched_tool_names: list[str] = []
        for tool in results:
            spec = tool.spec
            matched_tool_names.append(spec.name)
            blocks.append(
                "\n".join(
                    [
                        f"name: {spec.name}",
                        f"summary: {spec.compact_description or spec.description}",
                        f"description: {spec.description}",
                        (
                            "flags: "
                            f"read_only={spec.is_read_only}, "
                            f"concurrency_safe={spec.is_concurrency_safe}, "
                            f"approval_required={spec.requires_approval}, "
                            f"destructive={spec.is_destructive}"
                        ),
                        f"scope: {spec.resource_scope}",
                        f"input_schema: {json.dumps(spec.input_schema, ensure_ascii=False, sort_keys=True)}",
                    ]
                )
            )
        content = "\n\n".join(blocks)
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="tool_search",
        success=True,
        content=content,
        data={"matched_tool_names": matched_tool_names if results else []},
        context_modifier=ContextModifier(summary=f"Searched tool catalog for '{query}'"),
    )


async def _load_offloaded_result(
    arguments: dict,
    context: ToolExecutionContext,
) -> ToolObservation:
    handle = arguments["handle"]
    offset = max(0, int(arguments.get("offset", 0)))
    max_chars = max(1, int(arguments.get("max_chars", 4000)))
    content = await context.object_store.get_text(handle)
    chunk = content[offset : offset + max_chars]
    remaining = max(0, len(content) - (offset + len(chunk)))
    if remaining > 0:
        chunk = (
            f"{chunk}\n\n[truncated: {remaining} chars remain. "
            f"Call load_offloaded_result(handle=\"{handle}\", offset={offset + len(chunk)}, max_chars={max_chars}) to continue.]"
        )
    return ToolObservation(
        call_id=arguments["_call_id"],
        tool_name="load_offloaded_result",
        success=True,
        content=chunk or "[empty persisted output]",
        data={"handle": handle, "offset": offset, "max_chars": max_chars},
        context_modifier=ContextModifier(summary=f"Loaded offloaded result chunk from {handle}"),
    )


async def _analyze_image(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    if context.image_service is None:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_analyze_image"),
            tool_name="analyze_image",
            success=False,
            content="Image service is not configured.",
            context_modifier=ContextModifier(summary="Image analysis unavailable"),
        )
    result = await context.image_service.analyze_file(
        file_id=arguments["file_id"],
        session_id=context.state.session_id,
        mode="analyze",
    )
    content = result.summary
    if result.metadata:
        content = f"{content}\n\nMetadata: {result.metadata}"
    return ToolObservation(
        call_id=arguments.get("_call_id", "tool_analyze_image"),
        tool_name="analyze_image",
        success=True,
        content=content,
        data=result.model_dump(mode="json"),
        context_modifier=ContextModifier(summary=f"Analyzed file {arguments['file_id']}"),
    )


async def _ocr_image(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    if context.image_service is None:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_ocr_image"),
            tool_name="ocr_image",
            success=False,
            content="Image service is not configured.",
            context_modifier=ContextModifier(summary="OCR unavailable"),
        )
    result = await context.image_service.analyze_file(
        file_id=arguments["file_id"],
        session_id=context.state.session_id,
        mode="ocr",
    )
    content = result.text or "[no OCR text detected]"
    return ToolObservation(
        call_id=arguments.get("_call_id", "tool_ocr_image"),
        tool_name="ocr_image",
        success=True,
        content=content,
        data=result.model_dump(mode="json"),
        context_modifier=ContextModifier(summary=f"Ran OCR for file {arguments['file_id']}"),
    )


async def _search_content(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    if context.search_service is None:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_search_content"),
            tool_name="search_content",
            success=False,
            content="Search service is not configured.",
            context_modifier=ContextModifier(summary="Search unavailable"),
        )
    hits = await context.search_service.search(
        str(arguments["query"]),
        limit=int(arguments.get("limit", context.settings.search_result_limit)),
        include_history=bool(arguments.get("include_history", True)),
    )
    if not hits:
        content = "No search hits found."
    else:
        content = "\n\n".join(
            f"[{item.source}] {item.path}\n{item.excerpt}"
            for item in hits
        )
    return ToolObservation(
        call_id=arguments.get("_call_id", "tool_search_content"),
        tool_name="search_content",
        success=True,
        content=content,
        data={"hits": [item.model_dump(mode="json") for item in hits]},
        context_modifier=ContextModifier(summary=f"Searched content for '{arguments['query']}'"),
    )


async def _run_test(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    try:
        result = await context.testing_service.run_test(
            session_id=context.state.session_id,
            run_id=context.state.run_id,
            target=arguments.get("target"),
            coverage=bool(arguments.get("coverage", False)),
        )
        content = result.summary
        if result.raw_output_handle:
            content = f"{content}\n\nRaw output handle: {result.raw_output_handle}"
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_run_test"),
            tool_name="run_test",
            success=bool(result.success),
            content=content,
            data=result.model_dump(mode="json"),
            context_modifier=ContextModifier(
                summary=f"Executed tests via {result.framework.value}",
                writes_context=True,
            ),
        )
    except (TestFrameworkNotDetectedError, TestServiceError) as exc:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_run_test"),
            tool_name="run_test",
            success=False,
            content=str(exc),
            context_modifier=ContextModifier(summary="Test execution failed"),
        )


def _git_service(context: ToolExecutionContext) -> GitService:
    return GitService(context.workspace_root, context.settings)


async def _git_status(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    try:
        status = await _git_service(context).status()
        lines = [f"branch: {status['branch']}"]
        if status["entries"]:
            lines.extend(
                f"{item['raw_status']} {item['path']}"
                for item in status["entries"]
            )
        else:
            lines.append("working tree clean")
        return ToolObservation(
            call_id=arguments["_call_id"] if "_call_id" in arguments else "tool_git_status",
            tool_name="git_status",
            success=True,
            content="\n".join(lines),
            data=status,
            context_modifier=ContextModifier(summary="Loaded git status"),
        )
    except (GitOperationError, GitNotRepositoryError) as exc:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_status"),
            tool_name="git_status",
            success=False,
            content=str(exc),
            context_modifier=ContextModifier(summary="Git status failed"),
        )


async def _git_diff(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    try:
        diff = await _git_service(context).diff(
            staged=bool(arguments.get("staged", False)),
            path=arguments.get("path"),
        )
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_diff"),
            tool_name="git_diff",
            success=True,
            content=diff["diff"] or "[empty diff]",
            data=diff,
            context_modifier=ContextModifier(summary="Loaded git diff"),
        )
    except (GitOperationError, GitNotRepositoryError) as exc:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_diff"),
            tool_name="git_diff",
            success=False,
            content=str(exc),
            context_modifier=ContextModifier(summary="Git diff failed"),
        )


async def _git_branches(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    try:
        branches = await _git_service(context).branches()
        content = "\n".join(
            f"{'*' if item['current'] else ' '} {item['name']}" for item in branches["branches"]
        ) or "[no branches]"
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_branches"),
            tool_name="git_branches",
            success=True,
            content=content,
            data=branches,
            context_modifier=ContextModifier(summary="Loaded git branches"),
        )
    except (GitOperationError, GitNotRepositoryError) as exc:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_branches"),
            tool_name="git_branches",
            success=False,
            content=str(exc),
            context_modifier=ContextModifier(summary="Git branch listing failed"),
        )


async def _git_branch_create(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    try:
        result = await _git_service(context).create_branch(
            name=arguments["name"],
            checkout=bool(arguments.get("checkout", True)),
        )
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_branch_create"),
            tool_name="git_branch_create",
            success=True,
            content=f"Created branch {result['branch']}",
            data=result,
            context_modifier=ContextModifier(
                summary=f"Created branch {result['branch']}",
                writes_context=True,
            ),
        )
    except (GitOperationError, GitNotRepositoryError) as exc:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_branch_create"),
            tool_name="git_branch_create",
            success=False,
            content=str(exc),
            context_modifier=ContextModifier(summary="Git branch creation failed"),
        )


async def _git_checkout(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    try:
        result = await _git_service(context).checkout(ref=arguments["ref"])
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_checkout"),
            tool_name="git_checkout",
            success=True,
            content=f"Checked out {result['current']}",
            data=result,
            context_modifier=ContextModifier(
                summary=f"Checked out {result['current']}",
                writes_context=True,
            ),
        )
    except (GitOperationError, GitNotRepositoryError) as exc:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_checkout"),
            tool_name="git_checkout",
            success=False,
            content=str(exc),
            context_modifier=ContextModifier(summary="Git checkout failed"),
        )


async def _git_commit(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    try:
        result = await _git_service(context).commit(
            message=arguments["message"],
            add_all=bool(arguments.get("add_all", True)),
            paths=list(arguments.get("paths", [])),
        )
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_commit"),
            tool_name="git_commit",
            success=True,
            content=f"Committed {result['commit']} {result['message']}",
            data=result,
            context_modifier=ContextModifier(
                summary=f"Committed changes {result['commit'][:12]}",
                writes_context=True,
            ),
        )
    except (GitOperationError, GitNotRepositoryError) as exc:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_commit"),
            tool_name="git_commit",
            success=False,
            content=str(exc),
            context_modifier=ContextModifier(summary="Git commit failed"),
        )


async def _git_blame(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
    try:
        result = await _git_service(context).blame(
            path=arguments["path"],
            start_line=int(arguments.get("start_line", 1)),
            end_line=int(arguments.get("end_line", arguments.get("start_line", 1))),
        )
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_blame"),
            tool_name="git_blame",
            success=True,
            content=result["content"] or "[empty blame]",
            data=result,
            context_modifier=ContextModifier(summary=f"Loaded git blame for {result['path']}"),
        )
    except (GitOperationError, GitNotRepositoryError) as exc:
        return ToolObservation(
            call_id=arguments.get("_call_id", "tool_git_blame"),
            tool_name="git_blame",
            success=False,
            content=str(exc),
            context_modifier=ContextModifier(summary="Git blame failed"),
        )


def get_all_base_tools() -> list:
    # Keep the base tool catalog stable. Prompt cache efficiency depends on
    # deterministic tool registration and deterministic prompt rendering.
    return [
        build_tool(
            name="read_file",
            description="Read a text file from the workspace.",
            compact_description="Read a workspace file.",
            input_schema={"path": "string"},
            handler=_read_file,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="workspace",
            max_result_chars=40_000,
        ),
        build_tool(
            name="search_text",
            description="Search workspace text with ripgrep-style options before vector retrieval.",
            compact_description="Search workspace text by pattern or query.",
            input_schema={
                "query": "string?",
                "pattern": "string?",
                "path": "string?",
                "glob": "string?",
                "output_mode": "string?",
                "head_limit": "int?",
                "offset": "int?",
                "case_sensitive": "bool?",
            },
            handler=_search_text,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="workspace",
            max_result_chars=20_000,
        ),
        build_tool(
            name="list_files",
            description="List files in the workspace.",
            compact_description="List workspace files.",
            input_schema={"path": "string?", "pattern": "string?"},
            handler=_list_files,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="workspace",
        ),
        build_tool(
            name="open_file_chunk",
            description="Open a file chunk with line numbers.",
            compact_description="Open specific lines from a file.",
            input_schema={"path": "string", "start_line": "int?", "end_line": "int?"},
            handler=_open_file_chunk,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="workspace",
            max_result_chars=8_000,
        ),
        build_tool(
            name="write_file",
            description="Write a file inside the workspace.",
            compact_description="Create or overwrite a workspace file.",
            input_schema={"path": "string", "content": "string", "append": "bool?"},
            handler=_write_file,
            is_read_only=False,
            is_concurrency_safe=False,
            side_effect_level="medium",
            resource_scope="workspace",
            classifier_input_builder=_classifier_input_from_write,
        ),
        build_tool(
            name="apply_patch",
            description="Apply a simple text patch to a file.",
            compact_description="Apply a text patch to a file.",
            input_schema={"path": "string", "old_text": "string?", "new_text": "string"},
            handler=_apply_patch,
            is_read_only=False,
            is_concurrency_safe=False,
            side_effect_level="medium",
            resource_scope="workspace",
            classifier_input_builder=_classifier_input_from_patch,
        ),
        build_tool(
            name="apply_edit",
            description="Preview, snapshot, and commit a file edit with rollback support.",
            compact_description="Edit a file with preview and rollback.",
            input_schema={
                "path": "string",
                "reason": "string?",
                "old_text": "string?",
                "new_text": "string?",
                "content": "string?",
                "replace_all": "bool?",
                "append": "bool?",
            },
            handler=_apply_edit,
            is_read_only=False,
            is_concurrency_safe=False,
            side_effect_level="medium",
            resource_scope="workspace",
            classifier_input_builder=_classifier_input_from_edit,
        ),
        build_tool(
            name="run_command",
            description="Run a shell command in the workspace.",
            compact_description="Execute a shell command.",
            input_schema={"command": "string"},
            handler=_run_command,
            is_read_only=False,
            is_concurrency_safe=False,
            is_destructive=True,
            side_effect_level="high",
            resource_scope="workspace_shell",
            requires_approval=True,
            classifier_input_builder=_classifier_input_from_command,
        ),
        build_tool(
            name="git_status",
            description="Inspect the current git working tree state.",
            compact_description="Inspect git status.",
            input_schema={},
            handler=_git_status,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="git",
            max_result_chars=12_000,
        ),
        build_tool(
            name="git_diff",
            description="Show git diff for the workspace or a specific path.",
            compact_description="Show git diff.",
            input_schema={"staged": "bool?", "path": "string?"},
            handler=_git_diff,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="git",
            max_result_chars=20_000,
        ),
        build_tool(
            name="git_branches",
            description="List local git branches and the current branch.",
            compact_description="List local git branches.",
            input_schema={},
            handler=_git_branches,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="git",
        ),
        build_tool(
            name="git_branch_create",
            description="Create a new local git branch and optionally switch to it.",
            compact_description="Create a local git branch.",
            input_schema={"name": "string", "checkout": "bool?"},
            handler=_git_branch_create,
            is_read_only=False,
            is_concurrency_safe=False,
            side_effect_level="medium",
            resource_scope="git",
            classifier_input_builder=_classifier_input_from_git_ref,
        ),
        build_tool(
            name="git_checkout",
            description="Switch the workspace to an existing local branch or ref.",
            compact_description="Switch to a local git branch or ref.",
            input_schema={"ref": "string"},
            handler=_git_checkout,
            is_read_only=False,
            is_concurrency_safe=False,
            side_effect_level="medium",
            resource_scope="git",
            classifier_input_builder=_classifier_input_from_git_ref,
        ),
        build_tool(
            name="git_commit",
            description="Commit local workspace changes. Auto-push is never allowed.",
            compact_description="Commit local changes.",
            input_schema={"message": "string", "add_all": "bool?", "paths": "string[]?"},
            handler=_git_commit,
            is_read_only=False,
            is_concurrency_safe=False,
            side_effect_level="medium",
            resource_scope="git",
            classifier_input_builder=_classifier_input_from_git_commit,
        ),
        build_tool(
            name="git_blame",
            description="Show git blame information for a file range.",
            compact_description="Show line blame for a file.",
            input_schema={"path": "string", "start_line": "int?", "end_line": "int?"},
            handler=_git_blame,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="git",
            max_result_chars=16_000,
        ),
        build_tool(
            name="search_history",
            description="Search archived run history.",
            compact_description="Search archived conversation history.",
            input_schema={"query": "string"},
            handler=_search_history,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="history",
            max_result_chars=12_000,
        ),
        build_tool(
            name="load_topic_memory",
            description="Load topic memory files relevant to a query.",
            compact_description="Load relevant warm-memory topic files.",
            input_schema={"query": "string"},
            handler=_load_topic_memory,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="memory",
            max_result_chars=12_000,
        ),
        build_tool(
            name="search_content",
            description="Run hybrid workspace search combining lexical, semantic, and history signals.",
            compact_description="Run hybrid search across workspace and history.",
            input_schema={"query": "string", "limit": "int?", "include_history": "bool?"},
            handler=_search_content,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="search",
            max_result_chars=20_000,
        ),
        build_tool(
            name="tool_search",
            description="Inspect the tool catalog and load full definitions for matching tools.",
            compact_description="Search available tools and inspect their contracts.",
            input_schema={"query": "string", "limit": "int?"},
            handler=_tool_search,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="tooling",
            max_result_chars=16_000,
        ),
        build_tool(
            name="analyze_image",
            description="Inspect an uploaded image and return metadata such as format and dimensions.",
            compact_description="Inspect an uploaded image.",
            input_schema={"file_id": "string"},
            handler=_analyze_image,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="files",
            max_result_chars=8_000,
        ),
        build_tool(
            name="ocr_image",
            description="Run OCR on an uploaded image when local OCR tooling is available.",
            compact_description="Run OCR on an uploaded image.",
            input_schema={"file_id": "string"},
            handler=_ocr_image,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="files",
            max_result_chars=12_000,
        ),
        build_tool(
            name="load_offloaded_result",
            description="Load a chunk from a previously offloaded large tool result.",
            compact_description="Load another chunk of a persisted tool result.",
            input_schema={"handle": "string", "offset": "int?", "max_chars": "int?"},
            handler=_load_offloaded_result,
            is_read_only=True,
            is_concurrency_safe=True,
            side_effect_level="low",
            resource_scope="object_store",
            max_result_chars=8_000,
        ),
        build_tool(
            name="run_test",
            description="Detect the workspace test framework and execute the relevant tests.",
            compact_description="Run workspace tests.",
            input_schema={"target": "string?", "coverage": "bool?"},
            handler=_run_test,
            is_read_only=False,
            is_concurrency_safe=False,
            side_effect_level="medium",
            resource_scope="workspace_tests",
            timeout_seconds=300,
            classifier_input_builder=_classifier_input_from_test,
        ),
    ]


def build_builtin_tools() -> list:
    return get_all_base_tools()
