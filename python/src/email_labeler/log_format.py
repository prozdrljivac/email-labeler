"""JSON console logging shaped like .NET's JsonConsole formatter."""

from __future__ import annotations

import json
import logging
import sys
import traceback
from datetime import UTC, datetime

_LEVELS = {
    logging.DEBUG: "Debug",
    logging.INFO: "Information",
    logging.WARNING: "Warning",
    logging.ERROR: "Error",
    logging.CRITICAL: "Critical",
}


class DotNetJsonFormatter(logging.Formatter):
    """One JSON object per line: Timestamp, EventId, LogLevel, Category, Message[, Exception]."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "Timestamp": datetime.fromtimestamp(record.created, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "EventId": 0,
            "LogLevel": _LEVELS.get(record.levelno, record.levelname.title()),
            "Category": record.name,
            "Message": record.getMessage(),
        }
        if record.exc_info and record.exc_info[1] is not None:
            payload["Exception"] = "".join(traceback.format_exception(*record.exc_info)).rstrip()
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(DotNetJsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    logging.getLogger("httpx").setLevel(logging.WARNING)
