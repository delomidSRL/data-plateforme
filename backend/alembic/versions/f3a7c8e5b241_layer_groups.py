"""Module 21 extension — groupes de couches (project_layers)

Revision ID: f3a7c8e5b241
Revises: 23f48da5b42c
Create Date: 2026-12-08 00:00:00.000000

Nouvelle table `layer_groups` (regroupement purement visuel de plusieurs project_layers, un
projet, pas de nesting) + `project_layers.group_id`. Contrairement à flow_folders, ceci ne touche
jamais `project_layers.position` (réellement lu par dag_render/dbt_project/flow_bootstrap comme
ordre de secours) — voir services/layer_groups.py. Pas de backfill : toute couche existante
reste non groupée (group_id NULL).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f3a7c8e5b241'
down_revision: Union[str, None] = '23f48da5b42c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "layer_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_layer_groups_project_id", "layer_groups", ["project_id"])
    op.create_unique_constraint("uq_layer_groups_project_name", "layer_groups", ["project_id", "name"])

    op.add_column("project_layers", sa.Column("group_id", sa.Integer(), sa.ForeignKey("layer_groups.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_project_layers_group_id", "project_layers", ["group_id"])


def downgrade() -> None:
    op.drop_index("ix_project_layers_group_id", table_name="project_layers")
    op.drop_column("project_layers", "group_id")
    op.drop_constraint("uq_layer_groups_project_name", "layer_groups", type_="unique")
    op.drop_index("ix_layer_groups_project_id", table_name="layer_groups")
    op.drop_table("layer_groups")
