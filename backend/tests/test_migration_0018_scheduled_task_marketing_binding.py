from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy.ext.asyncio import create_async_engine

from deerflow.persistence.bootstrap import _get_alembic_config

pytestmark = pytest.mark.asyncio

REVISION_0017 = "0017_account_launch_plan_unique"
REVISION_0018 = "0018_scheduled_task_marketing_binding"
INDEX_NAME = "ix_scheduled_tasks_marketing_binding_artifact_id"


async def _migrate(db_path: Path, revision: str, *, downgrade: bool = False) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    try:
        config = _get_alembic_config(engine)
        operation = command.downgrade if downgrade else command.upgrade
        await asyncio.to_thread(operation, config, revision)
    finally:
        await engine.dispose()


async def test_0018_adds_and_removes_marketing_binding_column_and_index(tmp_path: Path) -> None:
    db_path = tmp_path / "scheduled-task-marketing-binding.db"
    await _migrate(db_path, REVISION_0017)

    with sqlite3.connect(db_path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(scheduled_tasks)")}
        assert "marketing_binding_artifact_id" not in columns

    await _migrate(db_path, REVISION_0018)
    with sqlite3.connect(db_path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(scheduled_tasks)")}
        indexes = {row[1] for row in connection.execute("PRAGMA index_list(scheduled_tasks)")}
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert "marketing_binding_artifact_id" in columns
        assert INDEX_NAME in indexes
        assert version == (REVISION_0018,)

    await _migrate(db_path, REVISION_0017, downgrade=True)
    with sqlite3.connect(db_path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(scheduled_tasks)")}
        indexes = {row[1] for row in connection.execute("PRAGMA index_list(scheduled_tasks)")}
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert "marketing_binding_artifact_id" not in columns
        assert INDEX_NAME not in indexes
        assert version == (REVISION_0017,)
