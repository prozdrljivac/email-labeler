import logging
import sys

import uvicorn

from email_labeler.app import create_app
from email_labeler.observability import configure_logging, configure_sentry
from email_labeler.rules import RulesError
from email_labeler.settings import SettingsError, load_settings

logger = logging.getLogger(__name__)


def main() -> None:
    configure_logging()
    try:
        settings = load_settings()
        if settings.sentry_dsn:
            _start_sentry(settings.sentry_dsn.get_secret_value())
        app = create_app(settings)
    except (SettingsError, RulesError) as error:
        logger.error("Invalid configuration: %s", error)
        sys.exit(1)

    # The container is only reachable through the cluster ingress.
    uvicorn.run(app, host="0.0.0.0", port=8000, log_config=None, access_log=False)  # noqa: S104


def _start_sentry(dsn: str) -> None:
    try:
        configure_sentry(dsn)
    except ValueError:
        # The original error can contain the key.
        raise SettingsError("SENTRY_DSN: not a Sentry DSN") from None
