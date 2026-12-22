import sqlite3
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
        store.save_watch(NOW, NOW + timedelta(days=7))

    with StateStore(path) as store:
        assert store.load() == State(120, NOW, NOW, NOW + timedelta(days=7))


def test_seeding_the_position_does_not_count_as_processing(path: Path) -> None:
    with StateStore(path) as store:
        store.save_position(120)

        assert store.load() == State(120, None, None, None)


def test_saving_replaces_the_previous_values(path: Path) -> None:
    with StateStore(path) as store:
        store.save_processed(120, NOW)
        store.save_processed(130, NOW + timedelta(hours=1))

        assert store.load() == State(130, NOW + timedelta(hours=1), None, None)


def test_a_saved_value_is_durable_without_closing(path: Path) -> None:
    with StateStore(path) as store:
        store.save_position(120)

        with StateStore(path) as other:
            assert other.load().history_position == 120


def test_times_are_stored_in_utc(path: Path) -> None:
    with StateStore(path) as store:
        store.save_processed(120, NOW.astimezone(timezone(timedelta(hours=1))))

    connection = sqlite3.connect(path)
    stored = connection.execute("SELECT last_processed_at FROM state").fetchone()
    connection.close()
    assert stored == ("2026-12-22T09:30:00+00:00",)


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
        store.save_position(120)
        store._connection.execute("PRAGMA query_only = ON")

        with pytest.raises(StateError, match="readonly"):
            store.save_position(130)

        assert store.load().history_position == 120
