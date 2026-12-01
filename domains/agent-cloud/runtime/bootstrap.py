"""AgentCloudRuntime composition root assembling services, kernel, profiles, and extensions."""

from __future__ import annotations

import os
from pathlib import Path

from contracts import ActorScope, ExplicitContext, PermissionMode, Plugin, ScheduledJob, TurnRequest
from kernel import AgentHarness, ContextBuilder, PluginHost, register_subagent_tool
from services.files import DocumentService, ImageAttachmentStore
from services.governance import GovernancePolicy
from services.memory import ExternalMemoryProvider, FileMemoryService, MemoryReflector, WikiMemoryService
from services.model import ModelConfig, ModelProvider, OpenAICompatibleProvider, RetryingModelProvider
from services.scheduler import HEARTBEAT_OK_SENTINEL, ProactiveScheduler, ScheduleStore
from services.skills import SkillRegistry
from services.storage import SQLiteThreadStore, ThreadStore
from services.tools import MCPGateway, ToolRegistry, load_mcp_configs_from_file, register_builtin_tools

from .extensions import (
    AsyncClipExtension,
    EvidenceCardGuardPlugin,
    InboxRankerExtension,
    RepeatToolGuardPlugin,
    TodoPlugin,
    WorkspacePlugin,
)
from .profiles import (
    AgentProfile,
    default_personal_assistant_profile,
    default_subagent_profile,
    load_profile_from_yaml,
)


def default_agent_cloud_home() -> Path:
    """Resolve runtime home outside the source tree (`AGENT_CLOUD_HOME` or `~/.agent-cloud`)."""
    raw = os.getenv("AGENT_CLOUD_HOME", "").strip()
    return Path(raw).expanduser() if raw else (Path.home() / ".agent-cloud")


