"""file watch: automatic pipeline relaunch and per-project alert email

Revision ID: f2a7c9d1e4b6
Revises: ae104399803a
Create Date: 2026-12-03 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f2a7c9d1e4b6'
down_revision: Union[str, None] = 'ae104399803a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("medallion_projects", sa.Column("watch_alert_email", sa.String(length=255), nullable=True))
    op.add_column("file_watches", sa.Column("trigger_pipeline_run", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("file_watch_events", sa.Column("pipeline_triggered", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("file_watch_events", sa.Column("pipeline_run_id", sa.Integer(), nullable=True))
    op.add_column("file_watch_events", sa.Column("pipeline_trigger_error", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_file_watch_events_pipeline_run_id", "file_watch_events", "medallion_runs", ["pipeline_run_id"], ["id"], ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_file_watch_events_pipeline_run_id", "file_watch_events", type_="foreignkey")
    op.drop_column("file_watch_events", "pipeline_trigger_error")
    op.drop_column("file_watch_events", "pipeline_run_id")
    op.drop_column("file_watch_events", "pipeline_triggered")
    op.drop_column("file_watches", "trigger_pipeline_run")
    op.drop_column("medallion_projects", "watch_alert_email")
