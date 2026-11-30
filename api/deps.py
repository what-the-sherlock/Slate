"""Composition root for the API: the only api/ module that constructs adapters.

Everything is built lazily on first use (no DB connection at import time) and cached
for the life of the process. Tests override ``get_container`` with fakes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from core.adapters.factories import (
    action_service,
    answer_service,
    auth_service,
    connected_sources,
    discord_service,
    discord_sync,
    email_sender,
    github_service,
    github_sync,
    ingest_service,
    integration_service,
    mail_service,
    mail_sync,
    s3_blob_store,
    search_service,
    worker_trigger,
)
from core.adapters.github.dispatch import NoWorkerTrigger
from core.adapters.postgres.admin import PostgresAdminStore, PostgresAuthEventLog
from core.adapters.postgres.auth import PostgresSessionStore
from core.adapters.postgres.catalog import PostgresCatalog
from core.adapters.postgres.chat import PostgresChatStore
from core.adapters.postgres.engine import EngineKind, create_engine, create_session_factory
from core.adapters.postgres.health import PostgresHealthProbe
from core.adapters.postgres.jobs import PostgresJobQueue
from core.adapters.postgres.rate_limit import PostgresRateLimiter
from core.adapters.postgres.sources import PostgresSourceStore
from core.adapters.postgres.uow import UnitOfWork, make_uow
from core.adapters.postgres.workspaces import PostgresWorkspaceStore
from core.adapters.system import SystemClock
from core.config import Settings, get_settings
from core.domain.integrations import provider
from core.ports.chat import ChatStore
from core.ports.jobs import WorkerTrigger
from core.ports.system import Clock, HealthProbe
from core.services.actions import ActionService
from core.services.admin import AdminService
from core.services.answer import AnswerService
from core.services.auth import AuthService
from core.services.catalog import CatalogService
from core.services.chats import ChatHistory
from core.services.connected import SYNC_CONNECTED, ConnectedSources
from core.services.discord import CONNECTOR as DISCORD
from core.services.discord import SYNC_DISCORD, DiscordService
from core.services.github import CONNECTOR as GITHUB
from core.services.github import SYNC_GITHUB, GitHubService
from core.services.inline import InlineRunner
from core.services.integrations import IntegrationService
from core.services.mail import IMAP, MBOX, SYNC_MAIL, MailService, MboxActions
from core.services.search import SearchService
from core.services.source_actions import ConnectorEntry, SourceActions
from core.services.uploads import PROCESS_UPLOAD, UploadService
from core.services.workspaces import WorkspaceService

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    health: HealthProbe
    expected_revision: str | None
    auth: AuthService
    catalog: CatalogService
    uploads: UploadService | None = None  # None when storage isn't configured
    inline: InlineRunner | None = None  # None without storage + OpenAI key
    search: SearchService | None = None
    answers: AnswerService | None = None  # None without an OpenAI key
    chats: ChatStore | None = None
    chat_history: ChatHistory | None = None  # ADR-0044: rename, delete, restore
    github: GitHubService | None = None
    discord: DiscordService | None = None
    mail: MailService | None = None
    workspaces: WorkspaceService | None = None
    integrations: IntegrationService | None = None  # ADR-0032
    connected: ConnectedSources | None = None  # ADR-0033: OAuth-connected sources
    # Sync now / disconnect for any connected source; built from the fields above when the
    # caller doesn't pass one (tests).
    actions: SourceActions | None = None
    trigger: WorkerTrigger = field(default_factory=NoWorkerTrigger)  # ADR-0035
    admin: AdminService | None = None  # ADR-0042: platform admin console
    agent_actions: ActionService | None = None  # ADR-0046: proposals and approvals
    clock: Clock = field(default_factory=SystemClock)

    @property
    def admin_service(self) -> AdminService:
        if self.admin is None:
            raise RuntimeError("Container.admin is not wired")
        return self.admin

    @property
    def workspaces_service(self) -> WorkspaceService:
        if self.workspaces is None:
            raise RuntimeError("Container.workspaces is not wired")
        return self.workspaces

    @property
    def source_actions(self) -> SourceActions:
        if self.actions is None:
            raise RuntimeError("Container.actions is not wired")
        return self.actions


@lru_cache(maxsize=1)
def expected_migration_head() -> str | None:
    """The newest migration shipped with this code (None before the first one)."""
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


@lru_cache(maxsize=1)
def get_container() -> Container:
    settings = get_settings()
    settings.require_api_settings()
    engine = create_engine(settings.require_database_url(), EngineKind.POOLED)
    uow = make_uow(create_session_factory(engine))
    github, discord = github_service(settings, uow), discord_service(settings, uow)
    mail = mail_service(settings, uow)
    ready = {"github": github.available, "discord": discord.available, "email": mail.available}
    integrations = integration_service(settings, uow, ready)
    connected = connected_sources(settings, uow, integrations)
    trigger = worker_trigger(settings)
    connected_inline = InlineRunner(
        PostgresJobQueue(uow), connected.handle_inline, runner_id="api-inline",
        kinds=frozenset({SYNC_CONNECTED}),
    )  # fmt: skip
    connected_quick = InlineRunner(
        PostgresJobQueue(uow), connected.handle_quick, runner_id="api-quick",
        kinds=frozenset({SYNC_CONNECTED}),
    )  # fmt: skip
    actions = SourceActions(
        PostgresSourceStore(uow),
        {
            GITHUB: ConnectorEntry("GitHub", github, _github_inline(settings, uow)),
            DISCORD: ConnectorEntry(
                "Discord", discord, _discord_inline(settings, uow),
                quick=_discord_inline(settings, uow, quick=True),
            ),
            IMAP: ConnectorEntry(
                "Email", mail, _mail_inline(settings, uow),
                quick=_mail_inline(settings, uow, quick=True),
            ),
            MBOX: ConnectorEntry("Email import", MboxActions(mail)),
            **{
                p: ConnectorEntry(provider(p).name, connected, connected_inline, connected_quick)
                for p in connected.providers
            },
        },
        trigger,
    )  # fmt: skip
    agent_actions = action_service(settings, uow, integrations)
    return Container(
        settings=settings,
        health=PostgresHealthProbe(uow),
        expected_revision=expected_migration_head(),
        auth=auth_service(settings, uow),
        catalog=CatalogService(PostgresCatalog(uow)),
        uploads=_upload_service(settings, uow),
        inline=_inline_runner(settings, uow),
        search=search_service(settings, uow),
        answers=answer_service(
            settings,
            uow,
            freshness=actions,
            access=integrations,
            trigger=trigger,
            actions=agent_actions,
        ),
        chats=PostgresChatStore(uow),
        chat_history=ChatHistory(PostgresChatStore(uow), SystemClock()),
        github=github,
        discord=discord,
        mail=mail,
        integrations=integrations,
        connected=connected,
        workspaces=WorkspaceService(
            PostgresWorkspaceStore(uow),
            PostgresSessionStore(uow),
            PostgresSourceStore(uow),
            PostgresRateLimiter(uow),
            SystemClock(),
            mailer=email_sender(settings),
            app_url=settings.app_url,
        ),
        trigger=trigger,
        admin=AdminService(
            PostgresAdminStore(uow),
            PostgresAuthEventLog(uow),
            PostgresSessionStore(uow),
            SystemClock(),
            owner_email=settings.owner_email,
        ),
        actions=actions,
        agent_actions=agent_actions,
    )


def _upload_service(settings: Settings, uow: UnitOfWork) -> UploadService | None:
    blobs = s3_blob_store(settings)
    if blobs is None or settings.session_secret is None:
        return None
    return UploadService(
        blobs,
        PostgresSourceStore(uow),
        PostgresJobQueue(uow),
        PostgresRateLimiter(uow),
        SystemClock(),
        root_secret=settings.session_secret.get_secret_value().encode(),
    )


def _github_inline(settings: Settings, uow: UnitOfWork) -> InlineRunner | None:
    sync = github_sync(settings, uow)
    if sync is None:
        return None
    return InlineRunner(
        PostgresJobQueue(uow), sync.handle_inline, runner_id="api-inline",
        kinds=frozenset({SYNC_GITHUB}),
    )  # fmt: skip


def _discord_inline(
    settings: Settings, uow: UnitOfWork, *, quick: bool = False
) -> InlineRunner | None:
    sync = discord_sync(settings, uow)
    if sync is None:
        return None
    return InlineRunner(
        PostgresJobQueue(uow), sync.handle_quick if quick else sync.handle_inline,
        runner_id="api-quick" if quick else "api-inline", kinds=frozenset({SYNC_DISCORD}),
    )  # fmt: skip


def _mail_inline(
    settings: Settings, uow: UnitOfWork, *, quick: bool = False
) -> InlineRunner | None:
    sync = mail_sync(settings, uow)
    if sync is None:
        return None
    return InlineRunner(
        PostgresJobQueue(uow), sync.handle_quick if quick else sync.handle_inline,
        runner_id="api-quick" if quick else "api-inline", kinds=frozenset({SYNC_MAIL}),
    )  # fmt: skip


def _inline_runner(settings: Settings, uow: UnitOfWork) -> InlineRunner | None:
    ingest = ingest_service(settings, uow)
    if ingest is None:
        return None
    return InlineRunner(
        PostgresJobQueue(uow), ingest.process_upload, runner_id="api-inline",
        kinds=frozenset({PROCESS_UPLOAD}),
    )  # fmt: skip
