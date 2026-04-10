from __future__ import annotations

from dataclasses import dataclass

from dodo.core.types import AgentProfile, AgentTaskRecord


@dataclass(frozen=True)
class AgentProfileSpec:
    profile: AgentProfile
    title: str
    responsibilities: str


class AgentProfileRegistry:
    def __init__(self) -> None:
        self._specs = {
            AgentProfile.PLANNER: AgentProfileSpec(
                profile=AgentProfile.PLANNER,
                title="Planner",
                responsibilities=(
                    "Break the goal into a concrete implementation plan. "
                    "Focus on approach, constraints, and execution order."
                ),
            ),
            AgentProfile.CODER: AgentProfileSpec(
                profile=AgentProfile.CODER,
                title="Coder",
                responsibilities=(
                    "Implement the requested change with minimal safe edits. "
                    "Use tools when needed and keep the output actionable."
                ),
            ),
            AgentProfile.REVIEWER: AgentProfileSpec(
                profile=AgentProfile.REVIEWER,
                title="Reviewer",
                responsibilities=(
                    "Review the workspace and recent outputs for bugs, risks, "
                    "regressions, and missing validation."
                ),
            ),
            AgentProfile.DOCUMENTER: AgentProfileSpec(
                profile=AgentProfile.DOCUMENTER,
                title="Documenter",
                responsibilities=(
                    "Summarize outcomes, document assumptions, and capture follow-up work."
                ),
            ),
        }

    def get(self, profile: AgentProfile) -> AgentProfileSpec:
        return self._specs[profile]

    def build_input(
        self,
        *,
        goal: str,
        task: AgentTaskRecord,
        dependency_results: list[AgentTaskRecord],
    ) -> str:
        spec = self.get(task.profile)
        dependency_block = "None"
        if dependency_results:
            dependency_block = "\n\n".join(
                [
                    (
                        f"- {item.title} ({item.profile.value})\n"
                        f"  Result: {item.result_summary or 'No summary available.'}"
                    )
                    for item in dependency_results
                ]
            )
        task_specific = task.input_text.strip()
        return (
            f"[orchestration_task]\n"
            f"Profile: {spec.profile.value}\n"
            f"Task: {task.title}\n"
            f"Responsibilities: {spec.responsibilities}\n\n"
            f"Overall goal:\n{goal}\n\n"
            f"Dependency results:\n{dependency_block}\n\n"
            f"Task-specific instructions:\n{task_specific}\n\n"
            "Return a concise but useful result that can be consumed by other agents."
        )
