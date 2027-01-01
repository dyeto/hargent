"""`Hargent(...)`: wires every layer and exposes the FastAPI app."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.language_models import BaseChatModel
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from hargent.admin.service import AdminService
from hargent.admin.sync import ConfigSync
from hargent.api import errors
from hargent.api.admin import router as admin_router
from hargent.api.auth import build_auth_router
from hargent.api.connections import router as connections_router
from hargent.api.deps import DEV_USER
from hargent.api.plugins import router as plugins_router
from hargent.api.schedules import router as schedules_router
from hargent.api.skills import router as skills_router
from hargent.api.v1 import router as v1_router
from hargent.auth.identity_tokens import IdentityTokens
from hargent.auth.local import LocalLogin
from hargent.auth.oidc import OidcLogin
from hargent.auth.policy import DefaultPolicy
from hargent.auth.secret_box import LocalSecretBox
from hargent.auth.service import AuthService
from hargent.auth.sessions import SessionManager
from hargent.commands import health
from hargent.config.loader import HargentConfig, OidcOptions, load_config
from hargent.config.settings import Settings
from hargent.domain.agent import Agent, AnyAgent
from hargent.domain.ids import utcnow
from hargent.domain.mcp import McpServer
from hargent.domain.model_provider import ModelProviderConfig
from hargent.domain.usage import ChatSettings, UsageView
from hargent.events.bus import InMemoryEventBus
from hargent.events.log import EventLog
from hargent.events.redis import MemorySignals, RedisEventBus, RedisSignals, redis_client
from hargent.execution.approvals import ThreadApprovals
from hargent.execution.local import LocalExecutor
from hargent.execution.runs import RunRunner, RunService
from hargent.execution.worker import WorkerExecutor, WorkerTimings
from hargent.inbox.service import InboxService
from hargent.interfaces.agent_runtime import RuntimeDeps
from hargent.interfaces.checkpoint_store import CheckpointStore
from hargent.interfaces.event_bus import EventBus
from hargent.interfaces.executor import Executor
from hargent.interfaces.login_method import LoginMethod
from hargent.interfaces.model_provider import ModelProvider
from hargent.interfaces.policy_provider import PolicyProvider
from hargent.interfaces.repositories import Repositories
from hargent.interfaces.telemetry import Telemetry
from hargent.mcp.connections import Connections
from hargent.mcp.pool import SessionPool
from hargent.mcp.provider import McpToolProvider
from hargent.plugins.service import PluginAdmin
from hargent.ratelimit import RateLimits
from hargent.runtime.models import DefaultModelProvider
from hargent.runtime.registry import AgentRegistry
from hargent.runtime.tools import DefaultToolProvider
from hargent.schedules.jobs import TimedJobs
from hargent.schedules.scheduler import SCHEDULER_LOCK, AlwaysHeld, Scheduler, SchedulerTimings
from hargent.schedules.service import ScheduleService
from hargent.skills.library import SkillLibrary, load_folders
from hargent.skills.service import SkillAdmin
from hargent.storage.checkpoints import PostgresCheckpointStore, SqliteCheckpointStore
from hargent.storage.sql import SqlRepositories
from hargent.telemetry import OtlpTelemetry

log = logging.getLogger("hargent")

STATIC_DIR = Path(__file__).parent / "static"


@dataclass
class Services:
    settings: Settings
    chat: ChatSettings
    usage_view: UsageView
    repos: Repositories
    bus: EventBus
    events: EventLog
    checkpoints: CheckpointStore
    models: ModelProvider
    mcp_pool: SessionPool
    mcp: McpToolProvider
    connections: Connections
    tools: DefaultToolProvider
    skills: SkillLibrary
    policy: PolicyProvider
    agents: AgentRegistry
    inbox: InboxService
    runs: RunService
    executor: Executor
    signals: MemorySignals | RedisSignals
    sync: ConfigSync
    sessions: SessionManager
    auth: AuthService
    admin: AdminService
    skill_admin: SkillAdmin
    plugins: PluginAdmin
    schedules: ScheduleService
    scheduler: Scheduler
    limits: RateLimits


class Hargent:
    """Builds a ready-to-run agent harness.

    Every layer has a default; pass an implementation to replace it. `config` (or
    `HARGENT_CONFIG`) names a `hargent.yaml`. Precedence for one setting: code > environment
    variables > `hargent.yaml` > defaults. Named resources (agents, MCP servers, model providers)
    from code and `hargent.yaml` are merged; a name defined in both fails at startup. `skill_folders`
    (code and `hargent.yaml`) are folders of skills, loaded at start and read-only in the admin console.
    `plugin_catalogs` (code, `HARGENT_PLUGIN_CATALOGS` and `hargent.yaml`) are folders or Git URLs of plugin
    catalogs. `telemetry` sets up tracing in each process; the default, `OtlpTelemetry`, sends traces over
    OTLP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.
    """

    def __init__(
        self,
        *,
        config: str | Path | None = None,
        agents: list[AnyAgent] | None = None,
        mcp_servers: list[McpServer] | None = None,
        login: list[LoginMethod] | None = None,
        model_providers: list[ModelProviderConfig] | None = None,
        models: ModelProvider | dict[str, str | BaseChatModel] | None = None,
        policy: PolicyProvider | None = None,
        repositories: Repositories | None = None,
        event_bus: EventBus | None = None,
        checkpoints: CheckpointStore | None = None,
        settings: Settings | None = None,
        chat: ChatSettings | None = None,
        skill_folders: list[str | Path] | None = None,
        plugin_catalogs: list[str | Path] | None = None,
        worker_timings: WorkerTimings | None = None,
        scheduler_timings: SchedulerTimings | None = None,
        telemetry: Telemetry | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.telemetry: Telemetry = telemetry or OtlpTelemetry()
        s = self.settings
        config = config if config is not None else s.config
        file = load_config(config) if config is not None else HargentConfig()
        if file.default_model and "default_model" not in s.model_fields_set:
            s.default_model = file.default_model
        file_agents = file.build_agents()
        agents = _merge("agent", agents or [], file_agents)
        if not agents:
            agents = [Agent(name="assistant", title="Assistant")]
        mcp_servers = _merge("MCP server", mcp_servers or [], file.mcp_servers)
        model_providers = _merge("model provider", model_providers or [], file.models)
        declared = {
            "agent": _sources(agents, file_agents),
            "mcp_server": _sources(mcp_servers, file.mcp_servers),
            "model_provider": _sources(model_providers, file.models),
        }
        if policy is None and file.default_approval is not None:
            policy = DefaultPolicy(default_ask=file.default_approval)

        chat = _chat_settings(chat, s, file)
        self.executor_kind = s.executor or file.executor.provider
        concurrency = s.worker_concurrency or file.executor.concurrency
        in_api = s.worker_in_api if s.worker_in_api is not None else file.executor.in_api
        _check_combination(s, self.executor_kind, in_api)
        self.cors_origins = s.cors_origin_list or [o.rstrip("/") for o in file.cors_origins]
        schedules_enabled = s.schedules_enabled if s.schedules_enabled is not None else file.schedules.enabled

        repos = repositories or SqlRepositories(s.resolved_database_url)
        redis = redis_client(s.redis_url) if self.executor_kind == "worker" else None
        self._redis = redis
        bus = event_bus or (RedisEventBus(redis, s.redis_prefix) if redis is not None else InMemoryEventBus())
        signals = RedisSignals(redis, s.redis_prefix) if redis is not None else MemorySignals()
        events = EventLog(repos, bus)
        if checkpoints is not None:
            checkpoint_store = checkpoints
        elif s.uses_postgres:
            lock = getattr(repos, "startup_lock", None)
            checkpoint_store = PostgresCheckpointStore(s.resolved_database_url, startup_lock=lock or _no_lock)
        else:
            checkpoint_store = SqliteCheckpointStore(s.checkpoint_path)
        if models is not None and not isinstance(models, dict):
            model_provider: ModelProvider = models
        else:
            model_provider = DefaultModelProvider(model_providers, models)
        box = LocalSecretBox(s.resolved_secret_key)
        connections = Connections(repos, box)
        pool = SessionPool(connections=connections)
        mcp_provider = McpToolProvider(_check_servers(agents, mcp_servers), pool, repos.tool_lists)
        tool_provider = DefaultToolProvider(mcp_provider)
        skills = SkillLibrary(
            repos,
            load_folders(
                [(Path(f), "code") for f in skill_folders or []]
                + [(Path(f), "yaml") for f in file.skill_folders]
            ),
        )
        policy_provider = policy or DefaultPolicy()
        deps = RuntimeDeps(
            models=model_provider,
            tools=tool_provider,
            policy=policy_provider,
            checkpoints=checkpoint_store,
            default_model=s.default_model,
            large_result_tokens=s.large_result_tokens,
            toolsets_threshold_tokens=s.toolsets_threshold_tokens,
            chat_prompt=chat.prompt(),
            skills=skills,
        )
        registry = AgentRegistry(agents, deps)
        skills.on_change = registry.invalidate

        def tools_changed(server: McpServer) -> None:
            mcp_provider.catalog.invalidate(server.id)
            registry.tools_listed()

        pool.on_tools_changed = tools_changed
        inbox = InboxService(repos, events, expiry_s=s.inbox_expiry_s)
        approvals = ThreadApprovals(mcp_provider.servers.get)
        runs = RunService(
            repos, events, inbox, registry, policy_provider, s.default_model, model_provider, approvals
        )
        runs.skills = skills
        price_of = getattr(model_provider, "price", lambda _ref: None)
        runner = RunRunner(
            repos,
            events,
            inbox,
            registry,
            max_steps=s.max_steps,
            timeout_s=s.run_timeout_s,
            price_of=price_of,
            usage_view=UsageView(chat.show_usage, price_of),
            approvals=approvals,
        )
        sessions = SessionManager(repos, s.resolved_secret_key, secure=s.secure_cookies)
        auth = AuthService(repos, sessions, login if login is not None else _login_methods(file, s), box)
        auth.identity_tokens = connections.identity = IdentityTokens(repos, box, auth.methods)
        connections.identity.wanted = lambda: any(
            srv.auth_type == "obo" for srv in mcp_provider.servers.values()
        )

        async def obo_tools(user_id: str) -> None:
            """A user's tokens were kept: OBO servers whose tools were unknown list them with them."""
            unknown = [
                srv
                for srv in mcp_provider.servers.values()
                if srv.auth_type == "obo" and not await mcp_provider.catalog.known(srv)
            ]
            for srv in unknown:
                try:
                    await mcp_provider.catalog.tools(srv)
                except Exception:  # listed again when an agent is built
                    log.warning("Cannot list the tools of MCP server %s", srv.name, exc_info=True)
            if unknown:
                registry.tools_listed()

        connections.identity.on_kept = obo_tools
        skill_admin = SkillAdmin(repos, skills, registry, box, allow_local_git=s.env != "production")
        admin = AdminService(
            repos,
            box,
            s,
            model_provider if isinstance(model_provider, DefaultModelProvider) else None,
            mcp_provider,
            registry,
            declared,  # type: ignore[arg-type]
            skills,
        )
        connections.guard = admin.guard

        async def reload() -> None:
            await skills.reload()
            await admin.reload()

        sync = ConfigSync(repos, signals, reload, shared=self.executor_kind == "worker")
        executor: Executor
        if self.executor_kind == "worker":
            executor = WorkerExecutor(
                repos,
                redis,
                s.redis_prefix,
                signals,
                runner,
                run_workers=in_api,
                concurrency=concurrency,
                drain_s=s.worker_drain_s,
                timings=worker_timings,
                on_failed=runs.end_abandoned,
                before_run=sync.check,
            )
            runner.handing_off = executor.handing_off
        else:
            executor = LocalExecutor(runner, max_concurrency=concurrency)
        runs.executor = executor
        schedules = ScheduleService(
            repos,
            runs,
            enabled=schedules_enabled,
            per_user=s.schedules_per_user,
            min_interval_s=s.schedules_min_interval_s,
        )
        tool_provider.schedules = schedules
        leader = getattr(repos, "leader_lock", None)
        scheduler = Scheduler(
            schedules,
            leader(SCHEDULER_LOCK) if leader else AlwaysHeld(),
            timings=scheduler_timings,
            before_tick=sync.check,
            jobs=TimedJobs(repos, skill_admin, sync.changed, retention_runs=s.event_retention_runs),
        )

        self.services = Services(
            settings=s,
            chat=chat,
            usage_view=UsageView(chat.show_usage, price_of),
            repos=repos,
            bus=bus,
            events=events,
            checkpoints=checkpoint_store,
            models=model_provider,
            mcp_pool=pool,
            mcp=mcp_provider,
            connections=connections,
            tools=tool_provider,
            skills=skills,
            policy=policy_provider,
            agents=registry,
            inbox=inbox,
            runs=runs,
            executor=executor,
            signals=signals,
            sync=sync,
            sessions=sessions,
            auth=auth,
            admin=admin,
            skill_admin=skill_admin,
            plugins=PluginAdmin(
                repos,
                admin,
                skill_admin,
                box,
                [str(c) for c in plugin_catalogs or []] + s.plugin_catalog_list + file.plugins.catalogs,
                allow_local_git=s.env != "production",
            ),
            schedules=schedules,
            scheduler=scheduler,
            limits=RateLimits(s.rate_limit_messages, s.rate_limit_logins, redis, s.redis_prefix),
        )
        self._app: FastAPI | None = None
        self.schedules_here = False

    @property
    def app(self) -> FastAPI:
        if self._app is None:
            self._app = self._build_app()
        return self._app

    @property
    def runs_here(self) -> bool:
        """Whether this process executes runs: the local executor, or a worker (`hargent worker`, or inside
        the API process with `HARGENT_WORKER_IN_API`)."""
        executor = self.services.executor
        return not isinstance(executor, WorkerExecutor) or executor.run_workers

    async def start(self, *, serve: bool = True, work: bool = False, schedule: bool = False) -> None:
        """Start the services: `serve` for an API process, `work` for a worker (`hargent worker`), `schedule`
        for the scheduler (`hargent scheduler`)."""
        self.telemetry.register()
        svc = self.services
        if work:
            if not isinstance(svc.executor, WorkerExecutor):
                raise RuntimeError(
                    "it needs HARGENT_EXECUTOR=worker (with `local`, the API process runs the runs)"
                )
            svc.executor.run_workers = True
        if schedule and self.executor_kind != "worker":
            raise RuntimeError(
                "it needs HARGENT_EXECUTOR=worker (with `local`, the API process runs the scheduler)"
            )
        self.schedules_here = schedule or (
            serve and (self.executor_kind == "local" or bool(self.settings.scheduler_in_api))
        )
        await _startup_checks(svc)
        await svc.checkpoints.open()
        if not isinstance(svc.executor, WorkerExecutor):
            await _recover_interrupted_runs(svc)  # one process: what it was running is gone
        if serve:
            await svc.auth.prepare_setup()
        await svc.signals.start()
        await svc.executor.start()
        self._tasks = []
        if self.runs_here and self.settings.inbox_expiry_s:
            self._tasks.append(asyncio.create_task(_expire_inbox(svc), name="hargent:inbox-expiry"))
        if self.schedules_here:
            await svc.scheduler.start()

    async def stop(self) -> None:
        svc = self.services
        for task in getattr(self, "_tasks", []):
            task.cancel()
        await svc.scheduler.stop()
        await svc.executor.stop(drain=isinstance(svc.executor, WorkerExecutor))
        await svc.signals.stop()
        if isinstance(svc.bus, RedisEventBus):
            await svc.bus.close()
        await svc.mcp_pool.close()
        await svc.checkpoints.close()
        await svc.repos.close()
        if self._redis is not None:
            await self._redis.aclose()
        self.telemetry.flush()

    def _build_app(self) -> FastAPI:
        svc = self.services

        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncIterator[None]:
            await self.start(serve=True)
            try:
                yield
            finally:
                await self.stop()

        # Traces are the runs' (see telemetry); FastAPI's own request spans are off.
        app = FastAPI(title="Hargent", lifespan=lifespan, telemetry={"tracing": False})
        app.add_middleware(NoStoreApi)
        app.add_middleware(ConfigChanges, sync=svc.sync)
        app.state.hargent = svc
        app.state.harness = self
        errors.install(app)
        app.include_router(build_auth_router(svc))
        app.include_router(v1_router)
        app.include_router(admin_router)
        app.include_router(skills_router)
        app.include_router(plugins_router)
        app.include_router(connections_router)
        app.include_router(schedules_router)
        if self.cors_origins:
            app.add_middleware(
                CORSMiddleware,
                allow_origins=self.cors_origins,
                allow_credentials=True,
                allow_methods=["*"],
                allow_headers=["*"],
                expose_headers=["Retry-After"],
            )

        @app.get("/healthz", include_in_schema=False)
        async def healthz() -> dict[str, str]:
            return {"status": "ok"}

        @app.get("/readyz", include_in_schema=False)
        async def readyz() -> JSONResponse:
            """Ready when the database answers, and Redis with workers (the checks of `hargent health`)."""
            if problem := await health(svc.settings, self.executor_kind):
                return JSONResponse({"status": "unavailable", "problem": problem}, status_code=503)
            return JSONResponse({"status": "ok"})

        _mount_ui(app)
        return app


