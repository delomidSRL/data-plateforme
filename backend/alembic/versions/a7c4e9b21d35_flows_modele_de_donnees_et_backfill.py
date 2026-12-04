"""Module 21 étape 1 — flux modulaires : modèle de données + backfill rétrocompatible

Revision ID: a7c4e9b21d35
Revises: f2a7c9d1e4b6
Create Date: 2026-12-04 00:00:00.000000

Périmètre strictement limité au §3 de module-21-flux-modulaires-orchestration.md (pas
d'autogenerate brut — cf. ETAT-IMPLEMENTATION.md §4, précédent ae104399803a) : tables
medallion_domains/project_connections/project_layers/flows/flow_nodes/flow_edges/flow_params/
flow_runs/flow_node_runs, + colonnes medallion_projects.domain_id/orchestration_mode et
medallion_datasets.layer_id/flow_id.

Le backfill n'importe jamais `app.*` (aucune migration existante du dépôt ne le fait — voir
ae104399803a et consorts) : il recalcule tout via de simples `sa.table()`/`sa.column()` sur la
connexion Alembic, pour rester indépendant de l'état futur des modèles/services ORM. Chaque
projet existant reçoit : 2 connexions déclarées (WAREHOUSE/OBJECT_STORE depuis son binding
home) + une par source_id bronze distinct des deux premières ; 3 couches Bronze/Silver/Gold
dont la cible est la localisation physique RÉELLE actuelle (jamais le schéma `dp_<projet>_
<couche>` proposé par défaut pour les NOUVELLES couches à l'étape 2 — ici la règle est "cible =
existant", §5 étape 1) ; un canvas enfant par couche contenant ses datasets existants ; un
Master Flow par couche (référence son canvas enfant) ; un Master Flow projet (Bronze → Silver →
Gold). `orchestration_mode` reste 'legacy' (valeur par défaut de la colonne) et
`has_pending_changes` n'est jamais touché — aucun comportement observable ne change (voir le
test backend/tests/test_dag_byte_identical.py).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a7c4e9b21d35'
down_revision: Union[str, None] = 'f2a7c9d1e4b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    # medallion_orchestration_mode est ajouté à une table EXISTANTE (add_column, pas
    # create_table) : il faut le créer explicitement, create_table() ne le fera pas pour nous
    # ici (cf. b2c3d4e5f6a7 pour le même motif).
    orchestration_mode_enum = postgresql.ENUM("legacy", "flows", name="medallion_orchestration_mode", create_type=False)
    orchestration_mode_enum.create(bind, checkfirst=True)

    # --- medallion_domains ---
    op.create_table(
        "medallion_domains",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("default_environment", postgresql.ENUM(name="binding_environment", create_type=False), nullable=False, server_default="dev"),
        sa.Column("schedule", sa.String(length=120), nullable=True),
        sa.Column("max_concurrent_runs", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_medallion_domains_owner_id", "medallion_domains", ["owner_id"])

    # --- medallion_projects (+) ---
    op.add_column("medallion_projects", sa.Column("domain_id", sa.Integer(), sa.ForeignKey("medallion_domains.id", ondelete="SET NULL"), nullable=True))
    op.add_column("medallion_projects", sa.Column("orchestration_mode", orchestration_mode_enum, nullable=False, server_default="legacy"))

    # --- project_connections ---
    op.create_table(
        "project_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("alias", sa.String(length=60), nullable=False),
        sa.Column("kind", postgresql.ENUM("oracle", "object_store", "warehouse", "mysql", name="project_connection_kind"), nullable=False),
        sa.Column("data_source_id", sa.Integer(), sa.ForeignKey("data_sources.id"), nullable=False),
        sa.UniqueConstraint("project_id", "alias", name="uq_project_connections_project_alias"),
    )
    op.create_index("ix_project_connections_project_id", "project_connections", ["project_id"])

    # --- project_layers ---
    op.create_table(
        "project_layers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        # Réutilise le type Postgres existant medallion_layer (pas touché, §1 point 3).
        sa.Column("role", postgresql.ENUM(name="medallion_layer", create_type=False), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("target_connection_id", sa.Integer(), sa.ForeignKey("project_connections.id"), nullable=False),
        sa.Column("target_schema", sa.String(length=120), nullable=True),
        sa.Column("target_prefix", sa.String(length=255), nullable=True),
        sa.UniqueConstraint("project_id", "name", name="uq_project_layers_project_name"),
    )
    op.create_index("ix_project_layers_project_id", "project_layers", ["project_id"])

    # --- flows ---
    op.create_table(
        "flows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("domain_id", sa.Integer(), sa.ForeignKey("medallion_domains.id", ondelete="CASCADE"), nullable=True),
        sa.Column("layer_id", sa.Integer(), sa.ForeignKey("project_layers.id", ondelete="CASCADE"), nullable=True),
        sa.Column("scope", postgresql.ENUM("domain", "project_master", "layer_master", "child", name="flow_scope"), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("position_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_flows_project_id", "flows", ["project_id"])
    op.create_index("ix_flows_domain_id", "flows", ["domain_id"])
    op.create_index("ix_flows_layer_id", "flows", ["layer_id"])
    # Un seul project_master par projet, un seul layer_master par couche (§3) — index uniques
    # partiels, pas de contrainte portable autrement.
    op.create_index(
        "uq_flows_one_project_master_per_project", "flows", ["project_id"],
        unique=True, postgresql_where=sa.text("scope = 'project_master'"),
    )
    op.create_index(
        "uq_flows_one_layer_master_per_layer", "flows", ["layer_id"],
        unique=True, postgresql_where=sa.text("scope = 'layer_master'"),
    )

    # --- flow_nodes ---
    op.create_table(
        "flow_nodes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("flow_id", sa.Integer(), sa.ForeignKey("flows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", postgresql.ENUM("DATASET", "FLOW", "PROJECT", name="flow_node_kind"), nullable=False),
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("medallion_datasets.id", ondelete="CASCADE"), nullable=True),
        sa.Column("is_ghost", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("ref_flow_id", sa.Integer(), sa.ForeignKey("flows.id"), nullable=True),
        sa.Column("ref_project_id", sa.Integer(), sa.ForeignKey("medallion_projects.id"), nullable=True),
        sa.Column("param_bindings", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"),
        sa.Column("x", sa.Float(), nullable=False, server_default="0"),
        sa.Column("y", sa.Float(), nullable=False, server_default="0"),
    )
    op.create_index("ix_flow_nodes_flow_id", "flow_nodes", ["flow_id"])
    op.create_index("ix_flow_nodes_dataset_id", "flow_nodes", ["dataset_id"])
    op.create_index("ix_flow_nodes_ref_flow_id", "flow_nodes", ["ref_flow_id"])

    # --- flow_edges ---
    op.create_table(
        "flow_edges",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("flow_id", sa.Integer(), sa.ForeignKey("flows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_node_id", sa.Integer(), sa.ForeignKey("flow_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("to_node_id", sa.Integer(), sa.ForeignKey("flow_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("condition", postgresql.ENUM("on_success", name="flow_edge_condition"), nullable=False, server_default="on_success"),
        sa.UniqueConstraint("flow_id", "from_node_id", "to_node_id", name="uq_flow_edges_flow_from_to"),
    )
    op.create_index("ix_flow_edges_flow_id", "flow_edges", ["flow_id"])

    # --- flow_params ---
    op.create_table(
        "flow_params",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("flow_id", sa.Integer(), sa.ForeignKey("flows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("type", postgresql.ENUM("string", "date", "int", "bool", "enum", name="flow_param_type"), nullable=False),
        sa.Column("default", sa.String(length=255), nullable=True),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("enum_values", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("is_secret_ref", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("flow_id", "name", name="uq_flow_params_flow_name"),
    )

    # --- medallion_datasets (+) ---
    op.add_column("medallion_datasets", sa.Column("layer_id", sa.Integer(), sa.ForeignKey("project_layers.id"), nullable=True))
    op.add_column("medallion_datasets", sa.Column("flow_id", sa.Integer(), sa.ForeignKey("flows.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_medallion_datasets_layer_id", "medallion_datasets", ["layer_id"])
    op.create_index("ix_medallion_datasets_flow_id", "medallion_datasets", ["flow_id"])

    # --- flow_runs ---
    op.create_table(
        "flow_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("flow_id", sa.Integer(), sa.ForeignKey("flows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("root_run_id", sa.Integer(), sa.ForeignKey("flow_runs.id"), nullable=True),
        sa.Column("parent_run_id", sa.Integer(), sa.ForeignKey("flow_runs.id"), nullable=True),
        sa.Column("environment", postgresql.ENUM(name="binding_environment", create_type=False), nullable=False),
        sa.Column("trigger", postgresql.ENUM("manual", "schedule", "watch", "parent", name="flow_run_trigger"), nullable=False),
        sa.Column("triggered_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("params_effective", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"),
        sa.Column("state", postgresql.ENUM("queued", "running", "success", "failed", "cancelled", name="flow_run_state"), nullable=False, server_default="queued"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_flow_runs_flow_id", "flow_runs", ["flow_id"])

    # --- flow_node_runs ---
    op.create_table(
        "flow_node_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("flow_run_id", sa.Integer(), sa.ForeignKey("flow_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("node_id", sa.Integer(), sa.ForeignKey("flow_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("state", postgresql.ENUM("pending", "running", "success", "failed", "skipped", "upstream_failed", name="flow_node_run_state"), nullable=False, server_default="pending"),
        sa.Column("medallion_run_id", sa.Integer(), sa.ForeignKey("medallion_runs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resolved_version_id", sa.Integer(), sa.ForeignKey("medallion_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_flow_node_runs_flow_run_id", "flow_node_runs", ["flow_run_id"])

    _backfill_legacy_projects(bind)


# --- backfill (indépendant de app.* — voir docstring du module) ---------------------------

_projects = sa.table("medallion_projects", sa.column("id"), sa.column("name"))
_bindings = sa.table(
    "project_environment_bindings", sa.column("id"), sa.column("project_id"), sa.column("is_home"),
    sa.column("warehouse_source_id"), sa.column("object_store_source_id"),
)
_sources = sa.table("data_sources", sa.column("id"), sa.column("type"), sa.column("name"))
# Colonnes ENUM explicitement typées (plutôt que sa.column() nu, qui lierait un littéral
# Python comme ::VARCHAR) : Postgres n'autorise pas l'opérateur '=' ni l'assignation entre un
# type enum et un character varying sans cast explicite — vu en pratique sur ce backfill.
_medallion_layer_t = postgresql.ENUM(name="medallion_layer", create_type=False)
_project_connection_kind_t = postgresql.ENUM(name="project_connection_kind", create_type=False)
_flow_scope_t = postgresql.ENUM(name="flow_scope", create_type=False)
_flow_node_kind_t = postgresql.ENUM(name="flow_node_kind", create_type=False)

_datasets = sa.table(
    "medallion_datasets", sa.column("id"), sa.column("project_id"), sa.column("layer", _medallion_layer_t),
    sa.column("source_id"), sa.column("name"), sa.column("layer_id"), sa.column("flow_id"),
)
_connections = sa.table(
    "project_connections", sa.column("id"), sa.column("project_id"), sa.column("alias"),
    sa.column("kind", _project_connection_kind_t), sa.column("data_source_id"),
)
_layers = sa.table(
    "project_layers", sa.column("id"), sa.column("project_id"), sa.column("name"),
    sa.column("role", _medallion_layer_t), sa.column("position"), sa.column("target_connection_id"),
    sa.column("target_schema"), sa.column("target_prefix"),
)
_flows = sa.table(
    "flows", sa.column("id"), sa.column("project_id"), sa.column("layer_id"),
    sa.column("scope", _flow_scope_t), sa.column("name"),
)
_flow_nodes = sa.table(
    "flow_nodes", sa.column("id"), sa.column("flow_id"), sa.column("kind", _flow_node_kind_t),
    sa.column("dataset_id"), sa.column("ref_flow_id"), sa.column("x"), sa.column("y"),
)
_flow_edges = sa.table("flow_edges", sa.column("id"), sa.column("flow_id"), sa.column("from_node_id"), sa.column("to_node_id"))

# source_id -> (kind, target_schema) pour bronze/warehouse — source du binding home ; tout
# source_id bronze hors warehouse/object_store reçoit sa propre connexion "extra".
_SOURCE_TYPE_TO_KIND = {"postgresql": "warehouse", "minio": "object_store", "oracle": "oracle", "mysql": "mysql"}
# Localisation physique RÉELLE d'aujourd'hui (dbt_project.py: +schema "silver"/"gold" ; bronze
# = table d'import mirrorée dans le schéma "imports", jamais un schéma "bronze" dédié) — PAS le
# gabarit dp_<projet>_<couche> proposé par défaut pour les couches créées à l'étape 2 : ici la
# règle est "cible = existant" (§5 étape 1), donc on recopie l'existant à l'identique.
_LAYER_TARGET_SCHEMA = {"bronze": "imports", "silver": "silver", "gold": "gold"}
_LAYER_POSITION = {"bronze": 0, "silver": 1, "gold": 2}
_LAYER_LABEL = {"bronze": "Bronze", "silver": "Silver", "gold": "Gold"}


def _slugify_alias(name: str, taken: set[str]) -> str:
    import re
    base = re.sub(r"[^A-Za-z0-9]+", "_", name.strip()).strip("_").upper() or "SOURCE"
    base = base[:50]
    candidate = base
    n = 2
    while candidate in taken:
        candidate = f"{base}_{n}"[:60]
        n += 1
    taken.add(candidate)
    return candidate


def _backfill_legacy_projects(bind) -> None:
    for project in bind.execute(sa.select(_projects.c.id, _projects.c.name)).fetchall():
        home = bind.execute(
            sa.select(_bindings.c.warehouse_source_id, _bindings.c.object_store_source_id)
            .where(_bindings.c.project_id == project.id, _bindings.c.is_home.is_(True))
        ).first()
        if home is None:
            # Pas de binding home : projet incomplet/orphelin, rien à backfiller (aucun tel
            # projet dans l'usage normal — home est posé à la création, cf. medallion.py).
            continue

        used_aliases: set[str] = set()
        warehouse_source = bind.execute(sa.select(_sources.c.type, _sources.c.name).where(_sources.c.id == home.warehouse_source_id)).first()
        object_store_source = bind.execute(sa.select(_sources.c.type, _sources.c.name).where(_sources.c.id == home.object_store_source_id)).first()

        warehouse_conn_id = bind.execute(
            sa.insert(_connections).values(
                project_id=project.id, alias="WAREHOUSE",
                kind=_SOURCE_TYPE_TO_KIND.get(warehouse_source.type, "warehouse"),
                data_source_id=home.warehouse_source_id,
            ).returning(_connections.c.id)
        ).scalar_one()
        used_aliases.add("WAREHOUSE")
        bind.execute(
            sa.insert(_connections).values(
                project_id=project.id, alias="OBJECT_STORE",
                kind=_SOURCE_TYPE_TO_KIND.get(object_store_source.type, "object_store"),
                data_source_id=home.object_store_source_id,
            )
        )
        used_aliases.add("OBJECT_STORE")

        # Une connexion par source_id bronze distinct du warehouse/object store déjà couverts.
        extra_source_ids = bind.execute(
            sa.select(_datasets.c.source_id).distinct()
            .where(
                _datasets.c.project_id == project.id, _datasets.c.layer == "bronze",
                _datasets.c.source_id.is_not(None),
                _datasets.c.source_id.not_in([home.warehouse_source_id, home.object_store_source_id]),
            )
        ).scalars().all()
        for source_id in extra_source_ids:
            source = bind.execute(sa.select(_sources.c.type, _sources.c.name).where(_sources.c.id == source_id)).first()
            if source is None:
                continue
            alias = _slugify_alias(source.name, used_aliases)
            bind.execute(
                sa.insert(_connections).values(
                    project_id=project.id, alias=alias,
                    kind=_SOURCE_TYPE_TO_KIND.get(source.type, "warehouse"), data_source_id=source_id,
                )
            )

        # 3 couches Bronze/Silver/Gold, cible = localisation physique réelle d'aujourd'hui,
        # toutes portées par la connexion WAREHOUSE (bronze y compris : "imports" est un
        # schéma du même Postgres warehouse, jamais S3 aujourd'hui).
        layer_id_by_role: dict[str, int] = {}
        for role in ("bronze", "silver", "gold"):
            layer_id_by_role[role] = bind.execute(
                sa.insert(_layers).values(
                    project_id=project.id, name=_LAYER_LABEL[role], role=role, position=_LAYER_POSITION[role],
                    target_connection_id=warehouse_conn_id, target_schema=_LAYER_TARGET_SCHEMA[role], target_prefix=None,
                ).returning(_layers.c.id)
            ).scalar_one()

        # Un canvas enfant par couche, contenant les datasets déjà existants de cette couche.
        child_flow_id_by_role: dict[str, int] = {}
        for role in ("bronze", "silver", "gold"):
            child_flow_id_by_role[role] = bind.execute(
                sa.insert(_flows).values(
                    project_id=project.id, layer_id=layer_id_by_role[role], scope="child", name=_LAYER_LABEL[role],
                ).returning(_flows.c.id)
            ).scalar_one()

            datasets = bind.execute(
                sa.select(_datasets.c.id).where(_datasets.c.project_id == project.id, _datasets.c.layer == role).order_by(_datasets.c.id)
            ).scalars().all()
            for index, dataset_id in enumerate(datasets):
                bind.execute(
                    sa.insert(_flow_nodes).values(
                        flow_id=child_flow_id_by_role[role], kind="DATASET", dataset_id=dataset_id, x=float(index * 220), y=0.0,
                    )
                )
            if datasets:
                bind.execute(
                    sa.update(_datasets).where(_datasets.c.id.in_(datasets))
                    .values(layer_id=layer_id_by_role[role], flow_id=child_flow_id_by_role[role])
                )

        # Un Master Flow par couche, qui référence le canvas enfant de cette même couche.
        layer_master_flow_id_by_role: dict[str, int] = {}
        for role in ("bronze", "silver", "gold"):
            layer_master_flow_id_by_role[role] = bind.execute(
                sa.insert(_flows).values(
                    project_id=project.id, layer_id=layer_id_by_role[role], scope="layer_master",
                    name=f"Master Flow — {_LAYER_LABEL[role]}",
                ).returning(_flows.c.id)
            ).scalar_one()
            bind.execute(
                sa.insert(_flow_nodes).values(
                    flow_id=layer_master_flow_id_by_role[role], kind="FLOW",
                    ref_flow_id=child_flow_id_by_role[role], x=0.0, y=0.0,
                )
            )

        # Un Master Flow projet : Bronze -> Silver -> Gold, référencant les 3 Master Flows de
        # couche (dans cet ordre).
        project_master_flow_id = bind.execute(
            sa.insert(_flows).values(project_id=project.id, layer_id=None, scope="project_master", name="Master Flow").returning(_flows.c.id)
        ).scalar_one()
        node_id_by_role: dict[str, int] = {}
        for index, role in enumerate(("bronze", "silver", "gold")):
            node_id_by_role[role] = bind.execute(
                sa.insert(_flow_nodes).values(
                    flow_id=project_master_flow_id, kind="FLOW",
                    ref_flow_id=layer_master_flow_id_by_role[role], x=float(index * 220), y=0.0,
                ).returning(_flow_nodes.c.id)
            ).scalar_one()
        bind.execute(sa.insert(_flow_edges).values(flow_id=project_master_flow_id, from_node_id=node_id_by_role["bronze"], to_node_id=node_id_by_role["silver"]))
        bind.execute(sa.insert(_flow_edges).values(flow_id=project_master_flow_id, from_node_id=node_id_by_role["silver"], to_node_id=node_id_by_role["gold"]))

        # orchestration_mode reste 'legacy' (server_default de la colonne, jamais modifié ici)
        # et has_pending_changes n'est jamais touché — rien d'observable ne change.


def downgrade() -> None:
    op.drop_index("ix_flow_node_runs_flow_run_id", table_name="flow_node_runs")
    op.drop_table("flow_node_runs")
    op.drop_table("flow_runs")

    op.drop_index("ix_medallion_datasets_flow_id", table_name="medallion_datasets")
    op.drop_index("ix_medallion_datasets_layer_id", table_name="medallion_datasets")
    op.drop_column("medallion_datasets", "flow_id")
    op.drop_column("medallion_datasets", "layer_id")

    op.drop_table("flow_params")

    op.drop_table("flow_edges")

    op.drop_table("flow_nodes")

    op.drop_index("uq_flows_one_layer_master_per_layer", table_name="flows")
    op.drop_index("uq_flows_one_project_master_per_project", table_name="flows")
    op.drop_table("flows")

    op.drop_table("project_layers")

    op.drop_table("project_connections")

    op.drop_column("medallion_projects", "orchestration_mode")
    op.drop_column("medallion_projects", "domain_id")

    op.drop_table("medallion_domains")

    op.execute("DROP TYPE medallion_orchestration_mode")
    op.execute("DROP TYPE flow_node_run_state")
    op.execute("DROP TYPE flow_run_state")
    op.execute("DROP TYPE flow_run_trigger")
    op.execute("DROP TYPE flow_param_type")
    op.execute("DROP TYPE flow_edge_condition")
    op.execute("DROP TYPE flow_node_kind")
    op.execute("DROP TYPE flow_scope")
    op.execute("DROP TYPE project_connection_kind")
