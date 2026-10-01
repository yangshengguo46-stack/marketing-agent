"""Bind optional scheduled tasks to server-owned marketing artifacts.

Revision ID: 0018_scheduled_task_marketing_binding
Revises: 0017_account_launch_plan_unique
Create Date: 2026-10-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018_scheduled_task_marketing_binding"
down_revision: str | Sequence[str] | None = "0017_account_launch_plan_unique"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("scheduled_tasks"):
        return
    columns = {column["name"] for column in inspector.get_columns("scheduled_tasks")}
    indexes = {index["name"] for index in inspector.get_indexes("scheduled_tasks")}
    with op.batch_alter_table("scheduled_tasks", schema=None) as batch_op:
        if "marketing_binding_artifact_id" not in columns:
            batch_op.add_column(sa.Column("marketing_binding_artifact_id", sa.String(length=80), nullable=True))
        if "ix_scheduled_tasks_marketing_binding_artifact_id" not in indexes:
            batch_op.create_index("ix_scheduled_tasks_marketing_binding_artifact_id", ["marketing_binding_artifact_id"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("scheduled_tasks"):
        return
    columns = {column["name"] for column in inspector.get_columns("scheduled_tasks")}
    indexes = {index["name"] for index in inspector.get_indexes("scheduled_tasks")}
    with op.batch_alter_table("scheduled_tasks", schema=None) as batch_op:
        if "ix_scheduled_tasks_marketing_binding_artifact_id" in indexes:
            batch_op.drop_index("ix_scheduled_tasks_marketing_binding_artifact_id")
        if "marketing_binding_artifact_id" in columns:
            batch_op.drop_column("marketing_binding_artifact_id")
