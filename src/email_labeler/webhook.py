import logging
from dataclasses import dataclass

from fastapi import Request, Response

from email_labeler.gmail import CredentialsRejectedError, GmailError
from email_labeler.processor import MailProcessor
from email_labeler.pubsub import (
    CertificatesUnavailableError,
    InvalidNotificationError,
    InvalidTokenError,
    TokenVerifier,
    parse_notification,
)
from email_labeler.state import StateError

logger = logging.getLogger(__name__)

DONE = 204
UNAUTHORIZED = 401
RETRY_LATER = 503


@dataclass(frozen=True)
class Webhook:
    """Receives Pub/Sub pushes. Pub/Sub sends a push again unless the answer is a success."""

    verifier: TokenVerifier
    processor: MailProcessor
    mailbox: str

    async def receive(self, request: Request) -> Response:
        return Response(status_code=await self._handle(request))

    async def _handle(self, request: Request) -> int:
        try:
            await self.verifier.verify(request.headers.get("Authorization"))
        except InvalidTokenError as error:
            logger.warning("Push refused: %s", error)
            return UNAUTHORIZED
        except CertificatesUnavailableError as error:
            logger.error("Google's certificates are unavailable: %s", error)
            return RETRY_LATER

        try:
            notification = parse_notification(await request.body())
        except InvalidNotificationError as error:
            logger.warning("Notification ignored: %s", error)
            return DONE
        if notification.email.casefold() != self.mailbox.casefold():
            logger.warning("Notification ignored: it is for another mailbox")
            return DONE

        try:
            await self.processor.process_new_mail()
        except CredentialsRejectedError as error:
            logger.error("Google rejected the credentials, re-mint GMAIL_REFRESH_TOKEN: %s", error)
            return RETRY_LATER
        except (GmailError, StateError) as error:
            logger.error("Processing stopped and will be retried: %s", error)
            return RETRY_LATER
        return DONE
