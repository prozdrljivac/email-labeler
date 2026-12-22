from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypedDict

import httpx2
from fastapi import FastAPI, Request, Response

from email_labeler.gmail import GmailClient
from email_labeler.processor import MailProcessor
from email_labeler.pubsub import TokenVerifier
from email_labeler.rules import RuleBook
from email_labeler.settings import Settings
from email_labeler.state import StateStore
from email_labeler.webhook import Webhook


class _State(TypedDict):
    webhook: Webhook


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
                yield {"webhook": Webhook(verifier, processor, settings.gmail_user_email)}

    app = FastAPI(
        title="Email Labeler", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhook")
    async def webhook(request: Request) -> Response:
        receiver: Webhook = request.state.webhook
        return await receiver.receive(request)

    return app
