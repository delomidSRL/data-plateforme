"""Module 21 étape 9 — imports : sauvegarde, rétention, devenir de la source

Revision ID: c8a2f0e6b913
Revises: b8e3f9a1c2d4
Create Date: 2026-12-05 00:00:00.000000

Périmètre strictement limité au §5 Étape 9 de module-21-flux-modulaires-orchestration.md :
- `file_imports` gagne une politique de sauvegarde par import (backup_enabled/
  backup_connection_id/backup_prefix/backup_retention) ; `backup_connection_id` est une FK brute
  vers data_sources, même idiome que archive_source_id/target_source_id déjà sur cette table
  (FileImport n'est rattaché à aucun projet, un alias ProjectConnection n'a pas de sens ici) ;
- nouvelle table `file_import_backups` — une ligne par copie de sauvegarde effectivement écrite
  et vérifiée (jamais une tentative échouée), base du calcul de rétention ;
- `file_watch_post_process` (enum) gagne la valeur `delete` — « devenir de la source » n'a de
  sens que pour un import relancé par un FileWatch (seul cas où un fichier source persiste et
  reste localisable après coup), pas une nouvelle colonne sur FileImport.

Toutes les colonnes sont nouvelles, nullables ou avec un défaut — additif, zéro impact sur une
ligne existante. Pas d'import de app.* (cf. CLAUDE.md).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c8a2f0e6b913'
down_revision: Union[str, None] = 'b8e3f9a1c2d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- file_imports (+) ---
    op.add_column("file_imports", sa.Column("backup_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("file_imports", sa.Column("backup_connection_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True))
    op.add_column("file_imports", sa.Column("backup_prefix", sa.String(length=255), nullable=True))
    op.add_column("file_imports", sa.Column("backup_retention", sa.Integer(), nullable=True))

    # --- file_import_backups (new) ---
    op.create_table(
        "file_import_backups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("file_import_id", sa.Integer(), sa.ForeignKey("file_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("backup_path", sa.String(length=1000), nullable=False),
        sa.Column("file_name", sa.String(length=500), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index("ix_file_import_backups_file_import_id", "file_import_backups", ["file_import_id"])

    # --- file_watch_post_process (enum, +) ---
    # autocommit_block() commits the ALTER TYPE on its own (même patron que 68efc079b374).
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE file_watch_post_process ADD VALUE IF NOT EXISTS 'delete'")


def downgrade() -> None:
    op.drop_index("ix_file_import_backups_file_import_id", table_name="file_import_backups")
    op.drop_table("file_import_backups")
    op.drop_column("file_imports", "backup_retention")
    op.drop_column("file_imports", "backup_prefix")
    op.drop_column("file_imports", "backup_connection_id")
    op.drop_column("file_imports", "backup_enabled")
    # Postgres ne permet pas de retirer une valeur d'ENUM — downgrade laisse 'delete' en place
    # (inoffensif : aucune ligne ne peut la référencer une fois la colonne qui l'utilise absente
    # d'un déploiement downgradé, puisque file_watches.post_process existait déjà avant cette
    # révision avec seulement record_only/move).
