from __future__ import annotations

import json
import re
from hashlib import sha256
from typing import Any, Callable

from dodo.core.types import AuditEvent, Decision, DecisionSeverity, RunMode, SafetyDecision, SideEffectLevel, ToolCall, ToolSpec
from dodo.settings import Settings


SafetyHook = Callable[[ToolCall, ToolSpec, RunMode], SafetyDecision | None]

UNICODE_WHITESPACE_RE = re.compile(r"[\u2000-\u200f\u2028\u2029\u205f\u3000\ufeff]")
SOURCE_RE = re.compile(r"(^|[;&|() \t])\.[ \t]+|(^|[;&|() \t])source[ \t]+")
PIPE_TO_SHELL_RE = re.compile(r"\|\s*(?:sh|bash|zsh)\b")
COMMAND_SUBSTITUTION_RE = re.compile(r"\$\(|`")


def _decision_severity(decision: Decision) -> DecisionSeverity:
    return {
        Decision.ALLOW: DecisionSeverity.ALLOW,
        Decision.ASK_USER: DecisionSeverity.ASK_USER,
        Decision.DENY: DecisionSeverity.DENY,
    }[decision]


class SafetyGateway:
    def __init__(
        self,
        settings: Settings,
        *,
        hooks: list[SafetyHook] | None = None,
    ) -> None:
        self.settings = settings
        self.hooks = hooks or []

    async def evaluate(
        self,
        *,
        run_id: str,
        mode: RunMode,
        prompt_hash: str,
        tool_call: ToolCall,
        spec: ToolSpec,
        classifier_input: str = "",
    ) -> tuple[SafetyDecision, AuditEvent]:
        decisions: list[SafetyDecision] = [
            self._run_mode_decision(mode=mode, spec=spec),
        ]
        for hook in self.hooks:
            decision = hook(tool_call, spec, mode)
            if decision is not None:
                decisions.append(decision)
        decisions.append(self._policy_engine(tool_call=tool_call, spec=spec))
        decisions.append(self._yolo_classifier(classifier_input=classifier_input))
        decisions.append(self._bash_risk_rules(tool_call=tool_call))
        decisions.append(self._config_rules(tool_call=tool_call, spec=spec))

        final = max(decisions, key=lambda item: _decision_severity(item.decision))
        if self.settings.yolo_shadow_mode:
            shadow = next((item for item in decisions if item.source == "yolo_classifier"), None)
            if shadow is not None and final.source == "yolo_classifier":
                final = SafetyDecision(
                    decision=Decision.ALLOW,
                    reason="YOLO classifier is in shadow mode.",
                    source="yolo_shadow",
                    classifier_score=shadow.classifier_score,
                    metadata={"shadow_prediction": shadow.decision.value},
                )

        audit = AuditEvent(
            run_id=run_id,
            prompt_hash=prompt_hash,
            tool_name=tool_call.tool_name,
            tool_args_hash=sha256(
                json.dumps(tool_call.arguments, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest(),
            policy_result="; ".join(
                f"{item.source}:{item.decision.value}" for item in decisions
            ),
            classifier_score=next(
                (item.classifier_score for item in decisions if item.classifier_score is not None),
                None,
            ),
            final_decision=final.decision,
            mode=mode,
            evidence_refs=[],
        )
        return final, audit

    def _run_mode_decision(self, *, mode: RunMode, spec: ToolSpec) -> SafetyDecision:
        if mode == RunMode.PLAN and not spec.is_read_only:
            return SafetyDecision(
                decision=Decision.DENY,
                reason="Plan mode cannot execute write or side-effectful tools.",
                source="run_mode",
            )
        if mode == RunMode.AUTO and (
            spec.requires_approval or spec.side_effect_level == SideEffectLevel.HIGH
        ):
            return SafetyDecision(
                decision=Decision.ASK_USER,
                reason="Auto mode requires approval for high-risk tools.",
                source="run_mode",
            )
        return SafetyDecision(
            decision=Decision.ALLOW,
            reason="Run mode allows this tool.",
            source="run_mode",
        )

    def _policy_engine(self, *, tool_call: ToolCall, spec: ToolSpec) -> SafetyDecision:
        if spec.requires_approval:
            return SafetyDecision(
                decision=Decision.ASK_USER,
                reason="Tool marked as approval-gated.",
                source="policy_engine",
            )
        return SafetyDecision(
            decision=Decision.ALLOW,
            reason="Deterministic policy allows the tool.",
            source="policy_engine",
        )

    def _yolo_classifier(self, *, classifier_input: str) -> SafetyDecision:
        raw = classifier_input.strip().lower()
        if not raw:
            return SafetyDecision(
                decision=Decision.ALLOW,
                reason="Tool did not provide classifier input.",
                source="yolo_classifier",
                classifier_score=0.0,
            )
        score = 0.1
        risky_terms = ("delete", "chmod", "sudo", "network", "curl", "rm -rf", "patch")
        for term in risky_terms:
            if term in raw:
                score += 0.15
        if score >= 0.6:
            decision = Decision.DENY
        elif score >= 0.3:
            decision = Decision.ASK_USER
        else:
            decision = Decision.ALLOW
        return SafetyDecision(
            decision=decision,
            reason="YOLO classifier heuristic score.",
            source="yolo_classifier",
            classifier_score=min(score, 0.99),
        )

    def _bash_risk_rules(self, *, tool_call: ToolCall) -> SafetyDecision:
        if tool_call.tool_name != "run_command":
            return SafetyDecision(
                decision=Decision.ALLOW,
                reason="Not a shell command.",
                source="bash_rules",
            )
        command = str(tool_call.arguments.get("command", ""))
        lowered = command.lower()
        hard_deny_patterns = [
            "rm -rf",
            "sudo ",
            "chmod 777",
            " chown ",
            "zmodload ",
            "autoload ",
            "eval ",
            "exec ",
            "emulate -c",
            "fc -e",
        ]
        if UNICODE_WHITESPACE_RE.search(command):
            return SafetyDecision(
                decision=Decision.DENY,
                reason="Unicode whitespace detected in shell command.",
                source="bash_rules",
            )
        if COMMAND_SUBSTITUTION_RE.search(command):
            return SafetyDecision(
                decision=Decision.DENY,
                reason="Command substitution detected in shell command.",
                source="bash_rules",
            )
        if PIPE_TO_SHELL_RE.search(lowered):
            return SafetyDecision(
                decision=Decision.DENY,
                reason="Pipe-to-shell execution is blocked.",
                source="bash_rules",
            )
        if any(pattern in lowered for pattern in hard_deny_patterns):
            return SafetyDecision(
                decision=Decision.DENY,
                reason="Shell command matched a hard deny rule.",
                source="bash_rules",
            )
        if SOURCE_RE.search(command) or any(
            fragment in lowered for fragment in ("zsh -c", "bash -c", "sh -c")
        ):
            return SafetyDecision(
                decision=Decision.ASK_USER,
                reason="Shell indirection requires approval.",
                source="bash_rules",
            )
        return SafetyDecision(
            decision=Decision.ALLOW,
            reason="Shell command passed current risk rules.",
            source="bash_rules",
        )

    def _config_rules(self, *, tool_call: ToolCall, spec: ToolSpec) -> SafetyDecision:
        if tool_call.tool_name == "git_push" or (
            tool_call.tool_name == "run_command"
            and not self.settings.git_allow_push
            and "git push" in str(tool_call.arguments.get("command", "")).lower()
        ):
            return SafetyDecision(
                decision=Decision.DENY,
                reason="Git push is disabled by configuration.",
                source="config_rules",
            )
        if tool_call.tool_name == "git_commit" and not self.settings.git_auto_commit_enabled:
            return SafetyDecision(
                decision=Decision.DENY,
                reason="Git auto-commit is disabled by configuration.",
                source="config_rules",
            )
        if tool_call.tool_name == "git_branch_create" and not self.settings.git_allow_branch_create:
            return SafetyDecision(
                decision=Decision.DENY,
                reason="Git branch creation is disabled by configuration.",
                source="config_rules",
            )
        if tool_call.tool_name == "run_command" and not self.settings.allow_network_write_tools:
            command = str(tool_call.arguments.get("command", "")).lower()
            if any(
                fragment in command
                for fragment in ("curl ", "wget ", "nc ", "ncat ", "ssh ", "scp ", "sftp ", "rsync ", "ftp ", "telnet ")
            ):
                return SafetyDecision(
                    decision=Decision.DENY,
                    reason="Network-affecting commands are disabled by configuration.",
                    source="config_rules",
                )
        if spec.resource_scope == "workspace" and not self.settings.allow_cross_workspace_writes:
            path = str(tool_call.arguments.get("path", ""))
            if path.startswith("../") or "/../" in path:
                return SafetyDecision(
                    decision=Decision.DENY,
                    reason="Cross-workspace path detected.",
                    source="config_rules",
                )
        return SafetyDecision(
            decision=Decision.ALLOW,
            reason="Configuration allows the tool.",
            source="config_rules",
        )
