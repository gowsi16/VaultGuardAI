from datetime import datetime
import sqlite3
import pytest

from database.database_manager import Database


def test_sequence_and_rollback(tmp_path):
    db = Database(tmp_path)
    now = datetime.now().astimezone()
    assert db.next_id(now).endswith("-0001")
    assert Database(tmp_path).next_id(now).endswith("-0002")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        conn.execute("INSERT INTO application_settings VALUES ('x','y')")
        conn.execute("INSERT INTO application_settings VALUES ('x','z')")
    with db.connect() as conn:
        assert not conn.execute("SELECT * FROM application_settings").fetchall()
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert db.get() is None
    assert db.history() == []
