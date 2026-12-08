"""Module 21 extension — sous-dossiers dans l'explorateur de flux

Revision ID: 23f48da5b42c
Revises: d4f1b7a3c9e2
Create Date: 2026-12-07 00:00:00.000000

Nouvelle table `flow_folders` (dossiers purement visuels, un par couche, imbricables) +
`flows.folder_id`. Aucun effet sur dag_render/run_scope/les task_ids/M17/les versions — voir
services/flow_folders.py. Pas de backfill : toute ligne existante de `flows` reste à la racine
(folder_id NULL).

Deux index d'unicité plutôt qu'une seule UniqueConstraint(layer_id, parent_id, name) : Postgres
ne compare jamais deux NULL comme égaux dans une contrainte UNIQUE classique, donc une colonne
seule ne bloquerait pas deux dossiers racine (parent_id IS NULL) homonymes dans la même couche —
l'index partiel ci-dessous est le seul moyen fiable d'imposer cette règle au niveau racine.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '23f48da5b42c'
down_revision: Union[str, None] = 'd4f1b7a3c9e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "flow_folders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("layer_id", sa.Integer(), sa.ForeignKey("project_layers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey("flow_folders.id"), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_flow_folders_project_id", "flow_folders", ["project_id"])
    op.create_index("ix_flow_folders_layer_id", "flow_folders", ["layer_id"])
    op.create_index("ix_flow_folders_parent_id", "flow_folders", ["parent_id"])
    op.create_unique_constraint("uq_flow_folders_layer_parent_name", "flow_folders", ["layer_id", "parent_id", "name"])
    op.create_index(
        "uq_flow_folders_layer_name_root", "flow_folders", ["layer_id", "name"],
        unique=True, postgresql_where=sa.text("parent_id IS NULL"),
    )

    op.add_column("flows", sa.Column("folder_id", sa.Integer(), sa.ForeignKey("flow_folders.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_flows_folder_id", "flows", ["folder_id"])


def downgrade() -> None:
    op.drop_index("ix_flows_folder_id", table_name="flows")
    op.drop_column("flows", "folder_id")
    op.drop_index("uq_flow_folders_layer_name_root", table_name="flow_folders")
    op.drop_constraint("uq_flow_folders_layer_parent_name", "flow_folders", type_="unique")
    op.drop_index("ix_flow_folders_parent_id", table_name="flow_folders")
    op.drop_index("ix_flow_folders_layer_id", table_name="flow_folders")
    op.drop_index("ix_flow_folders_project_id", table_name="flow_folders")
    op.drop_table("flow_folders")
