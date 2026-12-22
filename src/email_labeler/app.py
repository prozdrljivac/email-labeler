import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypedDict

import httpx2
from fastapi import FastAPI, Request, Response

from email_labeler.gmail import GmailClient
from email_labeler.health import Health, Report, Status
from email_labeler.processor import MailProcessor
from email_labeler.pubsub import TokenVerifier
from email_labeler.rules import RuleBook
from email_labeler.settings import Settings
from email_labeler.state import StateStore
from email_labeler.watch import WatchRenewal
from email_labeler.webhook import Webhook


class _State(TypedDict):
    webhook: Webhook
    health: Health


def create_app(settings: Settings, transport: httpx2.AsyncBaseTransport | None = None) -> FastAPI:
    rules = RuleBook(settings.rules_path)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[_State]:
        with StateStore(settings.database_path) as store:
            async with httpx2.AsyncClient(transport=transport, timeout=10) as http:
                gmail = GmailClient(
                    http,
                    client_id=settings.gmail_client_id,
                    client_secret=settings.gmail_client_secret.get_secret_value(),
                    refresh_token=settings.gmail_refresh_token.get_secret_value(),
                )
                verifier = TokenVerifier(
                    http,
                    audience=settings.pubsub_audience,
                    service_account=settings.pubsub_service_account_email,
                )
                processor = MailProcessor(gmail, rules, store, rescan_days=settings.rescan_days)
                watch = WatchRenewal(gmail, store, settings.pubsub_topic_name)
                webhook = Webhook(verifier, processor, settings.gmail_user_email)
                renewal = asyncio.create_task(watch.run())
                try:
                    yield {"webhook": webhook, "health": Health(gmail, store, webhook)}
                finally:
                    renewal.cancel()
                    await asyncio.wait([renewal])

    app = FastAPI(
        title="Email Labeler", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready(request: Request) -> Response:
        health: Health = request.state.health
        return Response(status_code=200 if health.ready() else 503)

    @app.get("/health")
    async def report(request: Request, response: Response) -> Report:
        health: Health = request.state.health
        report = await health.report()
        if report.status is Status.UNHEALTHY:
            response.status_code = 503
        return report

    @app.post("/webhook")
    async def receive(request: Request) -> Response:
        receiver: Webhook = request.state.webhook
        return await receiver.receive(request)

    return app