class ConfigChanges:
    """After a successful admin change, tell the other processes (`ConfigSync.changed`)."""

    READ_ONLY = ("/test", "/preview")  # admin POSTs that change nothing

    def __init__(self, app: ASGIApp, sync: ConfigSync) -> None:
        self.app = app
        self.sync = sync

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if (
            not path.startswith("/api/admin/")
            or scope["method"] in ("GET", "HEAD", "OPTIONS")
            or path.endswith(self.READ_ONLY)
        ):
            await self.app(scope, receive, send)
            return
        status = 500

        async def send_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, send_status)
        if status < 400:
            await self.sync.changed()


class NoStoreApi:
    """`Cache-Control: no-store` on API answers, so a browser never shows a stale copy."""

    PREFIXES = ("/api/", "/auth/", "/setup")

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.PREFIXES):
            await self.app(scope, receive, send)
            return

        async def send_no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("cache-control", "no-store")
            await send(message)

        await self.app(scope, receive, send_no_store)


def _check_combination(s: Settings, executor: str, in_api: bool) -> None:
    """The executor, database and Redis settings that work together (see "Combinations" in the docs)."""
    if executor == "worker":
        if not s.uses_postgres:
            raise RuntimeError(
                "HARGENT_EXECUTOR=worker needs Postgres (HARGENT_DATABASE_URL=postgresql://…): SQLite is not "
                "shared between processes"
            )
        if not s.redis_url:
            raise RuntimeError("HARGENT_EXECUTOR=worker needs Redis (HARGENT_REDIS_URL=redis://…)")
    else:
        if in_api:
            raise RuntimeError("HARGENT_WORKER_IN_API needs HARGENT_EXECUTOR=worker")
        if s.scheduler_in_api is False:
            raise RuntimeError(
                "HARGENT_SCHEDULER_IN_API=false needs HARGENT_EXECUTOR=worker: with `local` the scheduler "
                "runs in the API process"
            )
        if s.redis_url:
            log.warning("HARGENT_REDIS_URL is set but not used: Redis is used with HARGENT_EXECUTOR=worker")
    if (s.uses_postgres or executor == "worker") and not s.secret_key:
        raise RuntimeError(
            "HARGENT_SECRET_KEY is required with Postgres or workers: every process must seal secrets and "
            "sign sessions with the same key (hargent init writes one)"
        )


