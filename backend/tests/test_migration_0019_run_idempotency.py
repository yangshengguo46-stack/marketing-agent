"""Upgrade an existing native runs table without erasing ordinary history."""

from __future__ import annotations

import asyncio
import sqlite3

import pytest
from alembic import command
from sqlalchemy.ext.asyncio import create_async_engine

from deerflow.persistence.bootstrap import _get_alembic_config


@pytest.mark.anyio
async def test_native_key_upgrade_uniqueness_and_downgrade_preserve_runs(tmp_path):
    db_path = tmp_path / "old-runs.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE runs (run_id VARCHAR(64) PRIMARY KEY, thread_id VARCHAR(64), status VARCHAR(20))")
        conn.execute("INSERT INTO runs VALUES ('legacy', 'thread', 'success')")
        conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(64) PRIMARY KEY)")
        conn.execute("INSERT INTO alembic_version VALUES ('0018_scheduled_task_marketing_binding')")
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        config = _get_alembic_config(engine)
        await asyncio.to_thread(command.upgrade, config, "head")
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT idempotency_key, idempotency_fingerprint FROM runs WHERE run_id='legacy'").fetchone() == (None, None)
            conn.execute("UPDATE runs SET idempotency_key='request', idempotency_fingerprint='fingerprint' WHERE run_id='legacy'")
            conn.commit()
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO runs VALUES ('duplicate', 'thread', 'success', 'request', 'fingerprint')")
            # NULL keys remain compatible with normal native history.
            conn.execute("INSERT INTO runs (run_id, thread_id, status) VALUES ('ordinary', 'thread', 'success')")
        await asyncio.to_thread(command.downgrade, config, "0018_scheduled_task_marketing_binding")
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT run_id FROM runs ORDER BY run_id").fetchall() == [("legacy",), ("ordinary",)]
        await asyncio.to_thread(command.upgrade, config, "head")
    finally:
        await engine.dispose()
