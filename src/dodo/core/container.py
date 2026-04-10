from __future__ import annotations

from pathlib import Path

from dodo.agents.orchestrator import OrchestrationService
from dodo.auth.service import AuthService
from dodo.auth.sso import SsoService
from dodo.config.service import ConfigService, ConfigServiceError, EnvService, apply_runtime_overrides
from dodo.context.compaction import CompactionService
from dodo.core.model_gateway import ModelGateway, OpenAICompatibleModelGateway
from dodo.core.query_loop import QueryLoop
from dodo.core.run_service import RunService
from dodo.editing.service import EditingService
from dodo.git.service import GitService
from dodo.image.service import ImageService
from dodo.memory.service import MemoryService
from dodo.mcp import McpService
from dodo.mcp.trust_policy import McpTrustPolicy
from dodo.metrics.service import MetricsService
from dodo.observability.service import ObservabilityService
from dodo.plan.service import PlanService
from dodo.plugins import PluginManager
from dodo.plugins.discovery import PluginDiscovery
from dodo.plugins.loader import PluginLoader
from dodo.plugins.trust_policy import PluginTrustPolicy
from dodo.sandbox.service import SandboxService
from dodo.safety.gateway import SafetyGateway
from dodo.search.service import SearchService
from dodo.settings import Settings, clear_settings_cache, get_settings
from dodo.storage.cache import build_cache
from dodo.storage.object_store import FileObjectStore
from dodo.storage.repositories import build_runtime_store
from dodo.testing.service import TestService
from dodo.tools.base import ToolExecutionContext
from dodo.tools.builtin import build_builtin_tools
from dodo.tools.registry import ToolRegistry
from dodo.tools.scheduler import ToolScheduler


class AppContainer:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        model_gateway: ModelGateway | None = None,
    ) -> None:
        self._has_explicit_settings = settings is not None
        self._model_gateway_override = model_gateway
        self._initialize(settings or get_settings(), model_gateway=model_gateway)

    def _initialize(
        self,
        settings: Settings,
        *,
        model_gateway: ModelGateway | None = None,
    ) -> None:
        self.settings = apply_runtime_overrides(settings)
        self.settings.object_store_root.mkdir(parents=True, exist_ok=True)
        self.settings.memory_root.mkdir(parents=True, exist_ok=True)
        Path(self.settings.workspace_root).mkdir(parents=True, exist_ok=True)
        (self.settings.workspace_root / ".dodo").mkdir(parents=True, exist_ok=True)

        self.runtime_store = build_runtime_store(self.settings)
        self.cache = build_cache(self.settings)
        self.object_store = FileObjectStore(self.settings.object_store_root)
        self.config_service = ConfigService(self.settings.workspace_root.resolve())
        self.env_service = EnvService(
            self.settings.workspace_root.resolve(),
            app_master_key=self.settings.app_master_key,
        )
        self.memory_service = MemoryService(self.settings)
        self.metrics_service = MetricsService(self.settings)
        self.auth_service = AuthService(self.runtime_store)
        self.sso_service = SsoService(self.settings, self.auth_service)
        self.image_service = ImageService(
            runtime_store=self.runtime_store,
            object_store=self.object_store,
        )
        self.search_service = SearchService(
            settings=self.settings,
            memory_service=self.memory_service,
        )
        self.observability_service = ObservabilityService(self.runtime_store)
        self.registry = ToolRegistry()
        self.mcp_trust_policy = McpTrustPolicy(self.settings)
        self.mcp_service = McpService(
            runtime_store=self.runtime_store,
            trust_policy=self.mcp_trust_policy,
            registry=self.registry,
        )
        self.plugin_trust_policy = PluginTrustPolicy(self.settings)
        self.plugin_manager = PluginManager(
            runtime_store=self.runtime_store,
            discovery=PluginDiscovery(self.settings),
            loader=PluginLoader(),
            trust_policy=self.plugin_trust_policy,
        )
        self.testing_service = TestService(
            workspace_root=self.settings.workspace_root.resolve(),
            runtime_store=self.runtime_store,
            object_store=self.object_store,
        )
        self.edit_service = EditingService(
            workspace_root=self.settings.workspace_root.resolve(),
            runtime_store=self.runtime_store,
            object_store=self.object_store,
        )
        self.git_service = GitService(self.settings.workspace_root.resolve(), self.settings)
        self.sandbox_service = SandboxService(
            self.settings.workspace_root.resolve(),
            self.settings,
        )
        self.plan_service = PlanService(self.runtime_store)
        for tool in build_builtin_tools():
            self.registry.register(tool)
        self.scheduler = ToolScheduler(
            registry=self.registry,
            read_batch_limit=self.settings.read_batch_limit,
        )
        self.safety_gateway = SafetyGateway(self.settings)
        self.model_gateway = model_gateway or OpenAICompatibleModelGateway(
            base_url=self.settings.model_base_url,
            api_key=self.settings.model_api_key,
            model_name=self.settings.model_name,
            timeout_seconds=self.settings.model_timeout_seconds,
            provider=self.settings.model_provider,
            instruction_role=self.settings.model_instruction_role,
            response_format_mode=self.settings.model_response_format,
            extra_body_json=self.settings.model_extra_body_json,
        )
        self.compaction_service = CompactionService(
            self.settings,
            self.object_store,
        )
        self.query_loop = QueryLoop(
            settings=self.settings,
            runtime_store=self.runtime_store,
            cache=self.cache,
            model_gateway=self.model_gateway,
            registry=self.registry,
            scheduler=self.scheduler,
            memory_service=self.memory_service,
            compaction_service=self.compaction_service,
            safety_gateway=self.safety_gateway,
            plan_service=self.plan_service,
            metrics_service=self.metrics_service,
            tool_context_factory=self.tool_context,
        )
        self.run_service = RunService(
            settings=self.settings,
            runtime_store=self.runtime_store,
            query_loop=self.query_loop,
            memory_service=self.memory_service,
            plan_service=self.plan_service,
            metrics_service=self.metrics_service,
            object_store=self.object_store,
        )
        self.orchestration_service = OrchestrationService(
            settings=self.settings,
            runtime_store=self.runtime_store,
            run_service=self.run_service,
        )

    def reload_configuration(self) -> Settings:
        if self.run_service._background_tasks:
            raise ConfigServiceError("Cannot reload configuration while runs are in progress.")
        if self._has_explicit_settings:
            base = self.settings
        else:
            clear_settings_cache()
            base = get_settings()
        self._initialize(base, model_gateway=self._model_gateway_override)
        return self.settings

    def tool_context(self, *, state) -> ToolExecutionContext:
        return ToolExecutionContext(
            settings=self.settings,
            workspace_root=self.settings.workspace_root.resolve(),
            state=state,
            memory_service=self.memory_service,
            registry=self.registry,
            object_store=self.object_store,
            edit_service=self.edit_service,
            testing_service=self.testing_service,
            image_service=self.image_service,
            search_service=self.search_service,
            auth_service=self.auth_service,
        )
