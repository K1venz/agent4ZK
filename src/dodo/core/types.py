from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum, IntEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(tz=UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class RunMode(str, Enum):
    PLAN = "plan"
    AUTO = "auto"
    YOLO = "yolo"


class RunStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    ABORTED = "aborted"


class OrchestrationStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class AgentTaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class AgentProfile(str, Enum):
    PLANNER = "planner"
    CODER = "coder"
    REVIEWER = "reviewer"
    DOCUMENTER = "documenter"


class TestFramework(str, Enum):
    __test__ = False

    PYTEST = "pytest"
    JEST = "jest"
    VITEST = "vitest"
    UNKNOWN = "unknown"


class TestRunStatus(str, Enum):
    __test__ = False

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class McpServerTransport(str, Enum):
    LOCAL = "local"
    REMOTE = "remote"


class McpServerStatus(str, Enum):
    DISABLED = "disabled"
    ACTIVE = "active"
    ERROR = "error"


class PluginSource(str, Enum):
    LOCAL = "local"
    REMOTE = "remote"


class PluginStatus(str, Enum):
    DISABLED = "disabled"
    ENABLED = "enabled"
    ERROR = "error"


class CacheSource(str, Enum):
    L1 = "l1"
    L2 = "l2"
    MISS = "miss"


class EditStatus(str, Enum):
    PREVIEWED = "previewed"
    COMMITTED = "committed"
    ROLLED_BACK = "rolled_back"


class PlanStatus(str, Enum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    EXECUTED = "executed"


class SideEffectLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class EventType(str, Enum):
    SESSION_CREATED = "session_created"
    RUN_CREATED = "run_created"
    LOOP_STARTED = "loop_started"
    MODEL_STREAM_DELTA = "model_stream_delta"
    MODEL_COMPLETED = "model_completed"
    TOKEN_USAGE_UPDATED = "token_usage_updated"
    TOOL_BATCH_STARTED = "tool_batch_started"
    TOOL_COMPLETED = "tool_completed"
    TOOL_BATCH_APPLIED = "tool_batch_applied"
    MEMORY_COMMITTED = "memory_committed"
    COMPACTION_APPLIED = "compaction_applied"
    SAFETY_DECISION = "safety_decision"
    PLAN_GENERATED = "plan_generated"
    PLAN_UPDATED = "plan_updated"
    PLAN_EXECUTED = "plan_executed"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
    APPROVAL_RECORDED = "approval_recorded"


class OrchestrationEventType(str, Enum):
    ORCHESTRATION_CREATED = "orchestration_created"
    TASK_CREATED = "task_created"
    TASK_STARTED = "task_started"
    TASK_WAITING_APPROVAL = "task_waiting_approval"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"
    TASK_CANCELED = "task_canceled"
    ORCHESTRATION_PAUSED = "orchestration_paused"
    ORCHESTRATION_RESUMED = "orchestration_resumed"
    ORCHESTRATION_CANCELED = "orchestration_canceled"
    ORCHESTRATION_COMPLETED = "orchestration_completed"
    ORCHESTRATION_FAILED = "orchestration_failed"


class Decision(str, Enum):
    ALLOW = "allow"
    ASK_USER = "ask_user"
    DENY = "deny"


class DecisionSeverity(IntEnum):
    ALLOW = 0
    ASK_USER = 1
    DENY = 2


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class LoopBudget(BaseModel):
    max_loops: int
    max_tool_calls: int
    max_write_calls: int
    token_budget: int
    wall_clock_budget_seconds: int


class ComposerIntents(BaseModel):
    search: bool = False
    think: bool = False
    canvas: bool = False


class ConversationMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    name: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SessionRecord(BaseModel):
    session_id: str = Field(default_factory=lambda: new_id("sess"))
    created_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RunRecord(BaseModel):
    run_id: str = Field(default_factory=lambda: new_id("run"))
    session_id: str
    status: RunStatus = RunStatus.CREATED
    mode: RunMode = RunMode.AUTO
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    input_text: str
    final_output: str | None = None
    error: str | None = None
    context_version: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class EventRecord(BaseModel):
    event_id: str = Field(default_factory=lambda: new_id("evt"))
    run_id: str
    session_id: str
    event_type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class UploadedFileRecord(BaseModel):
    file_id: str = Field(default_factory=lambda: new_id("file"))
    session_id: str | None = None
    name: str
    content_type: str
    size: int
    storage_handle: str
    created_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ContextModifier(BaseModel):
    summary: str
    writes_context: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ToolSpec(BaseModel):
    name: str
    description: str
    compact_description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)
    is_read_only: bool = False
    is_concurrency_safe: bool = False
    is_destructive: bool = False
    side_effect_level: SideEffectLevel = SideEffectLevel.HIGH
    resource_scope: str = "global"
    timeout_seconds: int = 30
    requires_approval: bool = False
    max_result_chars: int = 20_000
    catalog_group: str = "base"


class ToolCall(BaseModel):
    call_id: str = Field(default_factory=lambda: new_id("tool"))
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    base_context_version: int | None = None


class ToolObservation(BaseModel):
    call_id: str
    tool_name: str
    success: bool
    content: str
    data: dict[str, Any] = Field(default_factory=dict)
    context_modifier: ContextModifier | None = None
    offload_key: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class ToolBatch(BaseModel):
    batch_id: str = Field(default_factory=lambda: new_id("batch"))
    calls: list[ToolCall]
    read_only: bool


class PromptSegment(BaseModel):
    name: str
    content: str
    stable: bool
    hash: str


class MemoryPointer(BaseModel):
    source: str
    title: str
    path: str
    excerpt: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class CompressionArtifact(BaseModel):
    level: Literal[
        "snip",
        "microcompact",
        "context_collapse",
        "autocompact",
        "reactive_compact",
    ]
    summary: str
    source_refs: list[str] = Field(default_factory=list)
    recover_handle: str | None = None
    loss_level: int = 0


class SafetyDecision(BaseModel):
    decision: Decision
    reason: str
    source: str
    classifier_score: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AuditEvent(BaseModel):
    audit_id: str = Field(default_factory=lambda: new_id("audit"))
    run_id: str
    prompt_hash: str
    tool_name: str
    tool_args_hash: str
    evidence_refs: list[str] = Field(default_factory=list)
    policy_result: str
    classifier_score: float | None = None
    final_decision: Decision
    mode: RunMode
    operator: str = "system"
    created_at: datetime = Field(default_factory=utcnow)


class LoopState(BaseModel):
    run_id: str
    session_id: str
    iteration: int = 0
    context_version: int = 0
    tool_calls_made: int = 0
    write_calls_made: int = 0
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    status: RunStatus = RunStatus.CREATED
    final_output: str | None = None
    pending_clarification: str | None = None
    compaction_failures: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class ModelTurn(BaseModel):
    action_type: Literal["final_answer", "tool_use", "request_clarification", "abort"]
    message: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    thinking_blocks: list[dict[str, Any]] = Field(default_factory=list)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    raw_response: dict[str, Any] = Field(default_factory=dict)


class RunInput(BaseModel):
    session_id: str
    input_text: str
    mode: RunMode = RunMode.AUTO
    composer_intents: ComposerIntents = Field(default_factory=ComposerIntents)
    attachment_ids: list[str] = Field(default_factory=list)
    confirm_plan: bool = False
    max_thinking_length: int = 0
    plan_run_id: str | None = None
    plan_id: str | None = None
    orchestration_id: str | None = None
    task_id: str | None = None
    task_profile: str | None = None


class RunOutput(BaseModel):
    run: RunRecord
    state: LoopState


class RunCheckpoint(BaseModel):
    state: LoopState
    messages: list[ConversationMessage] = Field(default_factory=list)
    pending_tool_calls: list[ToolCall] = Field(default_factory=list)
    last_prompt_hash: str | None = None


class EditOperationRecord(BaseModel):
    edit_id: str = Field(default_factory=lambda: new_id("edit"))
    session_id: str | None = None
    run_id: str | None = None
    path: str
    reason: str | None = None
    status: EditStatus = EditStatus.PREVIEWED
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    diff_text: str
    original_handle: str
    preview_handle: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class PlanStep(BaseModel):
    step_id: str = Field(default_factory=lambda: new_id("step"))
    title: str
    description: str = ""
    status: str = "pending"
    depends_on: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class PlanArtifact(BaseModel):
    plan_id: str = Field(default_factory=lambda: new_id("plan"))
    run_id: str
    session_id: str
    title: str
    summary: str
    steps: list[PlanStep] = Field(default_factory=list)
    status: PlanStatus = PlanStatus.DRAFT
    confirmed: bool = False
    executed_run_id: str | None = None
    source_message: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class OrchestrationTaskInput(BaseModel):
    profile: AgentProfile
    title: str | None = None
    input_text: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class OrchestrationInput(BaseModel):
    session_id: str
    input_text: str
    tasks: list[OrchestrationTaskInput] = Field(default_factory=list)
    max_parallel_agents: int | None = None
    continue_on_failure: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class OrchestrationRecord(BaseModel):
    orchestration_id: str = Field(default_factory=lambda: new_id("orch"))
    session_id: str
    input_text: str
    status: OrchestrationStatus = OrchestrationStatus.CREATED
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    final_output: str | None = None
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentTaskRecord(BaseModel):
    task_id: str = Field(default_factory=lambda: new_id("agt"))
    orchestration_id: str
    session_id: str
    profile: AgentProfile
    title: str
    input_text: str
    status: AgentTaskStatus = AgentTaskStatus.PENDING
    run_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    depends_on: list[str] = Field(default_factory=list)
    result_summary: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class OrchestrationEventRecord(BaseModel):
    event_id: str = Field(default_factory=lambda: new_id("orch_evt"))
    orchestration_id: str
    session_id: str
    event_type: OrchestrationEventType
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class OrchestrationOutput(BaseModel):
    orchestration: OrchestrationRecord
    tasks: list[AgentTaskRecord] = Field(default_factory=list)


class TestRunRecord(BaseModel):
    test_run_id: str = Field(default_factory=lambda: new_id("test"))
    session_id: str | None = None
    run_id: str | None = None
    framework: TestFramework = TestFramework.UNKNOWN
    command: str
    target: str | None = None
    coverage_requested: bool = False
    coverage_pct: float | None = None
    status: TestRunStatus = TestRunStatus.RUNNING
    success: bool | None = None
    exit_code: int | None = None
    summary: str = ""
    raw_output_handle: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class McpServerRecord(BaseModel):
    server_id: str = Field(default_factory=lambda: new_id("mcp"))
    name: str
    transport: McpServerTransport
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    status: McpServerStatus = McpServerStatus.DISABLED
    trusted: bool = False
    local_allowlisted: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class McpToolRecord(BaseModel):
    tool_id: str = Field(default_factory=lambda: new_id("mcp_tool"))
    server_id: str
    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)
    requires_approval: bool = True
    enabled: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class PluginRecord(BaseModel):
    plugin_id: str = Field(default_factory=lambda: new_id("plugin"))
    name: str
    source: PluginSource
    version: str = "0.1.0"
    manifest_path: str | None = None
    remote_url: str | None = None
    entrypoint: str | None = None
    status: PluginStatus = PluginStatus.DISABLED
    trusted: bool = False
    enabled: bool = False
    local_allowlisted: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class PluginInstallRecord(BaseModel):
    install_id: str = Field(default_factory=lambda: new_id("plugin_install"))
    plugin_id: str
    source: PluginSource
    installed_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class PluginPermissionRecord(BaseModel):
    permission_id: str = Field(default_factory=lambda: new_id("plugin_perm"))
    plugin_id: str
    permission: str
    granted: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SearchHit(BaseModel):
    source: str
    path: str
    title: str
    excerpt: str
    score: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class ImageAnalysisRecord(BaseModel):
    analysis_id: str = Field(default_factory=lambda: new_id("img"))
    file_id: str
    session_id: str | None = None
    mode: str
    summary: str
    text: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AuthUserRecord(BaseModel):
    user_id: str = Field(default_factory=lambda: new_id("user"))
    username: str
    role: str = "admin"
    is_active: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApiTokenRecord(BaseModel):
    token_id: str = Field(default_factory=lambda: new_id("token"))
    user_id: str
    name: str
    token_hash: str
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class RunMetricsRecord(BaseModel):
    run_id: str
    session_id: str
    status: RunStatus
    iterations: int = 0
    tool_calls: int = 0
    write_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    prompt_cache_hits: int = 0
    prompt_cache_misses: int = 0
    tool_contract_cache_writes: int = 0
    model_latency_ms: int = 0
    tool_latency_ms: int = 0
    wall_clock_ms: int = 0
    compaction_count: int = 0
    memory_pointer_count: int = 0
    estimated_cost_usd: float = 0.0
    budget_alert_triggered: bool = False
    budget_alerts: list[str] = Field(default_factory=list)
    budget_exhausted: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)
