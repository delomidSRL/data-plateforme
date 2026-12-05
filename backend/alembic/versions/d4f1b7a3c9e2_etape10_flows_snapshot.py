"""Module 21 étape 10 — flows_snapshot sur medallion_versions

Revision ID: d4f1b7a3c9e2
Revises: c8a2f0e6b913
Create Date: 2026-12-05 12:00:00.000000

Périmètre strictement limité au §5 Étape 10 de module-21-flux-modulaires-orchestration.md : une
seule colonne JSONB nullable, qui porte la structure de flux (couches, flux, nœuds, arêtes,
paramètres) capturée au moment d'un build réussi — voir services/version_snapshot.py. Nullable :
les versions déjà existantes n'en ont pas, une restauration vers l'une d'elles saute simplement
la reconciliation de flux (voir services/version_restore.py) — pas de backfill, zéro régression.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd4f1b7a3c9e2'
down_revision: Union[str, None] = 'c8a2f0e6b913'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("medallion_versions", sa.Column("flows_snapshot", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("medallion_versions", "flows_snapshot")
