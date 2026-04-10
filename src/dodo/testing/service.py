from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import shlex
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from dodo.core.types import TestFramework, TestRunRecord, TestRunStatus
from dodo.storage.object_store import FileObjectStore
from dodo.storage.repositories import RuntimeStore


class TestServiceError(RuntimeError):
    pass


class TestFrameworkNotDetectedError(TestServiceError):
    pass


class TestRunNotFoundError(TestServiceError):
    pass


class TestService:
    __test__ = False

    def __init__(
        self,
        *,
        workspace_root: Path,
        runtime_store: RuntimeStore,
        object_store: FileObjectStore,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.runtime_store = runtime_store
        self.object_store = object_store

    def detect_framework(self) -> TestFramework:
        if any(
            (self.workspace_root / name).exists()
            for name in ("vitest.config.ts", "vitest.config.js", "vitest.config.mjs")
        ):
            return TestFramework.VITEST
        if any(
            (self.workspace_root / name).exists()
            for name in ("jest.config.ts", "jest.config.js", "jest.config.mjs")
        ):
            return TestFramework.JEST

        package_json = self.workspace_root / "package.json"
        if package_json.exists():
            try:
                payload = json.loads(package_json.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                payload = {}
            blob = json.dumps(payload, ensure_ascii=False).lower()
            if "vitest" in blob:
                return TestFramework.VITEST
            if "jest" in blob:
                return TestFramework.JEST

        pyproject = self.workspace_root / "pyproject.toml"
        if pyproject.exists():
            text = pyproject.read_text(encoding="utf-8", errors="ignore")
            if "[tool.pytest.ini_options]" in text or "pytest" in text:
                return TestFramework.PYTEST

        if any((self.workspace_root / name).exists() for name in ("pytest.ini", "tox.ini", "setup.cfg")):
            return TestFramework.PYTEST

        tests_dir = self.workspace_root / "tests"
        if tests_dir.exists() and any(tests_dir.rglob("test_*.py")):
            return TestFramework.PYTEST
        if tests_dir.exists() and any(tests_dir.rglob("*.test.ts")):
            return TestFramework.VITEST
        if tests_dir.exists() and any(tests_dir.rglob("*.test.js")):
            return TestFramework.JEST

        return TestFramework.UNKNOWN

    async def run_test(
        self,
        *,
        session_id: str | None = None,
        run_id: str | None = None,
        target: str | None = None,
        coverage: bool = False,
    ) -> TestRunRecord:
        framework = self.detect_framework()
        if framework == TestFramework.UNKNOWN:
            raise TestFrameworkNotDetectedError(
                f"Could not detect a supported test framework under {self.workspace_root}."
            )

        command = self._build_command(framework=framework, target=target, coverage=coverage)
        record = TestRunRecord(
            session_id=session_id,
            run_id=run_id,
            framework=framework,
            command=self._display_command(command),
            target=target,
            coverage_requested=coverage,
            status=TestRunStatus.RUNNING,
            summary="Test run started.",
        )
        await self.runtime_store.save_test_run(record)

        raw_output = ""
        coverage_pct: float | None = None
        coverage_payload = self._empty_coverage_payload(requested=coverage)
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(self.workspace_root),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate()
            raw_output = stdout.decode("utf-8", errors="ignore")
            stderr_text = stderr.decode("utf-8", errors="ignore")
            if stderr_text:
                raw_output = f"{raw_output}\nSTDERR:\n{stderr_text}".strip()
            else:
                raw_output = raw_output.strip()

            if coverage:
                coverage_payload = await self._collect_coverage_details(
                    framework=framework,
                    raw_output=raw_output,
                )
                coverage_pct = coverage_payload.get("total_pct")

            record.status = (
                TestRunStatus.COMPLETED
                if process.returncode == 0
                else TestRunStatus.FAILED
            )
            record.success = process.returncode == 0
            record.exit_code = process.returncode
            record.coverage_pct = coverage_pct
            record.summary = self._build_summary(
                framework=framework,
                raw_output=raw_output,
                success=record.success,
                coverage_pct=coverage_pct,
            )
            record.metadata = {
                "framework": framework.value,
                "coverage_requested": coverage,
                "coverage": coverage_payload,
            }
        except FileNotFoundError as exc:
            record.status = TestRunStatus.FAILED
            record.success = False
            record.exit_code = 127
            record.summary = str(exc)
            raw_output = str(exc)
            record.metadata = {
                "framework": framework.value,
                "coverage_requested": coverage,
                "coverage": coverage_payload,
            }
        finally:
            record.updated_at = datetime.now(tz=UTC)
            if raw_output:
                record.raw_output_handle = await self.object_store.put_text(
                    "test-runs",
                    raw_output,
                    key=record.test_run_id,
                )
            await self.runtime_store.save_test_run(record)
        return record

    async def get_test_run(self, test_run_id: str) -> TestRunRecord | None:
        return await self.runtime_store.get_test_run(test_run_id)

    async def list_test_runs(
        self,
        *,
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> list[TestRunRecord]:
        return await self.runtime_store.list_test_runs(session_id=session_id, run_id=run_id)

    async def get_output(self, test_run_id: str) -> str:
        record = await self.runtime_store.get_test_run(test_run_id)
        if record is None:
            raise TestRunNotFoundError(f"Unknown test_run_id: {test_run_id}")
        if not record.raw_output_handle:
            return ""
        return await self.object_store.get_text(record.raw_output_handle)

    async def get_coverage(self, test_run_id: str) -> dict[str, Any]:
        record = await self.runtime_store.get_test_run(test_run_id)
        if record is None:
            raise TestRunNotFoundError(f"Unknown test_run_id: {test_run_id}")
        coverage = record.metadata.get("coverage")
        if isinstance(coverage, dict):
            return coverage
        return self._empty_coverage_payload(requested=record.coverage_requested)

    def _build_command(
        self,
        *,
        framework: TestFramework,
        target: str | None,
        coverage: bool,
    ) -> list[str]:
        if framework == TestFramework.PYTEST:
            if coverage and importlib.util.find_spec("coverage") is not None:
                command = [sys.executable, "-m", "coverage", "run", "-m", "pytest", "-q"]
            else:
                command = [sys.executable, "-m", "pytest", "-q"]
            if target:
                command.append(target)
            return command

        npm = shutil.which("npm")
        if not npm:
            raise TestServiceError("npm is required to run JavaScript tests but was not found.")
        if framework == TestFramework.VITEST:
            command = [npm, "exec", "--", "vitest", "run"]
            if coverage:
                command.append("--coverage")
        elif framework == TestFramework.JEST:
            command = [npm, "exec", "--", "jest", "--runInBand"]
            if coverage:
                command.append("--coverage")
        else:
            raise TestFrameworkNotDetectedError("Unsupported test framework.")
        if target:
            command.append(target)
        return command

    def _display_command(self, command: list[str]) -> str:
        return " ".join(shlex.quote(part) for part in command)

    def _build_summary(
        self,
        *,
        framework: TestFramework,
        raw_output: str,
        success: bool,
        coverage_pct: float | None,
    ) -> str:
        status = "passed" if success else "failed"
        counts = self._extract_counts(raw_output)
        fragments = [f"{framework.value} tests {status}"]
        if counts:
            count_fragments = [
                f"{value} {name}"
                for name, value in counts.items()
                if value > 0
            ]
            if count_fragments:
                fragments.append(", ".join(count_fragments))
        if coverage_pct is not None:
            fragments.append(f"coverage {coverage_pct:.1f}%")
        return " | ".join(fragments)

    def _extract_counts(self, raw_output: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for label in ("passed", "failed", "skipped", "error", "errors"):
            match = re.search(rf"(\d+)\s+{label}\b", raw_output)
            if match:
                normalized = "error" if label == "errors" else label
                counts[normalized] = int(match.group(1))
        return counts

    def _extract_coverage(self, raw_output: str) -> float | None:
        patterns = [
            re.compile(r"TOTAL\s+\d+\s+\d+\s+(\d+)%"),
            re.compile(r"coverage[^0-9]*(\d+(?:\.\d+)?)%", re.IGNORECASE),
        ]
        for pattern in patterns:
            match = pattern.search(raw_output)
            if match:
                return float(match.group(1))
        return None

    async def _collect_coverage_details(
        self,
        *,
        framework: TestFramework,
        raw_output: str,
    ) -> dict[str, Any]:
        if framework == TestFramework.PYTEST:
            payload = await self._collect_python_coverage()
            if payload is not None:
                return payload
        elif framework in {TestFramework.JEST, TestFramework.VITEST}:
            payload = self._collect_js_coverage()
            if payload is not None:
                return payload

        parsed_pct = self._extract_coverage(raw_output)
        if parsed_pct is not None:
            return {
                "requested": True,
                "available": True,
                "source": "stdout_regex",
                "total_pct": parsed_pct,
                "files": [],
            }
        return self._empty_coverage_payload(requested=True)

    async def _collect_python_coverage(self) -> dict[str, Any] | None:
        if importlib.util.find_spec("coverage") is None:
            return None

        with NamedTemporaryFile(suffix=".json", delete=False) as handle:
            json_path = Path(handle.name)

        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "coverage",
                "json",
                "-o",
                str(json_path),
                "-q",
                cwd=str(self.workspace_root),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await process.communicate()
            if process.returncode != 0 or not json_path.exists():
                return None
            return self._load_python_coverage(json_path)
        finally:
            if json_path.exists():
                json_path.unlink()

    def _collect_js_coverage(self) -> dict[str, Any] | None:
        summary_path = self.workspace_root / "coverage" / "coverage-summary.json"
        if not summary_path.exists():
            return None
        return self._load_js_coverage(summary_path)

    def _load_python_coverage(self, path: Path) -> dict[str, Any]:
        payload = json.loads(path.read_text(encoding="utf-8"))
        totals = payload.get("totals", {})
        files = payload.get("files", {})
        entries: list[dict[str, Any]] = []
        for file_path, details in files.items():
            summary = details.get("summary", {})
            percent = summary.get("percent_covered")
            entries.append(
                {
                    "path": file_path,
                    "pct": float(percent) if percent is not None else None,
                    "covered_lines": summary.get("covered_lines"),
                    "missing_lines": summary.get("missing_lines"),
                }
            )
        total_pct = totals.get("percent_covered")
        return {
            "requested": True,
            "available": total_pct is not None,
            "source": "coverage_json",
            "total_pct": float(total_pct) if total_pct is not None else None,
            "files": entries,
        }

    def _load_js_coverage(self, path: Path) -> dict[str, Any]:
        payload = json.loads(path.read_text(encoding="utf-8"))
        totals = payload.get("total", {})
        entries: list[dict[str, Any]] = []
        for file_path, details in payload.items():
            if file_path == "total" or not isinstance(details, dict):
                continue
            lines = details.get("lines", {})
            entries.append(
                {
                    "path": file_path,
                    "pct": self._to_float(lines.get("pct")),
                    "covered_lines": lines.get("covered"),
                    "missing_lines": self._missing_lines(lines),
                }
            )
        return {
            "requested": True,
            "available": totals.get("lines", {}).get("pct") is not None,
            "source": "coverage_summary_json",
            "total_pct": self._to_float(totals.get("lines", {}).get("pct")),
            "files": entries,
        }

    def _empty_coverage_payload(self, *, requested: bool) -> dict[str, Any]:
        return {
            "requested": requested,
            "available": False,
            "source": "none",
            "total_pct": None,
            "files": [],
        }

    def _missing_lines(self, lines: dict[str, Any]) -> int | None:
        covered = lines.get("covered")
        total = lines.get("total")
        if isinstance(covered, (int, float)) and isinstance(total, (int, float)):
            return int(total - covered)
        return None

    def _to_float(self, value: Any) -> float | None:
        if value is None:
            return None
        return float(value)