@asynccontextmanager
async def _no_lock() -> AsyncIterator[None]:
    yield


def _chat_settings(chat: ChatSettings | None, s: Settings, file: HargentConfig) -> ChatSettings:
    """Code > environment (`HARGENT_CHAT_SHOW_USAGE`) > hargent.yaml > defaults."""
    if chat is not None:
        return chat
    base = file.chat or ChatSettings()
    if (show := s.chat_show_usage_list) is not None:
        return ChatSettings.model_validate({**base.model_dump(), "show_usage": show})
    return base


def _merge(kind: str, from_code: list, from_file: list) -> list:
    """Resources from code and `hargent.yaml`; one name in both fails."""
    both = sorted({r.name for r in from_code} & {r.name for r in from_file})
    if both:
        raise ValueError(f"{kind} {both} defined both in code and in hargent.yaml")
    return [*from_code, *from_file]


def _sources(resources: list, from_file: list) -> dict[str, str]:
    """Name → where it is declared: `file` (hargent.yaml) or `code`."""
    in_file = {r.name for r in from_file}
    return {r.name: "file" if r.name in in_file else "code" for r in resources}


def _check_servers(agents: list[AnyAgent], servers: list[McpServer]) -> list[McpServer]:
    """Server names are unique, and agents only reference declared servers."""
    names = [s.name for s in servers]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise ValueError(f"Duplicate MCP server names {duplicates}")
    for agent in agents:
        for ref in agent.spec.tools.mcp:
            if ref.server not in names:
                raise ValueError(
                    f"Agent '{agent.name}' uses MCP server '{ref.server}', which is not in "
                    f"Hargent(mcp_servers=[...]) or hargent.yaml; declared: {names}"
                )
    return servers


