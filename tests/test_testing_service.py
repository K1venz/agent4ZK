from __future__ import annotations

from pathlib import Path

import pytest

from dodo.core.container import AppContainer
from dodo.core.types import TestFramework
from dodo.settings import Settings


def _create_pytest_workspace(workspace: Path) -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    tests_dir = workspace / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_sample.py").write_text(
        "def test_ok():\n    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_testing_service_detects_pytest_and_runs_tests(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _create_pytest_workspace(workspace)
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'tests.sqlite3'}",
    )
    container = AppContainer(settings)

    framework = container.testing_service.detect_framework()
    assert framework == TestFramework.PYTEST

    record = await container.testing_service.run_test(target="tests/test_sample.py")
    assert record.framework == TestFramework.PYTEST
    assert record.success is True
    assert record.status.value == "completed"
    assert record.exit_code == 0
    assert record.raw_output_handle is not None

    loaded = await container.testing_service.get_test_run(record.test_run_id)
    assert loaded is not None
    assert loaded.test_run_id == record.test_run_id

    output = await container.testing_service.get_output(record.test_run_id)
    assert "1 passed" in output


@pytest.mark.asyncio
async def test_testing_service_persists_structured_coverage_payload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    _create_pytest_workspace(workspace)
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'coverage.sqlite3'}",
    )
    container = AppContainer(settings)

    async def fake_collect_coverage_details(**_kwargs):
        return {
            "requested": True,
            "available": True,
            "source": "coverage_json",
            "total_pct": 91.2,
            "files": [
                {
                    "path": "tests/test_sample.py",
                    "pct": 91.2,
                    "covered_lines": 10,
                    "missing_lines": 1,
                }
            ],
        }

    monkeypatch.setattr(
        container.testing_service,
        "_collect_coverage_details",
        fake_collect_coverage_details,
    )

    record = await container.testing_service.run_test(
        target="tests/test_sample.py",
        coverage=True,
    )

    assert record.coverage_pct == 91.2
    assert record.metadata["coverage"]["available"] is True
    assert record.metadata["coverage"]["source"] == "coverage_json"

    coverage = await container.testing_service.get_coverage(record.test_run_id)
    assert coverage["total_pct"] == 91.2
    assert coverage["files"][0]["path"] == "tests/test_sample.py"
