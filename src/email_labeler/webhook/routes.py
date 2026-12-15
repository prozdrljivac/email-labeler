"""`POST /labler` webhook (mirrors Endpoints/LablerEndpoints.cs)."""

from __future__ import annotations

import base64
import binascii
import json
import logging
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import ValidationError

from email_labeler.ports import EmailAuthenticationError
from email_labeler.webhook.models import GmailNotification, PubSubPushEnvelope

logger = logging.getLogger("EmailLabeler.Endpoints.LablerEndpoints")

router = APIRouter()

BEARER = "Bearer "


@router.post("/labler")
async def labler(request: Request) -> Response:
    state: Any = request.app.state

    auth = request.headers.get("authorization")
    if auth is None or not auth.startswith(BEARER):
        return Response(status_code=401)
    if not await state.token_validator.validate(
        auth[len(BEARER) :], state.gmail_config.service_account_email
    ):
        return Response(status_code=401)

    try:
        envelope = PubSubPushEnvelope.model_validate_json(await request.body())
    except ValidationError:
        logger.warning("Rejected malformed Pub/Sub push envelope")
        return Response(status_code=400)

    logger.info("Webhook received with message ID %s", envelope.message.message_id)

    try:
        decoded = json.loads(base64.b64decode(envelope.message.data, validate=True).decode("utf-8"))
        if decoded is None:
            logger.warning("Failed to deserialize Pub/Sub notification data")
            return Response(status_code=400)
        if not isinstance(decoded, dict):
            raise ValueError("notification data is not a JSON object")
        notification = GmailNotification.from_json_object(decoded)
    except (binascii.Error, UnicodeDecodeError, ValueError, ValidationError):
        logger.warning("Failed to decode Pub/Sub notification data", exc_info=True)
        return Response(status_code=400)

    logger.debug(
        "Notification decoded for %s at history %s",
        notification.email_address,
        notification.history_id,
    )

    try:
        message_ids = await state.repository.get_new_message_ids(notification.history_id)
        for message_id in message_ids:
            try:
                await state.processor.process(message_id)
            except EmailAuthenticationError:
                raise
            except Exception:
                logger.exception(
                    "Failed to process message %s; skipping to avoid redelivery", message_id
                )
    except EmailAuthenticationError:
        logger.exception(
            "Gmail credentials rejected - re-mint GMAIL_REFRESH_TOKEN and publish the OAuth "
            "consent screen to production"
        )
        return Response(status_code=503)

    return Response(status_code=200)
