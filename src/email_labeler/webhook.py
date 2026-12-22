import logging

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


class Webhook:
    """Receives Pub/Sub pushes. Pub/Sub sends a push again unless the answer is a success."""

    def __init__(self, verifier: TokenVerifier, processor: MailProcessor, mailbox: str) -> None:
        self._verifier = verifier
        self._processor = processor
        self._mailbox = mailbox
        self.failures = 0
        self.last_error = ""

    async def receive(self, request: Request) -> Response:
        try:
            return Response(status_code=await self._handle(request))
        except Exception as error:
            self._count(error)
            raise

    async def _handle(self, request: Request) -> int:
        try:
            await self._verifier.verify(request.headers.get("Authorization"))
        except InvalidTokenError as error:
            logger.warning("Push refused: %s", error)
            return UNAUTHORIZED
        except CertificatesUnavailableError as error:
            logger.error("Google's certificates are unavailable: %s", error)
            self._count(error)
            return RETRY_LATER

        try:
            notification = parse_notification(await request.body())
        except InvalidNotificationError as error:
            logger.warning("Notification ignored: %s", error)
            return DONE
        if notification.email.casefold() != self._mailbox.casefold():
            logger.warning("Notification ignored: it is for another mailbox")
            return DONE

        try:
            await self._processor.process_new_mail()
        except CredentialsRejectedError as error:
            logger.error("Google rejected the credentials, re-mint GMAIL_REFRESH_TOKEN: %s", error)
            self._count(error)
            return RETRY_LATER
        except (GmailError, StateError) as error:
            logger.error("Processing stopped and will be retried: %s", error)
            self._count(error)
            return RETRY_LATER
        self.failures = 0
        return DONE

    def _count(self, error: Exception) -> None:
        self.failures += 1
        self.last_error = type(error).__name__
