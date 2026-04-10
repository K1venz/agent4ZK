from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from dodo.core.types import PlanArtifact, PlanStatus, PlanStep, RunRecord
from dodo.storage.repositories import RuntimeStore

STEP_LINE_RE = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*)$")


class PlanServiceError(RuntimeError):
    """Raised when plan operations fail."""


class PlanNotFoundError(PlanServiceError):
    """Raised when a plan cannot be located."""


class PlanService:
    def __init__(self, runtime_store: RuntimeStore) -> None:
        self.runtime_store = runtime_store

    async def build_plan(
        self,
        *,
        run: RunRecord,
        source_message: str,
        confirmed: bool = False,
    ) -> PlanArtifact:
        steps = self._parse_steps(source_message)
        title = self._build_title(run.input_text)
        summary = source_message.strip() or run.input_text
        artifact = PlanArtifact(
            run_id=run.run_id,
            session_id=run.session_id,
            title=title,
            summary=summary,
            steps=steps,
            status=PlanStatus.CONFIRMED if confirmed else PlanStatus.DRAFT,
            confirmed=confirmed,
            source_message=source_message,
            metadata={
                "source_run_mode": run.mode.value,
                "source_input_text": run.input_text,
            },
        )
        return await self.runtime_store.save_plan(artifact)

    async def get_plan(self, run_id: str) -> PlanArtifact | None:
        return await self.runtime_store.get_plan(run_id)

    async def update_plan(self, run_id: str, payload: dict[str, Any]) -> PlanArtifact:
        plan = await self.runtime_store.get_plan(run_id)
        if plan is None:
            raise PlanNotFoundError(f"Unknown plan run_id: {run_id}")
        update: dict[str, Any] = {}
        if "title" in payload:
            update["title"] = str(payload["title"]).strip() or plan.title
        if "summary" in payload:
            update["summary"] = str(payload["summary"]).strip() or plan.summary
        if "confirmed" in payload:
            confirmed = bool(payload["confirmed"])
            update["confirmed"] = confirmed
            update["status"] = PlanStatus.CONFIRMED if confirmed else PlanStatus.DRAFT
        if "steps" in payload:
            steps = [PlanStep.model_validate(item) for item in payload["steps"]]
            update["steps"] = steps
        plan = plan.model_copy(update={**update, "updated_at": datetime.now(tz=UTC)})
        return await self.runtime_store.save_plan(plan)

    async def mark_executed(self, run_id: str, *, executed_run_id: str) -> PlanArtifact:
        plan = await self.runtime_store.get_plan(run_id)
        if plan is None:
            raise PlanNotFoundError(f"Unknown plan run_id: {run_id}")
        plan = plan.model_copy(
            update={
                "confirmed": True,
                "status": PlanStatus.EXECUTED,
                "executed_run_id": executed_run_id,
                "updated_at": datetime.now(tz=UTC),
            }
        )
        return await self.runtime_store.save_plan(plan)

    def execution_prompt(self, plan: PlanArtifact) -> str:
        steps = "\n".join(
            f"{index}. {step.title}" + (f": {step.description}" if step.description else "")
            for index, step in enumerate(plan.steps, start=1)
        )
        source_input = str(plan.metadata.get("source_input_text", "")).strip()
        return (
            "Execute the approved implementation plan.\n\n"
            f"Original request:\n{source_input or plan.title}\n\n"
            f"Approved plan:\n{steps or plan.summary}"
        )

    def _parse_steps(self, source_message: str) -> list[PlanStep]:
        lines = [line.strip() for line in source_message.splitlines() if line.strip()]
        step_lines = [match.group(1).strip() for line in lines if (match := STEP_LINE_RE.match(line))]
        if not step_lines:
            paragraphs = [segment.strip() for segment in source_message.split("\n\n") if segment.strip()]
            step_lines = paragraphs[:6] if paragraphs else [source_message.strip() or "Clarify requirements"]
        steps: list[PlanStep] = []
        for line in step_lines:
            title, description = self._split_step(line)
            steps.append(PlanStep(title=title, description=description))
        return steps

    def _split_step(self, value: str) -> tuple[str, str]:
        if ":" in value:
            title, description = value.split(":", 1)
            return title.strip(), description.strip()
        if " - " in value:
            title, description = value.split(" - ", 1)
            return title.strip(), description.strip()
        return value.strip(), ""

    def _build_title(self, input_text: str) -> str:
        normalized = " ".join(input_text.split())
        if not normalized:
            return "Execution plan"
        trimmed = normalized[:60].rstrip()
        return f"Plan: {trimmed}"
