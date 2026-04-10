from __future__ import annotations

from dataclasses import dataclass

from dodo.core.types import AgentProfile


@dataclass(frozen=True)
class AgentTaskBlueprint:
    profile: AgentProfile
    title: str
    depends_on_profiles: tuple[AgentProfile, ...] = ()


DEFAULT_AGENT_TASK_BLUEPRINTS: tuple[AgentTaskBlueprint, ...] = (
    AgentTaskBlueprint(
        profile=AgentProfile.PLANNER,
        title="Planning",
    ),
    AgentTaskBlueprint(
        profile=AgentProfile.CODER,
        title="Implementation",
        depends_on_profiles=(AgentProfile.PLANNER,),
    ),
    AgentTaskBlueprint(
        profile=AgentProfile.REVIEWER,
        title="Review",
        depends_on_profiles=(AgentProfile.PLANNER,),
    ),
)
