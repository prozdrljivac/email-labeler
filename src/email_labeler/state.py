import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

# EXTRA makes the last write survive a power loss, not only a crash.
_SCHEMA = """
PRAGMA synchronous = EXTRA;
CREATE TABLE IF NOT EXISTS state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    history_position INTEGER,
    last_processed_at TEXT,
    last_watch_renewal_at TEXT,
    watch_expires_at TEXT
) STRICT;
INSERT OR IGNORE INTO state (id) VALUES (1);
"""


class StateError(Exception):
    """The state database cannot be used."""


@dataclass(frozen=True)
class State:
    history_position: int | None
    last_processed_at: datetime | None
    last_watch_renewal_at: datetime | None
    watch_expires_at: datetime | None


class StateStore:
    """What the service remembers across restarts, in a one-row SQLite table.

    Only the thread that creates the store can use it.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        try:
            self._connection = sqlite3.connect(path, timeout=1, autocommit=True)
        except sqlite3.Error as error:
            raise StateError(f"cannot open {path}: {error}") from error
        try:
            self._connection.executescript(_SCHEMA)
        except sqlite3.Error as error:
            self._connection.close()
            raise StateError(f"cannot use {path}: {error}") from error

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._connection.close()

    def load(self) -> State:
        position, *times = self._execute(
            "SELECT history_position, last_processed_at, last_watch_renewal_at, watch_expires_at"
            " FROM state"
        ).fetchone()
        return State(position, *(datetime.fromisoformat(time) if time else None for time in times))

    def save_processed(self, position: int, at: datetime) -> None:
        self._execute(
            "UPDATE state SET history_position = ?, last_processed_at = ?", position, _text(at)
        )

    def save_watch(self, position: int, renewed_at: datetime, expires_at: datetime) -> None:
        """Save a renewal. Its position only counts while there is no other."""
        self._execute(
            "UPDATE state SET history_position = coalesce(history_position, ?),"
            " last_watch_renewal_at = ?, watch_expires_at = ?",
            position,
            _text(renewed_at),
            _text(expires_at),
        )

    def _execute(self, statement: str, *values: int | str) -> sqlite3.Cursor:
        try:
            return self._connection.execute(statement, values)
        except sqlite3.Error as error:
            raise StateError(f"cannot use {self._path}: {error}") from error


def _text(time: datetime) -> str:
    return time.astimezone(UTC).isoformat()