async def _expire_inbox(svc: Services) -> None:
    """Expire overdue inbox items, checking a few times per expiry period (at most every 30 s)."""
    interval = min(30.0, max(svc.settings.inbox_expiry_s / 4, 0.1))
    while True:
        await asyncio.sleep(interval)
        try:
            await svc.runs.expire_inbox()
        except Exception:
            log.exception("Inbox expiry failed")


def _login_methods(file: HargentConfig, s: Settings) -> list[LoginMethod]:
    """`login` in hargent.yaml; else local accounts, and OpenID Connect when `HARGENT_OIDC_ISSUER` is set."""
    if file.login is not None:
        return [
            LocalLogin()
            if entry.provider == "local"
            else OidcLogin(**OidcOptions.model_validate(entry.options).model_dump())
            for entry in file.login
        ]
    methods: list[LoginMethod] = [LocalLogin()]
    if s.oidc_issuer:
        methods.append(
            OidcLogin(
                s.oidc_issuer,
                s.oidc_client_id,
                s.oidc_client_secret,
                title=s.oidc_title,
                scopes=s.oidc_scopes.split(),
            )
        )
    return methods


async def _startup_checks(svc: Services) -> None:
    """Database schema, secret key, configuration and the models agents use; fails before serving anything."""
    s = svc.settings
    if s.no_login and (
        s.env == "production" or urlsplit(s.public_url).hostname not in ("localhost", "127.0.0.1")
    ):
        raise RuntimeError("HARGENT_NO_LOGIN is for development on localhost only")
    if s.auto_migrate:
        await svc.repos.migrate()
    elif await svc.repos.pending_migrations():
        raise RuntimeError(
            "The database has pending migrations: run `hargent db upgrade` (HARGENT_AUTO_MIGRATE=false)"
        )
    if not s.secret_key:
        log.warning(
            "HARGENT_SECRET_KEY is not set: using the key generated in %s. Set HARGENT_SECRET_KEY "
            "(or use a secret manager) so sessions survive losing the data directory.",
            s.data_dir / "secret.key",
        )
    if s.no_login and await svc.repos.users.get_by_email(DEV_USER) is None:
        await svc.repos.users.create(email=DEV_USER, name="Developer", roles=["admin"], password_hash=None)
    await svc.sync.start()  # the version first: a change made while loading is reloaded later
    await svc.skills.load()
    await svc.admin.load()
    for agent in svc.agents.agents.values():
        if missing := svc.skills.unavailable(agent.spec.skills):
            log.warning("Agent '%s' uses skills that are missing or disabled: %s", agent.name, missing)
    for agent in [a for a in svc.agents.agents.values() if a.name in svc.agents.declared]:
        for ref in [agent.spec.model or s.default_model, *agent.spec.allowed_models]:
            try:
                await svc.models.chat_model(ref)
            except Exception as exc:
                raise RuntimeError(f"Agent '{agent.name}' cannot use model '{ref}': {exc}") from exc
    log.info("Hargent ready: agents %s", list(svc.agents.agents))


