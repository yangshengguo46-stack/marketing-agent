"""Persist native run admission keys and payload fingerprints."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column, safe_drop_column

revision = "0019_run_idempotency"
down_revision = "0018_scheduled_task_marketing_binding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("runs"):
        return
    safe_add_column("runs", sa.Column("idempotency_key", sa.String(255), nullable=True))
    safe_add_column("runs", sa.Column("idempotency_fingerprint", sa.String(64), nullable=True))
    if "uq_runs_idempotency_key" not in {item["name"] for item in sa.inspect(op.get_bind()).get_indexes("runs")}:
        op.create_index("uq_runs_idempotency_key", "runs", ["idempotency_key"], unique=True)


def downgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("runs"):
        return
    if "uq_runs_idempotency_key" in {item["name"] for item in sa.inspect(op.get_bind()).get_indexes("runs")}:
        op.drop_index("uq_runs_idempotency_key", table_name="runs")
    safe_drop_column("runs", "idempotency_fingerprint")
    safe_drop_column("runs", "idempotency_key")
