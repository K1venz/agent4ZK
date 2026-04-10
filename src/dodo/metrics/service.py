from __future__ import annotations

import json
from typing import Any

from dodo.core.types import RunMetricsRecord
from dodo.settings import Settings


class MetricsService:
    __test__ = False

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pricing = self._load_pricing()

    def finalize_metrics(self, record: RunMetricsRecord) -> RunMetricsRecord:
        estimated_cost = self.estimate_cost_usd(
            input_tokens=record.input_tokens,
            output_tokens=record.output_tokens,
            cached_tokens=record.cached_tokens,
        )
        alerts = self.evaluate_budget_alerts(
            estimated_cost_usd=estimated_cost,
            input_tokens=record.input_tokens,
            output_tokens=record.output_tokens,
            wall_clock_ms=record.wall_clock_ms,
            budget_exhausted=record.budget_exhausted,
        )
        return record.model_copy(
            update={
                "estimated_cost_usd": round(estimated_cost, 8),
                "budget_alert_triggered": bool(alerts),
                "budget_alerts": alerts,
            }
        )

    def build_cost_report(self, records: list[RunMetricsRecord], *, session_id: str | None = None) -> dict[str, Any]:
        total_cost = sum(item.estimated_cost_usd for item in records)
        total_input_tokens = sum(item.input_tokens for item in records)
        total_output_tokens = sum(item.output_tokens for item in records)
        alert_counts: dict[str, int] = {}
        for item in records:
            for alert in item.budget_alerts:
                alert_counts[alert] = alert_counts.get(alert, 0) + 1
        top_runs = sorted(records, key=lambda item: item.estimated_cost_usd, reverse=True)[:5]
        return {
            "session_id": session_id,
            "total_runs": len(records),
            "completed_runs": len([item for item in records if item.status.value == "completed"]),
            "alerted_runs": len([item for item in records if item.budget_alert_triggered]),
            "total_estimated_cost_usd": round(total_cost, 8),
            "average_estimated_cost_usd": round((total_cost / len(records)) if records else 0.0, 8),
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "alert_counts": alert_counts,
            "top_runs": [
                {
                    "run_id": item.run_id,
                    "session_id": item.session_id,
                    "estimated_cost_usd": item.estimated_cost_usd,
                    "status": item.status.value,
                    "budget_alerts": item.budget_alerts,
                }
                for item in top_runs
            ],
        }

    def estimate_cost_usd(
        self,
        *,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int,
    ) -> float:
        pricing = self._resolve_pricing()
        if pricing is None:
            return 0.0
        input_rate = float(pricing.get("input_per_million", 0.0))
        output_rate = float(pricing.get("output_per_million", 0.0))
        cached_rate = float(pricing.get("cached_input_per_million", input_rate))
        non_cached_input = max(0, input_tokens - cached_tokens)
        return (
            (non_cached_input / 1_000_000) * input_rate
            + (output_tokens / 1_000_000) * output_rate
            + (cached_tokens / 1_000_000) * cached_rate
        )

    def evaluate_budget_alerts(
        self,
        *,
        estimated_cost_usd: float,
        input_tokens: int,
        output_tokens: int,
        wall_clock_ms: int,
        budget_exhausted: bool,
    ) -> list[str]:
        alerts: list[str] = []
        if (
            self.settings.budget_alert_cost_usd > 0
            and estimated_cost_usd >= self.settings.budget_alert_cost_usd
        ):
            alerts.append("cost_threshold")
        total_tokens = input_tokens + output_tokens
        if self.settings.token_budget > 0:
            token_ratio = total_tokens / self.settings.token_budget
            if token_ratio >= self.settings.budget_alert_token_ratio:
                alerts.append("token_budget_warning")
        if self.settings.wall_clock_budget_seconds > 0:
            wall_clock_ratio = wall_clock_ms / (self.settings.wall_clock_budget_seconds * 1000)
            if wall_clock_ratio >= self.settings.budget_alert_wall_clock_ratio:
                alerts.append("wall_clock_warning")
        if budget_exhausted:
            alerts.append("budget_exhausted")
        return alerts

    def _load_pricing(self) -> dict[str, dict[str, float]]:
        if not self.settings.model_pricing_json:
            return {"dodo-stub": {"input_per_million": 0.0, "output_per_million": 0.0}}
        payload = json.loads(self.settings.model_pricing_json)
        if not isinstance(payload, dict):
            raise ValueError("DODO_MODEL_PRICING_JSON must decode to a JSON object")
        return {
            key: value
            for key, value in payload.items()
            if isinstance(value, dict)
        }

    def _resolve_pricing(self) -> dict[str, float] | None:
        exact_key = self.settings.model_name
        provider_key = f"{self.settings.model_provider}:{self.settings.model_name}"
        return self._pricing.get(provider_key) or self._pricing.get(exact_key)
