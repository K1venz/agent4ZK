from __future__ import annotations

from collections import Counter
from threading import Lock
from typing import Any

from dodo.storage.repositories import RuntimeStore


class ObservabilityService:
    def __init__(self, runtime_store: RuntimeStore) -> None:
        self.runtime_store = runtime_store
        self._request_counts: Counter[tuple[str, str]] = Counter()
        self._lock = Lock()

    def record_http(self, method: str, path: str, status_code: int) -> None:
        with self._lock:
            self._request_counts[(method.upper(), path, str(status_code))] += 1

    async def render_metrics(self) -> str:
        lines = [
            "# HELP dodo_http_requests_total Total HTTP requests handled by Dodo.",
            "# TYPE dodo_http_requests_total counter",
        ]
        with self._lock:
            for (method, path, status_code), count in sorted(self._request_counts.items()):
                lines.append(
                    'dodo_http_requests_total{method="%s",path="%s",status="%s"} %s'
                    % (method, path, status_code, count)
                )
        runs = await self.runtime_store.list_run_metrics()
        lines.extend(
            [
                "# HELP dodo_runs_total Total runs persisted in metrics storage.",
                "# TYPE dodo_runs_total gauge",
                f"dodo_runs_total {len(runs)}",
                "# HELP dodo_estimated_cost_usd_total Total estimated run cost.",
                "# TYPE dodo_estimated_cost_usd_total gauge",
                f"dodo_estimated_cost_usd_total {sum(item.estimated_cost_usd for item in runs):.8f}",
            ]
        )
        return "\n".join(lines) + "\n"
