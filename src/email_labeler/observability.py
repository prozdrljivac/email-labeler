import json
import logging
import sys
from datetime import UTC, datetime

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # Logs every request at INFO.
    logging.getLogger("httpx2").setLevel(logging.WARNING)


def configure_sentry(dsn: str) -> None:
    """Report logged errors and crashes, without anything that could contain personal data."""
    sentry_sdk.init(
        dsn=dsn,
        # The package is installed, so Sentry would take it for a library and could group
        # unrelated errors into one issue.
        in_app_include=["email_labeler"],
        integrations=[LoggingIntegration(level=None, event_level=logging.ERROR)],
        max_request_body_size="never",
        trace_propagation_targets=[],  # Google has no use for our trace headers.
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "stack_frame_variables": False,
        },
    )
