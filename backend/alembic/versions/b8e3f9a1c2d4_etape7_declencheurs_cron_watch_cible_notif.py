"""Module 21 étape 7 — déclencheurs : planification, Watch -> cible, notifications de fin

Revision ID: b8e3f9a1c2d4
Revises: a7c4e9b21d35
Create Date: 2026-12-04 00:00:00.000000

Périmètre strictement limité au §5 Étape 7 de module-21-flux-modulaires-orchestration.md (pas
d'autogenerate brut — cf. CLAUDE.md, précédent ae104399803a) :
- `flows.schedule`/`last_scheduled_slot_at` (cron sur un Master Flow projet hors domaine) ;
- `medallion_domains.last_scheduled_slot_at` (cron sur le domaine — `schedule` existe déjà,
  posé à l'étape 1) ;
- `file_watches.relaunch_target_kind/relaunch_flow_id/relaunch_domain_id/relaunch_allow_prod`
  (Watch -> cible configurable projet/flux/domaine ; défaut 'project' = comportement actuel
  inchangé, 100% rétrocompatible) ;
- `file_watch_events.pipeline_flow_run_id/pipeline_finished_notified` (notification de fin pour
  une cible projet/flux — le pendant domaine n'a pas besoin de cette table, voir
  `flow_runs.triggered_by_watch_id` ci-dessous) ;
- `flow_runs.triggered_by_watch_id` (notification de fin pour une cible domaine, câblée
  directement dans `domain_orchestrator._advance_run`).

Toutes les colonnes sont nouvelles, nullables ou avec un défaut — additif, zéro impact sur une
ligne existante.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b8e3f9a1c2d4'
down_revision: Union[str, None] = 'a7c4e9b21d35'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    relaunch_target_enum = postgresql.ENUM("project", "flow", "domain", name="file_watch_relaunch_target")
    relaunch_target_enum.create(bind, checkfirst=True)

    # --- flows (+) ---
    op.add_column("flows", sa.Column("schedule", sa.String(length=120), nullable=True))
    op.add_column("flows", sa.Column("last_scheduled_slot_at", sa.DateTime(timezone=True), nullable=True))

    # --- medallion_domains (+) ---
    op.add_column("medallion_domains", sa.Column("last_scheduled_slot_at", sa.DateTime(timezone=True), nullable=True))

    # --- file_watches (+) ---
    op.add_column("file_watches", sa.Column("relaunch_target_kind", relaunch_target_enum, nullable=False, server_default="project"))
    op.add_column("file_watches", sa.Column("relaunch_flow_id", sa.Integer(), sa.ForeignKey("flows.id", ondelete="SET NULL"), nullable=True))
    op.add_column("file_watches", sa.Column("relaunch_domain_id", sa.Integer(), sa.ForeignKey("medallion_domains.id", ondelete="SET NULL"), nullable=True))
    op.add_column("file_watches", sa.Column("relaunch_allow_prod", sa.Boolean(), nullable=False, server_default=sa.text("false")))

    # --- file_watch_events (+) ---
    op.add_column("file_watch_events", sa.Column("pipeline_flow_run_id", sa.Integer(), sa.ForeignKey("flow_runs.id", ondelete="SET NULL"), nullable=True))
    op.add_column("file_watch_events", sa.Column("pipeline_finished_notified", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    # Balayée à chaque tick de poll_due_watches (check_pending_relaunch_notifications) — index
    # partiel pour ne jamais scanner les events qui n'ont ni été relancés, ni déjà notifiés.
    op.create_index(
        "ix_file_watch_events_pending_finish", "file_watch_events", ["pipeline_finished_notified"],
        postgresql_where=sa.text("pipeline_triggered = true AND pipeline_run_id IS NOT NULL"),
    )

    # --- flow_runs (+) ---
    op.add_column("flow_runs", sa.Column("triggered_by_watch_id", sa.Integer(), sa.ForeignKey("file_watches.id", ondelete="SET NULL"), nullable=True))


def downgrade() -> None:
    op.drop_column("flow_runs", "triggered_by_watch_id")

    op.drop_index("ix_file_watch_events_pending_finish", table_name="file_watch_events")
    op.drop_column("file_watch_events", "pipeline_finished_notified")
    op.drop_column("file_watch_events", "pipeline_flow_run_id")

    op.drop_column("file_watches", "relaunch_allow_prod")
    op.drop_column("file_watches", "relaunch_domain_id")
    op.drop_column("file_watches", "relaunch_flow_id")
    op.drop_column("file_watches", "relaunch_target_kind")

    op.drop_column("medallion_domains", "last_scheduled_slot_at")

    op.drop_column("flows", "last_scheduled_slot_at")
    op.drop_column("flows", "schedule")

    op.execute("DROP TYPE file_watch_relaunch_target")