async def _recover_interrupted_runs(svc: Services) -> None:
    """Runs left pending/running by a previous process (local executor) are marked failed."""
    from hargent.domain.policy import QueryFilter

    for thread in await svc.repos.threads.list(QueryFilter(), limit=10_000):
        if thread.status != "busy":
            continue
        active = await svc.repos.runs.get_active(thread.id)
        async with svc.repos.transaction():
            if active is not None:
                await svc.repos.runs.transition(
                    active.id,
                    ["pending", "running"],
                    "failed",
                    error="Server restarted during the run",
                    ended_at=utcnow(),
                )
            await svc.repos.threads.update(thread.id, status="idle")
        if active is not None:
            await svc.events.append(
                thread.id, "run.failed", {"error": "Server restarted during the run"}, run_id=active.id
            )


def _mount_ui(app: FastAPI) -> None:
    """Serve the built chat app (single container), with SPA fallback."""
    index = STATIC_DIR / "index.html"
    if not index.exists():

        @app.get("/", include_in_schema=False)
        async def no_ui() -> JSONResponse:
            return JSONResponse(
                {"name": "Hargent", "ui": "not built (run `pnpm --dir ui build`)", "api": "/docs"}
            )

        return

    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str, request: Request) -> FileResponse:
        candidate = (STATIC_DIR / path).resolve()
        if path and candidate.is_file() and STATIC_DIR.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(index)
