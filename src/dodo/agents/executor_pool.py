from __future__ import annotations


class AgentExecutorPool:
    def __init__(self, max_parallel_agents: int) -> None:
        self.max_parallel_agents = max(1, max_parallel_agents)

    def available_slots(self, running_tasks: int) -> int:
        return max(0, self.max_parallel_agents - running_tasks)
