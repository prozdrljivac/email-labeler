"""Application factory and entry point (mirrors Program.cs)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import sentry_sdk
from fastapi import FastAPI

from email_labeler.actions import default_actions
from email_labeler.adapters.gmail import DEFAULT_BASE_URL, AccessTokenProvider, GmailRepository
from email_labeler.config import (
    ConfigurationError,
    GmailConfig,
    RulesProvider,
    WatchRenewalSettings,
    load_rules,
    validate_gmail_config,
)
from email_labeler.engine.processor import EmailProcessor, RulesSource
from email_labeler.health import routes as health_routes
from email_labeler.health.checks import GmailConnectivityHealthCheck, WatchRenewalHealthCheck
from email_labeler.log_format import configure_logging
from email_labeler.ports import GmailRepositoryPort
from email_labeler.services.heartbeat import HeartbeatNotifier, SentryCheckInNotifier
from email_labeler.services.watch_renewal import (
    Clock,
    WatchRenewalService,
    WatchRenewalState,
    utc_now,
)
from email_labeler.webhook import routes as webhook_routes
from email_labeler.webhook.auth import GoogleTokenValidator, TokenValidator

logger = logging.getLogger("EmailLabeler.Program")


@dataclass
class AppDependencies:
    """Everything the app needs; tests replace individual pieces."""

    gmail_config: GmailConfig
    rules: RulesSource
    repository: GmailRepositoryPort
    token_validator: TokenValidator
    watch_settings: WatchRenewalSettings = field(default_factory=WatchRenewalSettings)
    heartbeat: HeartbeatNotifier | None = None
    clock: Clock = utc_now
    run_watch_renewal: bool = True


def create_app(deps: AppDependencies) -> FastAPI:
    state = WatchRenewalState()
    heartbeat = deps.heartbeat or SentryCheckInNotifier(deps.watch_settings)
    renewal = WatchRenewalService(
        deps.repository,
        state,
        heartbeat,
        interval_seconds=deps.watch_settings.interval_days * 86400,
        clock=deps.clock,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(renewal.run()) if deps.run_watch_renewal else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title="Email Labeler", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.gmail_config = deps.gmail_config
    app.state.repository = deps.repository
    app.state.token_validator = deps.token_validator
    app.state.processor = EmailProcessor(deps.repository, deps.rules, default_actions())
    app.state.watch_state = state
    app.state.watch_renewal = renewal
    app.state.health_checks = [
        GmailConnectivityHealthCheck(deps.repository),
        WatchRenewalHealthCheck(state, deps.watch_settings, deps.clock),
    ]
    app.include_router(health_routes.router)
    app.include_router(webhook_routes.router)
    return app


def build_from_environment(
    config_path: Path | None = None,
    env: dict[str, str] | None = None,
) -> AppDependencies:
    """Validate configuration like ValidateOnStart and wire production dependencies."""
    source = dict(os.environ) if env is None else env
    path = config_path or Path(source.get("EMAIL_LABELER_CONFIG", "config.yaml"))

    gmail = GmailConfig.from_env(source)
    errors = validate_gmail_config(gmail)
    try:
        rules = load_rules(path)
    except ConfigurationError as ex:
        errors.extend(ex.errors)
        rules = None
    if errors or rules is None:
        raise ConfigurationError(errors)

    tokens = AccessTokenProvider.from_refresh_token(
        gmail.client_id,
        gmail.client_secret,
        gmail.refresh_token,
        token_uri=source.get("GMAIL_TOKEN_URI") or "https://oauth2.googleapis.com/token",
    )
    repository = GmailRepository(
        httpx.AsyncClient(timeout=httpx.Timeout(100.0)),
        tokens,
        gmail.user_email,
        gmail.topic_name,
        base_url=source.get("GMAIL_API_BASE_URL") or DEFAULT_BASE_URL,
    )
    return AppDependencies(
        gmail_config=gmail,
        rules=RulesProvider(path, rules),
        repository=repository,
        token_validator=GoogleTokenValidator(),
        watch_settings=WatchRenewalSettings.from_env(source),
    )


def init_sentry(dsn: str | None) -> None:
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=dsn or None,
        integrations=[LoggingIntegration(level=logging.INFO, event_level=logging.ERROR)],
    )


def app_from_environment() -> FastAPI:
    """Uvicorn factory: `uvicorn email_labeler.main:app_from_environment --factory`."""
    configure_logging()
    init_sentry(os.environ.get("SENTRY_DSN"))
    try:
        deps = build_from_environment()
    except ConfigurationError as ex:
        for error in ex.errors:
            logger.critical(error)
        raise SystemExit(1) from ex
    return create_app(deps)
