from __future__ import annotations

from dodo.core.types import AgentTaskRecord, AgentTaskStatus


class OrchestrationDispatcher:
    @staticmethod
    def runnable_tasks(tasks: list[AgentTaskRecord]) -> list[AgentTaskRecord]:
        completed = {
            task.task_id
            for task in tasks
            if task.status == AgentTaskStatus.COMPLETED
        }
        runnable: list[AgentTaskRecord] = []
        for task in tasks:
            if task.status != AgentTaskStatus.PENDING:
                continue
            if all(dep in completed for dep in task.depends_on):
                runnable.append(task)
        return runnable
