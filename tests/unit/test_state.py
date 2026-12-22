import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from email_labeler.state import State, StateError, StateStore

NOW = datetime(2026, 12, 22, 9, 30, tzinfo=UTC)
EMPTY = State(None, None, None, None)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "state.db"


def test_a_new_database_is_empty(path: Path) -> None:
    with StateStore(path) as store:
        assert store.load() == EMPTY


def test_state_survives_a_restart(path: Path) -> None:
    with StateStore(path) as store:
        store.save_processed(120, NOW)
        store.save_watch(100, NOW, NOW + timedelta(days=7))

    with StateStore(path) as store:
        assert store.load() == State(120, NOW, NOW, NOW + timedelta(days=7))


def test_only_the_first_watch_sets_the_position(path: Path) -> None:
    expires = NOW + timedelta(days=7)
    with StateStore(path) as store:
        store.save_watch(120, NOW, expires)
        store.save_watch(130, NOW, expires)

        assert store.load() == State(120, None, NOW, expires)


def test_saving_replaces_the_previous_values(path: Path) -> None:
    with StateStore(path) as store:
        store.save_processed(120, NOW)
        store.save_processed(130, NOW + timedelta(hours=1))

        assert store.load() == State(130, NOW + timedelta(hours=1), None, None)


def test_a_saved_value_is_durable_without_closing(path: Path) -> None:
    with StateStore(path) as store:
        store.save_processed(120, NOW)

        with StateStore(path) as other:
            assert other.load().history_position == 120


def test_each_save_leaves_the_other_values_alone(path: Path) -> None:
    later = NOW + timedelta(hours=1)
    expires = NOW + timedelta(days=7)
    with StateStore(path) as store:
        store.save_watch(100, NOW, expires)
        store.save_processed(120, later)
        assert store.load() == State(120, later, NOW, expires)

        store.save_watch(130, later, expires)
        assert store.load() == State(120, later, later, expires)


def test_times_are_stored_in_utc(path: Path) -> None:
    local = NOW.astimezone(timezone(timedelta(hours=1)))
    with StateStore(path) as store:
        store.save_processed(120, local)
        store.save_watch(100, local, local)

    with closing(sqlite3.connect(path)) as connection:
        (stored,) = connection.execute(
            "SELECT last_processed_at, last_watch_renewal_at, watch_expires_at FROM state"
        )
    assert set(stored) == {"2026-12-22T09:30:00+00:00"}


def test_a_missing_directory_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "missing" / "state.db"

    with pytest.raises(StateError, match=f"cannot open {path}"):
        StateStore(path)


def test_a_file_that_is_not_a_database_is_reported(path: Path) -> None:
    path.write_text("not a database, but long enough to be read as one" * 10)

    with pytest.raises(StateError, match=f"cannot use {path}"):
        StateStore(path)


def test_a_failing_write_is_reported_and_keeps_the_old_state(path: Path) -> None:
    with StateStore(path) as store:
        store.save_processed(120, NOW)
        with closing(sqlite3.connect(path, autocommit=True)) as other:
            other.execute(
                "CREATE TRIGGER fail BEFORE UPDATE ON state"
                " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
            )

        with pytest.raises(StateError, match="disk full"):
            store.save_processed(130, NOW)

        assert store.load().history_position == 120