class AgentCloudRuntime:
    """Self-contained composition root wiring agent-cloud services, kernel, profiles, and extensions."""

    def __init__(
        self,
        *,
        model: ModelProvider,
        store: ThreadStore,
        memory: FileMemoryService,
        wiki: WikiMemoryService,
        documents: DocumentService,
        attachments: ImageAttachmentStore,
        schedules: ScheduleStore,
        skills: SkillRegistry,
        tools: ToolRegistry,
        mcp_gateway: MCPGateway,
        governance: GovernancePolicy,
        plugins: PluginHost,
        profiles: dict[str, AgentProfile],
        default_app_id: str,
        use_llm_compaction: bool = False,
        external_memory: ExternalMemoryProvider | None = None,
        vision_model: ModelProvider | None = None,
        reflector: MemoryReflector | None = None,
        enable_scheduler: bool = True,
        scheduler_poll_seconds: float = 15.0,
        inbox_ranker: InboxRankerExtension | None = None,
        async_clip: AsyncClipExtension | None = None,
    ) -> None:
        self.model = model
        self.store = store
        self.memory = memory
        self.wiki = wiki
        self.external_memory = external_memory
        self.documents = documents
        self.attachments = attachments
        self.schedules = schedules
        self.inbox_ranker = inbox_ranker
        self.async_clip = async_clip
        self.vision_model = vision_model
        self.reflector = reflector
        self._enable_scheduler = enable_scheduler
        self.skills = skills
        self.tools = tools
        self.mcp_gateway = mcp_gateway
        self.governance = governance
        self.plugins = plugins
        self.profiles = profiles
        self.default_app_id = default_app_id

        primary_profile = profiles[default_app_id]
        self.context_builder = ContextBuilder(
            memory=memory,
            documents=documents,
            skills=skills,
            implicit_provider=primary_profile.implicit_context_provider,
            external_memory=external_memory,
            wiki=wiki,
            attachments=attachments,
            vision_model=vision_model,
            supports_image_input=bool(getattr(model, "supports_image_input", False)),
        )
        self.harness = AgentHarness(
            model=model,
            store=store,
            context_builder=self.context_builder,
            tools=tools,
            governance=governance,
            system_prompt_resolver=self.resolve_system_prompt,
            plugins=plugins,
            use_llm_compaction=use_llm_compaction,
            memory=memory,
            external_memory=external_memory,
            memory_reflector=reflector,
        )
        register_subagent_tool(self.tools, self.harness)
        self.scheduler = ProactiveScheduler(
            store=schedules,
            runner=self._run_scheduled_job,
            poll_interval_seconds=scheduler_poll_seconds,
        )

    @classmethod
    def create(
        cls,
        *,
        data_dir: str | Path | None = None,
        model: ModelProvider | None = None,
        vision_model: ModelProvider | None = None,
        reflect_model: ModelProvider | None = None,
        profiles: list[AgentProfile] | None = None,
        governance: GovernancePolicy | None = None,
        store: ThreadStore | None = None,
        plugins: list[Plugin] | None = None,
        workspace_root: str | Path | None = None,
        mcp_config_path: str | Path | None = None,
        profile_path: str | Path | None = None,
        external_memory: ExternalMemoryProvider | None = None,
        enable_model_retry: bool = True,
        enable_background_reflection: bool | None = None,
        enable_scheduler: bool = True,
        scheduler_poll_seconds: float = 15.0,
        use_llm_compaction: bool = False,
        max_tool_output_tokens: int = 2500,
        max_tool_output_bytes: int = 12_000,
        max_wiki_domains: int = 12,
    ) -> AgentCloudRuntime:
        root = Path(data_dir).expanduser() if data_dir is not None else (default_agent_cloud_home() / "data")
        root.mkdir(parents=True, exist_ok=True)
        db_file = root / "agent_cloud.db"

        base_model = model or OpenAICompatibleProvider(ModelConfig.from_env())
        resolved_model: ModelProvider = (
            RetryingModelProvider(base_model) if (model is None and enable_model_retry) else base_model
        )

        # Hermes-style auxiliary model slot routing (`AGENT_VISION_*` / `AGENT_REFLECT_*`).
        resolved_vision = vision_model
        if resolved_vision is None and model is None:
            vis_cfg = ModelConfig.from_auxiliary_env("vision")
            if vis_cfg is not None:
                resolved_vision = RetryingModelProvider(OpenAICompatibleProvider(vis_cfg))

        resolved_reflect_model = reflect_model
        if resolved_reflect_model is None and model is None:
            ref_cfg = ModelConfig.from_auxiliary_env("reflect")
            if ref_cfg is not None:
                resolved_reflect_model = RetryingModelProvider(OpenAICompatibleProvider(ref_cfg))

        # Auto-enable background reflection in production env mode, or whenever explicitly requested/configured.
        env_reflect_flag = os.getenv("AGENT_CLOUD_AUTO_REFLECT", "true").lower() in {"1", "true", "yes"}
        if enable_background_reflection is None:
            reflect_enabled = (resolved_reflect_model is not None) or (model is None and env_reflect_flag)
        else:
            reflect_enabled = enable_background_reflection

        resolved_store = store or SQLiteThreadStore(db_file)
        memory = FileMemoryService(root / "memory", db_path=db_file)
        wiki = WikiMemoryService(root / "memory", db_path=db_file, max_domains=max_wiki_domains)
        documents = DocumentService(root / "files")
        attachments = ImageAttachmentStore(root / "attachments")
        schedules = ScheduleStore(db_file)

        reflector = MemoryReflector(
            model=resolved_reflect_model or resolved_model,
            memory=memory,
            wiki=wiki,
            enabled=reflect_enabled,
        )

        resolved_profile_path = profile_path or os.getenv("AGENT_CLOUD_PROFILE_PATH") or None
        if profiles:
            profile_list = list(profiles)
        elif resolved_profile_path:
            profile_list = [load_profile_from_yaml(resolved_profile_path)]
        else:
            profile_list = [default_personal_assistant_profile()]
        if mcp_config_path:
            extra_mcp = load_mcp_configs_from_file(mcp_config_path)
            profile_list[0].mcp_servers.extend(extra_mcp)
        elif os.getenv("AGENT_CLOUD_MCP_CONFIG"):
            extra_mcp = load_mcp_configs_from_file(os.environ["AGENT_CLOUD_MCP_CONFIG"])
            profile_list[0].mcp_servers.extend(extra_mcp)

        profile_map = {p.app_id: p for p in profile_list}
        if "subagent" not in profile_map:
            profile_map["subagent"] = default_subagent_profile()
        default_app_id = profile_list[0].app_id

        skill_dirs: list[Path] = []
        for p in profile_list:
            skill_dirs.extend(p.skill_dirs)
        skills = SkillRegistry(skill_dirs=skill_dirs, allowlist=profile_list[0].skill_allowlist)

        tools = ToolRegistry(
            documents=documents,
            max_model_view_tokens=max_tool_output_tokens,
            max_model_view_bytes=max_tool_output_bytes,
        )
        register_builtin_tools(
            tools,
            documents=documents,
            memory=memory,
            skills=skills,
            store=resolved_store,
            external_memory=external_memory,
            wiki=wiki,
            attachments=attachments,
            vision_model=resolved_vision,
            schedules=schedules,
        )
        mcp_gateway = MCPGateway(tools)
        resolved_gov = governance or GovernancePolicy()

        plugin_host = PluginHost()
        # Built-in optional runtime extensions mounted above the microkernel.
        plugin_host.mount(RepeatToolGuardPlugin())
        plugin_host.mount(EvidenceCardGuardPlugin())
        plugin_host.mount(TodoPlugin(store=resolved_store, registry=tools))
        if workspace_root is not None:
            plugin_host.mount(WorkspacePlugin(root_dir=workspace_root, registry=tools))
        for extra_plugin in plugins or []:
            plugin_host.mount(extra_plugin)

        ext_db = root / "runtime_extensions.sqlite3"
        inbox_ranker = InboxRankerExtension(db_path=ext_db, schedules=schedules)
        async_clip = AsyncClipExtension(
            db_path=ext_db,
            documents=documents,
            wiki=wiki,
            schedules=schedules,
        )

        return cls(
            model=resolved_model,
            store=resolved_store,
            memory=memory,
            wiki=wiki,
            documents=documents,
            attachments=attachments,
            schedules=schedules,
            skills=skills,
            tools=tools,
            mcp_gateway=mcp_gateway,
            governance=resolved_gov,
            plugins=plugin_host,
            profiles=profile_map,
            default_app_id=default_app_id,
            use_llm_compaction=use_llm_compaction,
            external_memory=external_memory,
            vision_model=resolved_vision,
            reflector=reflector,
            enable_scheduler=enable_scheduler,
            scheduler_poll_seconds=scheduler_poll_seconds,
            inbox_ranker=inbox_ranker,
            async_clip=async_clip,
        )

    def resolve_system_prompt(self, app_id: str) -> str:
        profile = self.profiles.get(app_id) or self.profiles[self.default_app_id]
        return profile.system_prompt

    async def _run_scheduled_job(self, job: ScheduledJob) -> dict[str, object]:
        """Execute a due scheduled/heartbeat job in safe READONLY mode (Hermes headless invariant)."""
        actor = ActorScope(tenant_id=job.tenant_id, user_id=job.user_id)
        thread = self.store.get_thread(actor, job.thread_id) if job.thread_id else None
        if thread is None:
            thread = self.store.create_thread(
                actor,
                app_id=self.default_app_id,
                title=f"[Proactive] {job.name}",
                permission_mode=PermissionMode.READONLY,
            )

        if job.schedule_kind == "heartbeat":
            msg = (
                f"[PROACTIVE HEARTBEAT: {job.name}]\n"
                f"{job.prompt}\n\n"
                f"If nothing requires the user's attention right now, reply with exactly `{HEARTBEAT_OK_SENTINEL}`."
            )
        else:
            msg = f"[SCHEDULED TASK: {job.name}]\n{job.prompt}"

        turn = await self.harness.run_turn(
            TurnRequest(
                actor=actor,
                thread_id=thread.thread_id,
                app_id=thread.app_id,
                explicit_context=ExplicitContext(message=msg),
                permission_mode=PermissionMode.READONLY,
            )
        )
        return {
            "thread_id": turn.thread_id,
            "turn_id": turn.turn_id,
            "reply": turn.reply,
            "cards": turn.cards,
        }

    async def start(self) -> None:
        """Connect MCP servers and start the proactive scheduler ticker."""
        seen: set[str] = set()
        for profile in self.profiles.values():
            for cfg in profile.mcp_servers:
                if cfg.name in seen:
                    continue
                seen.add(cfg.name)
                await self.mcp_gateway.mount_server(cfg)
        if self._enable_scheduler:
            self.scheduler.start()

    async def close(self) -> None:
        await self.scheduler.stop()
        if self.async_clip is not None:
            await self.async_clip.drain()
        if self.reflector is not None:
            await self.reflector.drain()
        await self.mcp_gateway.close()
