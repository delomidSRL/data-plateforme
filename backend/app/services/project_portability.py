import re

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.data_source import DataSource
from app.models.dbt_macro import DbtMacro
from app.models.dq_flag_registry import DqFlagRegistryEntry
from app.models.file_import import FileImport, FileImportStatus, FileImportWriteMode, ImportMode
from app.models.flow import Flow, FlowEdge, FlowNode, FlowParam, FlowScope, LayerGroup, ProjectConnection, ProjectLayer
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject
from app.models.payload_structuration import PayloadStructuration
from app.models.project_environment_binding import ProjectEnvironmentBinding
from app.schemas.project_portability import (
    ExportedBronzeHint,
    ExportedConnection,
    ExportedDataset,
    ExportedDqFlag,
    ExportedFlow,
    ExportedFlowEdge,
    ExportedFlowFolder,
    ExportedFlowNode,
    ExportedFlowParam,
    ExportedLayer,
    ExportedLayerGroup,
    ExportedMacro,
    ExportedStructuration,
    ProjectExportBundle,
    ProjectImportCommit,
)
from app.services import file_import as file_import_service, flow_folders, layer_groups, medallion_crud, payload_structure

# Platform built-ins (payload_structure.STRUCTURATION_MACROS) — written unconditionally into
# every project by dbt_project.generate_project_files, so they already exist on any deployment
# of this same platform codebase. Only a DbtMacro row BEYOND this set is something the target
# deployment doesn't already have and actually needs shipped in the bundle.
_BUILTIN_MACRO_NAMES = {
    "clean_string", "safe_cast", "cast_issue", "normalize_for_matching", "clean_vat",
    "clean_phone", "format_flag", "placeholder_name_flag", "garbage_flag", "date_range_flag",
    "unmapped_boolean_flag",
}

_LAYER_ORDER = {MedallionLayer.bronze: 0, MedallionLayer.silver: 1, MedallionLayer.gold: 2}


def build_export_bundle(db: Session, project: MedallionProject, dataset_ids: list[int] | None = None) -> ProjectExportBundle:
    """Flow-copy feature — `dataset_ids`, when given, restricts the bundle to exactly that
    subset (a manually-checked selection expanded with its upstream closure, see
    run_scope.selection_closure) instead of the whole project. Every reference below (local
    ids, upstream_local_ids, bronze_hints, the
    macro/dq-flag scan) already operates purely on whatever `datasets` turns out to be — no
    other change needed; `upstream_local_ids`' own `if u in local_id_by_real_id` guard already
    drops any edge pointing outside the subset."""
    query = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id)
    if dataset_ids is not None:
        query = query.filter(MedallionDataset.id.in_(dataset_ids))
    datasets = query.order_by(MedallionDataset.layer, MedallionDataset.id).all()
    local_id_by_real_id = {d.id: i + 1 for i, d in enumerate(datasets)}

    exported_datasets = [
        ExportedDataset(
            local_id=local_id_by_real_id[d.id], layer=d.layer, name=d.name, load_mode=d.load_mode,
            dbt_model_name=d.dbt_model_name, sql=d.sql, materialization=d.materialization,
            transform_type=d.transform_type, description=d.description,
            upstream_local_ids=[local_id_by_real_id[u] for u in d.upstream_dataset_ids if u in local_id_by_real_id],
        )
        for d in datasets
    ]

    bronze = [d for d in datasets if d.layer == MedallionLayer.bronze]
    structurations: list[ExportedStructuration] = []
    bronze_hints: list[ExportedBronzeHint] = []
    if bronze:
        rows = db.query(PayloadStructuration).filter(PayloadStructuration.dataset_id.in_([d.id for d in bronze])).all()
        by_dataset_id = {r.dataset_id: r for r in rows}
        for d in bronze:
            row = by_dataset_id.get(d.id)
            if row is not None:
                structurations.append(ExportedStructuration(dataset_local_id=local_id_by_real_id[d.id], column_mapping=row.column_mapping))

            # source_object is always "imports.<target_table>" (the real bronze mirror table —
            # see render_unpacked_typed_models's docstring on why dataset.name must equal it).
            target_table = d.source_object.split(".", 1)[1] if d.source_object and "." in d.source_object else d.name
            fi = (
                db.query(FileImport)
                .filter(FileImport.target_source_id == d.source_id, FileImport.target_table == target_table, FileImport.status == FileImportStatus.imported)
                .order_by(FileImport.id.desc())
                .first()
            )
            # Flow-copy feature — eligible for automatic data carry-over only in payload mode
            # (the only mode that reloads synchronously with no human mapping-validation step —
            # see _auto_copy_bronze_file_import); re-validated again at use, this is just
            # whether it's even worth trying.
            auto_transferable = fi is not None and fi.import_mode == ImportMode.payload and fi.archive_source_id is not None and bool(fi.archive_path)
            bronze_hints.append(ExportedBronzeHint(
                dataset_local_id=local_id_by_real_id[d.id], target_table=target_table,
                suggested_filename=fi.source_file_name if fi else None,
                source_file_import_id=fi.id if auto_transferable else None,
                auto_transferable=auto_transferable,
            ))

    sql_blob = "\n".join(d.sql for d in datasets if d.sql)
    macro_names = {m.name for m in db.query(DbtMacro.name).all()} - _BUILTIN_MACRO_NAMES
    referenced_macro_names = {name for name in macro_names if re.search(rf"\b{re.escape(name)}\s*\(", sql_blob)}
    macros = [
        ExportedMacro(name=m.name, description=m.description, definition=m.definition)
        for m in db.query(DbtMacro).filter(DbtMacro.name.in_(referenced_macro_names)).all()
    ] if referenced_macro_names else []

    flag_names = {f.flag_name for f in db.query(DqFlagRegistryEntry.flag_name).all()}
    referenced_flag_names = {name for name in flag_names if f"'{name}'" in sql_blob}
    dq_flags = [
        ExportedDqFlag(flag_name=f.flag_name, category=f.category.value, source_rule=f.source_rule, issue_type=f.issue_type)
        for f in db.query(DqFlagRegistryEntry).filter(DqFlagRegistryEntry.flag_name.in_(referenced_flag_names)).all()
    ] if referenced_flag_names else []

    connections, layers, layer_groups_out, flow_folders_out, flows, flow_nodes, flow_edges, flow_params = _export_layers_and_flows(
        db, project, local_id_by_real_id, is_subset=dataset_ids is not None,
    )

    return ProjectExportBundle(
        project_name=project.name, dbt_project_name=project.dbt_project_name,
        target=project.home_binding.target.value if project.home_binding else "dev",
        description=project.description, datasets=exported_datasets, structurations=structurations,
        macros=macros, dq_flags=dq_flags, bronze_hints=bronze_hints,
        connections=connections, layers=layers, layer_groups=layer_groups_out, flow_folders=flow_folders_out, flows=flows,
        flow_nodes=flow_nodes, flow_edges=flow_edges, flow_params=flow_params,
    )


def _export_layers_and_flows(db: Session, project: MedallionProject, local_id_by_real_id: dict[int, int], is_subset: bool):
    """Module 21 étape 10 — connexions/couches/flux du bundle. Export projet entier
    (`is_subset=False`) : tout est inclus. Export sous-ensemble (`is_subset=True` — voir
    build_export_bundle's own `dataset_ids`) : seulement les flux qui référencent au moins un
    dataset du sous-ensemble, et seulement les couches/connexions que CES flux référencent —
    pas tout le projet (§3 du plan). Un nœud DATASET dont le dataset n'est, lui, pas dans le
    sous-ensemble est omis (même esprit que le `upstream_local_ids` de ExportedDataset, déjà
    filtré de la même façon par build_export_bundle)."""
    connections = db.query(ProjectConnection).filter(ProjectConnection.project_id == project.id).all()
    connection_alias_by_id = {c.id: c.alias for c in connections}
    all_layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position).all()
    layer_name_by_id = {l.id: l.name for l in all_layers}
    all_groups = db.query(LayerGroup).filter(LayerGroup.project_id == project.id).all()
    group_name_by_id = {g.id: g.name for g in all_groups}
    all_flows = (
        db.query(Flow)
        .filter(Flow.project_id == project.id, Flow.scope.in_([FlowScope.project_master, FlowScope.layer_master, FlowScope.child]))
        .all()
    )
    flow_name_by_id = {f.id: f.name for f in all_flows}

    if is_subset:
        referencing_flow_ids = {
            n.flow_id for n in db.query(FlowNode).filter(FlowNode.dataset_id.in_(local_id_by_real_id.keys())).all()
        }
        flows = [f for f in all_flows if f.id in referencing_flow_ids]
        included_layer_ids = {f.layer_id for f in flows if f.layer_id}
        layers = [l for l in all_layers if l.id in included_layer_ids]
        included_connection_ids = {l.target_connection_id for l in layers}
        exported_connections_objs = [c for c in connections if c.id in included_connection_ids]
    else:
        flows, layers, exported_connections_objs = all_flows, all_layers, connections

    exported_connections = [ExportedConnection(alias=c.alias, kind=c.kind) for c in exported_connections_objs]
    exported_layers = [
        ExportedLayer(
            name=l.name, role=l.role, position=l.position, connection_alias=connection_alias_by_id.get(l.target_connection_id),
            target_schema=l.target_schema, target_prefix=l.target_prefix, group_name=group_name_by_id.get(l.group_id),
        )
        for l in layers
    ]
    # Extension M21 (groupes de couches) — même filtrage que les dossiers ci-dessous en export
    # sous-ensemble : un groupe n'est inclus que si au moins une couche déjà incluse en est membre.
    included_group_ids = {l.group_id for l in layers if l.group_id is not None}
    exported_groups = [
        ExportedLayerGroup(name=g.name, position=g.position) for g in all_groups if g.id in included_group_ids
    ]
    # Extension M21 (sous-dossiers) — même filtrage que les couches/connexions ci-dessus en
    # export sous-ensemble (is_subset) : flow_folders.serialize_folders retourne TOUS les
    # dossiers du projet, filtrés ici aux seules couches déjà incluses.
    included_layer_names = {l.name for l in layers}
    exported_folders = [
        ExportedFlowFolder(**f) for f in flow_folders.serialize_folders(db, project.id, layer_name_by_id)
        if f["layer_name"] in included_layer_names
    ]
    exported_flows = [
        ExportedFlow(
            name=f.name, scope=f.scope, description=f.description, position_json=f.position_json,
            layer_name=layer_name_by_id.get(f.layer_id), schedule=f.schedule if f.scope == FlowScope.project_master else None,
            folder_path=flow_folders.folder_path(db, f.folder_id) or None,
        )
        for f in flows
    ]

    flow_nodes_out, flow_edges_out, flow_params_out = [], [], []
    for f in flows:
        nodes = db.query(FlowNode).filter(FlowNode.flow_id == f.id).order_by(FlowNode.id).all()
        # node_index_by_id ne couvre QUE les nœuds réellement exportés (celui dont le dataset
        # est hors sous-ensemble est absent de flow_nodes_out) — une arête qui en touche un
        # doit être omise elle aussi (voir ci-dessous), jamais recréée avec un bout manquant.
        node_index_by_id: dict[int, int] = {}
        for i, n in enumerate(nodes):
            if n.dataset_id is not None and n.dataset_id not in local_id_by_real_id:
                continue
            flow_nodes_out.append(ExportedFlowNode(
                flow_name=f.name, index_in_flow=i, kind=n.kind,
                dataset_local_id=local_id_by_real_id.get(n.dataset_id) if n.dataset_id else None,
                is_ghost=n.is_ghost, ref_flow_name=flow_name_by_id.get(n.ref_flow_id),
                param_bindings=n.param_bindings or {}, x=n.x, y=n.y,
            ))
            node_index_by_id[n.id] = i
        for e in db.query(FlowEdge).filter(FlowEdge.flow_id == f.id).all():
            if e.from_node_id not in node_index_by_id or e.to_node_id not in node_index_by_id:
                continue
            flow_edges_out.append(ExportedFlowEdge(flow_name=f.name, from_index=node_index_by_id[e.from_node_id], to_index=node_index_by_id[e.to_node_id], condition=e.condition))
        for p in db.query(FlowParam).filter(FlowParam.flow_id == f.id).all():
            flow_params_out.append(ExportedFlowParam(
                flow_name=f.name, name=p.name, type=p.type, default=p.default,
                required=p.required, enum_values=p.enum_values, is_secret_ref=p.is_secret_ref,
            ))

    return exported_connections, exported_layers, exported_groups, exported_folders, exported_flows, flow_nodes_out, flow_edges_out, flow_params_out


def commit_import(db: Session, payload: ProjectImportCommit, create_project_fn, current_user, background_tasks) -> MedallionProject:
    """`create_project_fn` is routes.medallion.create_project itself, passed in by the caller
    (the route) to reuse its exact validation + home-binding + auto-scaffold logic rather than
    re-deriving it here — an import's project-creation step must be indistinguishable from the
    normal "Nouveau projet" flow."""
    from app.schemas.medallion import ProjectCreate

    bundle = payload.bundle
    warehouse = db.get(DataSource, payload.warehouse_source_id)
    if warehouse is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Entrepôt cible introuvable.")

    project = create_project_fn(
        ProjectCreate(
            name=payload.project_name, description=bundle.description,
            object_store_source_id=payload.object_store_source_id, warehouse_source_id=payload.warehouse_source_id,
            airflow_instance_id=payload.airflow_instance_id, superset_instance_id=payload.superset_instance_id,
            dbt_project_name=payload.dbt_project_name, target=bundle.target,
        ),
        background_tasks, db, current_user,
    )

    if bundle.layers:
        # Module 21 correctif pré-recette, point 1 — create_project_fn now also bootstraps a
        # default Bronze/Silver/Gold scaffold (flow_bootstrap.bootstrap_project) on every new
        # project, this one included. When the bundle carries its OWN connections/layers/flows
        # (any export taken after that point 1 shipped), that scaffold is just a placeholder
        # about to be superseded by the real thing below — cleared first so e.g. the bundle's
        # own "Bronze" layer/canvas doesn't collide with the bootstrap's identically-named one
        # (IntegrityError on project_layers' unique (project_id, name), or on flows' partial
        # unique index for project_master/layer_master). FlowNode deleted before Flow — a single
        # bulk DELETE on `flows` can't rely on ON DELETE CASCADE to clear OTHER flows' nodes
        # that reference one of the deleted rows via ref_flow_id (that FK has no ondelete: the
        # bootstrap's project_master/layer_master nodes reference its own layer_master/child,
        # all three being deleted in the same statement). Then layers, then connections — FK
        # order again (ProjectLayer.target_connection_id has no ondelete, so a connection still
        # targeted by a live layer can't be deleted first). A bundle with no layers at all (an
        # export taken before Module 21 étape 1) leaves the scaffold as-is — nothing in it would
        # be touched by _materialize_bundle_flows anyway (every one of its loops is bundle-driven).
        scaffold_flow_ids = [f.id for f in db.query(Flow.id).filter(Flow.project_id == project.id).all()]
        if scaffold_flow_ids:
            db.query(FlowNode).filter(FlowNode.flow_id.in_(scaffold_flow_ids)).delete(synchronize_session=False)
            db.query(FlowEdge).filter(FlowEdge.flow_id.in_(scaffold_flow_ids)).delete(synchronize_session=False)
            db.query(FlowParam).filter(FlowParam.flow_id.in_(scaffold_flow_ids)).delete(synchronize_session=False)
            db.query(Flow).filter(Flow.id.in_(scaffold_flow_ids)).delete(synchronize_session=False)
        db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).delete(synchronize_session=False)
        db.query(ProjectConnection).filter(ProjectConnection.project_id == project.id).delete(synchronize_session=False)
        db.flush()

    # Flow-copy feature — same physical-warehouse-collision risk a brand-new project is just
    # as exposed to as the "copy into an existing project" path (see
    # _check_cross_project_table_collisions): a fresh project's user-chosen warehouse can
    # still coincide with some OTHER, unrelated project's. Checked before anything is written.
    wanted = [(ds.layer, ds.name) for ds in bundle.datasets]
    _check_cross_project_table_collisions(db, project, payload.warehouse_source_id, wanted)

    _upsert_macros_and_flags(db, bundle)
    db.flush()
    local_to_real = _materialize_bundle_datasets(db, project, bundle, payload.warehouse_source_id, warehouse, current_user.id)
    _materialize_bundle_flows(db, project, bundle, local_to_real, payload.connection_mapping)

    db.commit()
    db.refresh(project)
    return project


def copy_flow_into_project(
    db: Session, bundle: ProjectExportBundle, project: MedallionProject, current_user_id: int,
    connection_mapping: dict[str, int] | None = None, target_layer_id: int | None = None,
) -> MedallionProject:
    """Flow-copy feature — the "copy into an EXISTING project" destination, sibling to
    commit_import (which always creates a brand-new project). `bundle` is produced by
    build_export_bundle(..., dataset_ids=...) on the SOURCE project and inserted into
    `project` as-is. All-or-nothing: both collision checks run BEFORE any dataset is created,
    so a blocked copy never partially applies.

    Module 21 étape 10 — `connection_mapping`/`target_layer_id` : voir FlowImportCommit's own
    docstring (the route's payload). `project` can be the SOURCE project itself — copying a
    child canvas to another layer of the same project (§5) goes through this exact function,
    `target_layer_id` is what makes that meaningful (every bundle.flows entry re-attaches to
    that one layer instead of resolving its own layer_name)."""
    warehouse_source_id = project.warehouse_source_id
    warehouse = db.get(DataSource, warehouse_source_id)
    wanted = [(ds.layer, ds.name) for ds in bundle.datasets]

    _check_name_collisions(
        db, project, wanted,
        layer_names=[l.name for l in bundle.layers], flow_names=[f.name for f in bundle.flows if f.scope == FlowScope.child],
    )
    _check_cross_project_table_collisions(db, project, warehouse_source_id, wanted)

    _upsert_macros_and_flags(db, bundle)
    db.flush()
    local_to_real = _materialize_bundle_datasets(db, project, bundle, warehouse_source_id, warehouse, current_user_id)
    _materialize_bundle_flows(db, project, bundle, local_to_real, connection_mapping or {}, target_layer_id=target_layer_id)

    db.commit()
    db.refresh(project)
    return project


def _materialize_bundle_flows(
    db: Session, project: MedallionProject, bundle: ProjectExportBundle,
    local_to_real: dict[int, int], connection_mapping: dict[str, int], target_layer_id: int | None = None,
) -> None:
    """Shared by commit_import and copy_flow_into_project. By the time this runs, both
    callers' own collision checks already guarantee no (project_id, name) clash on `layers`/
    `flows` scope=child — so every entry below is a genuine create, never a reuse-by-name
    lookup (unlike connections, see just below). Best-effort throughout, same spirit as
    version_restore._reconcile_flows: an alias/layer/flow that can't be resolved is simply
    skipped rather than raising, since the datasets themselves (the part that actually matters
    for a build to run) are already safely created by the time this is called."""
    existing_connections = {c.alias: c for c in db.query(ProjectConnection).filter(ProjectConnection.project_id == project.id).all()}
    connection_id_by_alias: dict[str, int] = {}
    for c in bundle.connections:
        existing = existing_connections.get(c.alias)
        if existing is not None:
            # Same alias already declared on the destination project (e.g. copying into a
            # project that already has this exact connection) — reused as-is, never asked
            # again (§4 "si l'alias existe déjà dans le projet cible, aucune question posée").
            connection_id_by_alias[c.alias] = existing.id
            continue
        data_source_id = connection_mapping.get(c.alias)
        if data_source_id is None:
            continue
        new_conn = ProjectConnection(project_id=project.id, alias=c.alias, kind=c.kind, data_source_id=data_source_id)
        db.add(new_conn)
        db.flush()
        connection_id_by_alias[c.alias] = new_conn.id

    # Extension M21 (groupes de couches) — resolve_or_create_groups (find-or-create) même esprit
    # que les dossiers plus bas : le cas normal ne trouve jamais rien à réutiliser, mais le cas
    # target_layer_id peut rencontrer un groupe homonyme déjà présent côté projet cible.
    group_id_by_name = layer_groups.resolve_or_create_groups(db, project.id, [g.model_dump() for g in bundle.layer_groups])

    layer_id_by_name: dict[str, int] = {}
    for l in bundle.layers:
        connection_id = connection_id_by_alias.get(l.connection_alias) if l.connection_alias else None
        if connection_id is None:
            continue
        new_layer = ProjectLayer(
            project_id=project.id, name=l.name, role=l.role, position=l.position,
            target_connection_id=connection_id, target_schema=l.target_schema, target_prefix=l.target_prefix,
            group_id=group_id_by_name.get(l.group_name) if l.group_name else None,
        )
        db.add(new_layer)
        db.flush()
        layer_id_by_name[l.name] = new_layer.id

    # Extension M21 (sous-dossiers) — resolve_or_create_folders (find-or-create) plutôt qu'une
    # création aveugle : le cas normal (bundle.layers toutes fraîches, garanti par
    # _check_name_collisions côté copy_flow_into_project) ne trouve jamais rien à réutiliser,
    # mais le cas target_layer_id (couche cible déjà existante, §5 "copier vers une autre
    # couche") peut réellement rencontrer un dossier homonyme déjà présent. Si target_layer_id
    # est forcé, TOUS les dossiers du bundle (quel que soit leur layer_name d'origine) doivent
    # se résoudre dans CETTE couche — même logique que la résolution de layer_id des flux
    # juste au-dessus.
    if target_layer_id is not None:
        folder_layer_id_by_name = {f.layer_name: target_layer_id for f in bundle.flow_folders}
    else:
        folder_layer_id_by_name = layer_id_by_name
    folder_id_by_path = flow_folders.resolve_or_create_folders(
        db, project.id, folder_layer_id_by_name, [f.model_dump() for f in bundle.flow_folders],
    )

    flow_id_by_name: dict[str, int] = {}
    for f in bundle.flows:
        is_project_master = f.scope == FlowScope.project_master
        layer_id = target_layer_id if target_layer_id is not None else layer_id_by_name.get(f.layer_name)
        folder_id = folder_id_by_path.get((f.layer_name, tuple(f.folder_path))) if f.folder_path else None
        new_flow = Flow(
            project_id=project.id, scope=f.scope, name=f.name, description=f.description, position_json=f.position_json,
            layer_id=layer_id, folder_id=folder_id, schedule=f.schedule if is_project_master else None,
        )
        db.add(new_flow)
        db.flush()
        flow_id_by_name[f.name] = new_flow.id

    nodes_by_flow: dict[str, list[ExportedFlowNode]] = {}
    for n in bundle.flow_nodes:
        nodes_by_flow.setdefault(n.flow_name, []).append(n)
    edges_by_flow: dict[str, list[ExportedFlowEdge]] = {}
    for e in bundle.flow_edges:
        edges_by_flow.setdefault(e.flow_name, []).append(e)
    params_by_flow: dict[str, list[ExportedFlowParam]] = {}
    for p in bundle.flow_params:
        params_by_flow.setdefault(p.flow_name, []).append(p)

    for flow_name, flow_id in flow_id_by_name.items():
        node_id_by_index: dict[int, int] = {}
        for n in nodes_by_flow.get(flow_name, []):
            dataset_id = local_to_real.get(n.dataset_local_id) if n.dataset_local_id is not None else None
            ref_flow_id = flow_id_by_name.get(n.ref_flow_name) if n.ref_flow_name else None
            new_node = FlowNode(
                flow_id=flow_id, kind=n.kind, dataset_id=dataset_id, is_ghost=n.is_ghost, ref_flow_id=ref_flow_id,
                param_bindings=n.param_bindings or {}, x=n.x, y=n.y,
            )
            db.add(new_node)
            db.flush()
            node_id_by_index[n.index_in_flow] = new_node.id

        for e in edges_by_flow.get(flow_name, []):
            if e.from_index not in node_id_by_index or e.to_index not in node_id_by_index:
                continue
            db.add(FlowEdge(flow_id=flow_id, from_node_id=node_id_by_index[e.from_index], to_node_id=node_id_by_index[e.to_index], condition=e.condition))

        for p in params_by_flow.get(flow_name, []):
            db.add(FlowParam(
                flow_id=flow_id, name=p.name, type=p.type, default=p.default,
                required=p.required, enum_values=p.enum_values, is_secret_ref=p.is_secret_ref,
            ))

    db.flush()


_REF_PATTERN = r"ref\(\s*(['\"]){name}\1\s*\)"
_SOURCE_BRONZE_PATTERN = r"source\(\s*(['\"])bronze\1\s*,\s*(['\"]){name}\2\s*\)"


def rename_bundle_dataset(bundle: ProjectExportBundle, layer: MedallionLayer, old_name: str, new_name: str) -> ProjectExportBundle:
    """Flow-copy feature — resolves a 409 collision (_check_name_collisions/
    _check_cross_project_table_collisions) in-place, before retrying the copy, instead of
    sending the user away to rename something by hand. Safe in a way an after-the-fact rename
    of an already-materialized bronze dataset is NOT (see medallion_crud's plain `update_dataset`
    — never touches the physical table, which is exactly the trap the French 409 message's own
    wording risks leading a bronze rename into): nothing has been created in the destination
    yet, every reference is still just text inside a bundle that hasn't been submitted.

    Propagates the rename to:
    - the dataset's own `name` (whichever entry in `bundle.datasets` matches `(layer,
      old_name)` — a no-op if none does, e.g. the user already fixed it);
    - for a bronze dataset, its `bronze_hints[].target_table` — recomputed from `new_name` the
      same way _auto_copy_bronze_file_import now derives it (ds.name, not original.name), so
      the destination table the automatic carry-over (or the manual-reimport fallback lookup)
      targets stays in lockstep with the rename;
    - every OTHER dataset's `sql` in the same bundle that references the old name through the
      dbt conventions this platform writes everywhere (dbt_test_renderer.py/payload_structure.py):
      `{{ source('bronze', '<name>') }}`, `{{ ref('<name>') }}`, and a structured bronze's own
      synthetic-stage refs `{{ ref('01_unpacked_<name>') }}` / `{{ ref('02_typed_<name>') }}`.
      Text-based, same technique already used for macro-reference detection in
      build_export_bundle — a name referenced some other way (a dbt variable, a macro) would
      be missed, same class of limitation already accepted there.

    A renamed name can still collide with something else — intentionally not re-validated
    here: the caller always retries the same commit path afterward, which re-runs both
    collision checks and raises a fresh, equally actionable 409 if so."""
    target = next((d for d in bundle.datasets if d.layer == layer and d.name == old_name), None)
    if target is None:
        return bundle

    # Replacement is a callable, not a template string, so `new_name` is inserted literally —
    # no backslash-escaping dance for `\1`-style backreferences (re.sub only special-cases
    # those in a plain string repl, never in a function one).
    escaped_old = re.escape(old_name)
    # Bronze is only ever referenced via source('bronze', ...) or its own synthetic stage
    # refs — NEVER a plain ref(<name>) (that's reserved for real dbt models, i.e. silver/gold).
    # Branching on `layer` here isn't optional: (layer, name) pairs are unique PER LAYER, not
    # globally, so a bronze and a silver dataset can legally share the same name string — if a
    # bronze rename also ran the plain-ref() substitution, it would wrongly rewrite an
    # unrelated silver/gold dataset's own self-reference just because the text matched.
    if layer == MedallionLayer.bronze:
        patterns = [
            (_SOURCE_BRONZE_PATTERN.format(name=escaped_old), lambda m: f"source({m.group(1)}bronze{m.group(1)}, {m.group(2)}{new_name}{m.group(2)})"),
            (_REF_PATTERN.format(name=f"01_unpacked_{escaped_old}"), lambda m: f"ref({m.group(1)}01_unpacked_{new_name}{m.group(1)})"),
            (_REF_PATTERN.format(name=f"02_typed_{escaped_old}"), lambda m: f"ref({m.group(1)}02_typed_{new_name}{m.group(1)})"),
        ]
    else:
        patterns = [(_REF_PATTERN.format(name=escaped_old), lambda m: f"ref({m.group(1)}{new_name}{m.group(1)})")]

    for d in bundle.datasets:
        if not d.sql:
            continue
        sql = d.sql
        for pattern, repl in patterns:
            sql = re.sub(pattern, repl, sql)
        d.sql = sql

    target.name = new_name
    if layer == MedallionLayer.bronze:
        hint = next((h for h in bundle.bronze_hints if h.dataset_local_id == target.local_id), None)
        if hint is not None:
            hint.target_table = file_import_service.derive_table_name(new_name)
    return bundle


def _check_name_collisions(
    db: Session, project: MedallionProject, wanted: list[tuple[MedallionLayer, str]],
    layer_names: list[str] | None = None, flow_names: list[str] | None = None,
) -> None:
    """Decision actée avec l'utilisateur — un (layer, name) déjà présent dans le projet CIBLE
    bloque la copie (pas de renommage automatique silencieux) : message listant chaque
    conflit pour que l'utilisateur renomme et réessaie. `detail` est structuré
    ({message, conflicts: [{kind, layer, name}]}) — même convention que medallion_workspace.py
    — pour que le frontend puisse proposer de renommer directement (voir rename_bundle_dataset
    pour kind="dataset" ; une couche/un flux, eux, se renomment en place côté frontend, aucune
    route serveur n'est nécessaire — pas de SQL où réécrire la référence, voir BundleConflictResolver.jsx)
    plutôt que d'afficher juste une phrase.

    Module 21 étape 10 — `layer_names`/`flow_names` (ProjectLayer.name / Flow.name scope=child)
    étendent la même politique, un seul 409 combiné plutôt qu'un par type pour que l'utilisateur
    voie tous les conflits d'un coup avant de réessayer."""
    conflicts: list[dict] = []

    if wanted:
        names = {n for _, n in wanted}
        existing = {
            (row.layer, row.name)
            for row in db.query(MedallionDataset.layer, MedallionDataset.name)
            .filter(MedallionDataset.project_id == project.id, MedallionDataset.name.in_(names))
            .all()
        }
        dataset_conflicts = sorted(((layer, name) for layer, name in existing if (layer, name) in set(wanted)), key=lambda c: (c[0].value, c[1]))
        conflicts += [{"kind": "dataset", "layer": layer.value, "name": name, "other_project": None} for layer, name in dataset_conflicts]

    if layer_names:
        existing_layers = {
            row.name for row in db.query(ProjectLayer.name).filter(ProjectLayer.project_id == project.id, ProjectLayer.name.in_(layer_names)).all()
        }
        conflicts += [{"kind": "layer", "layer": None, "name": name, "other_project": None} for name in sorted(existing_layers & set(layer_names))]

    if flow_names:
        existing_flows = {
            row.name for row in db.query(Flow.name).filter(Flow.project_id == project.id, Flow.name.in_(flow_names)).all()
        }
        conflicts += [{"kind": "flow", "layer": None, "name": name, "other_project": None} for name in sorted(existing_flows & set(flow_names))]

    if conflicts:
        labels = ", ".join(f"{c['kind']}:{c['layer']}/{c['name']}" if c["layer"] else f"{c['kind']}:{c['name']}" for c in conflicts)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": f"« {project.name} » a déjà un élément du même nom : {labels}. Renommez-le avant de réessayer.",
                "conflicts": conflicts,
            },
        )


def _check_cross_project_table_collisions(
    db: Session, project: MedallionProject, warehouse_source_id: int, wanted: list[tuple[MedallionLayer, str]],
) -> None:
    """Generalization of the same policy for a broader, silent-corruption risk: the physical
    bronze/silver/gold table a dataset materializes to is namespaced by warehouse
    (DataSource.database_name — see medallion_deploy.py's `schema=source.database_name`),
    never by project. If ANY OTHER project (different id) whose home binding points at the
    SAME warehouse already has a dataset with the same (layer, name), the two would silently
    write to/overwrite the same physical table the moment this one is created. Blocked exactly
    like _check_name_collisions, naming the conflicting project — same structured `detail`
    shape too."""
    if not wanted:
        return
    names = {n for _, n in wanted}
    rows = (
        db.query(MedallionDataset.layer, MedallionDataset.name, MedallionProject.name)
        .join(MedallionProject, MedallionDataset.project_id == MedallionProject.id)
        .join(ProjectEnvironmentBinding, ProjectEnvironmentBinding.project_id == MedallionProject.id)
        .filter(
            ProjectEnvironmentBinding.is_home.is_(True),
            ProjectEnvironmentBinding.warehouse_source_id == warehouse_source_id,
            MedallionProject.id != project.id,
            MedallionDataset.name.in_(names),
        )
        .all()
    )
    conflicts = sorted(
        ((layer, name, other_name) for layer, name, other_name in rows if (layer, name) in set(wanted)),
        key=lambda c: (c[0].value, c[1]),
    )
    if conflicts:
        labels = ", ".join(f"{layer.value}/{name} (projet « {other_name} »)" for layer, name, other_name in conflicts)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": f"Ce projet partage l'entrepôt physique d'un autre projet qui a déjà ces tables : {labels}. Renommez le dataset concerné ou changez d'entrepôt pour l'un des deux projets.",
                "conflicts": [{"kind": "dataset", "layer": layer.value, "name": name, "other_project": other_name} for layer, name, other_name in conflicts],
            },
        )


def _upsert_macros_and_flags(db: Session, bundle: ProjectExportBundle) -> None:
    """Shared by commit_import and copy_flow_into_project — upserts every custom dbt macro /
    DQ flag registry entry the bundle references, by name."""
    for m in bundle.macros:
        existing = db.query(DbtMacro).filter(DbtMacro.name == m.name).first()
        if existing is None:
            db.add(DbtMacro(name=m.name, description=m.description, definition=m.definition))
        else:
            existing.description = m.description
            existing.definition = m.definition

    for f in bundle.dq_flags:
        existing = db.query(DqFlagRegistryEntry).filter(DqFlagRegistryEntry.flag_name == f.flag_name).first()
        if existing is None:
            db.add(DqFlagRegistryEntry(flag_name=f.flag_name, category=f.category, source_rule=f.source_rule, issue_type=f.issue_type))
        else:
            existing.category = f.category
            existing.source_rule = f.source_rule
            existing.issue_type = f.issue_type


def _auto_copy_bronze_file_import(
    db: Session, hint: ExportedBronzeHint, warehouse: DataSource, current_user_id: int, dataset_name: str,
) -> FileImport | None:
    """Flow-copy feature — removes the manual "re-import the source file in the target
    project" step for the common case: the bundle was built on THIS SAME deployment (see
    build_export_bundle) and the bronze entity's last import is still archived in payload mode
    (the only mode that reloads synchronously, with no human mapping-validation step — typed
    mode is never auto-replayed here, it still needs a person to confirm the inferred column
    mapping). Fetches the original's archived bytes and replays the import against the
    DESTINATION warehouse, always as write_mode="create" (a brand-new table on that warehouse,
    whatever write mode the original itself ended up using). `dataset_name` — the bundle's
    CURRENT name for this dataset (`ds.name`, not `original.name`): identical to the original
    in the common case (derive_table_name is idempotent on an already-normalized name — see
    its own docstring), but if the collision-resolution rename step (rename_bundle_dataset)
    renamed this bronze dataset, the new FileImport's target_table must follow that rename too
    — it's recomputed from `dataset_name` here the same way hint.target_table was.

    Returns None when the automatic path simply doesn't apply (no hint, bundle came from a
    different deployment, original import no longer eligible) — the caller falls back to the
    historical precondition. Once an attempt is actually made (hint says it should be
    possible) and it fails, raises an HTTPException explaining why instead of silently falling
    back to a generic "please import manually" message with no context."""
    if hint.source_file_import_id is None:
        return None
    original = db.get(FileImport, hint.source_file_import_id)
    if original is None or original.status != FileImportStatus.imported or original.import_mode != ImportMode.payload:
        return None
    archive_source = db.get(DataSource, original.archive_source_id) if original.archive_source_id else None
    if archive_source is None or not original.archive_path:
        return None

    try:
        file_bytes = file_import_service.fetch_archived(archive_source, original.archive_path)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Copie automatique du fichier source de '{hint.target_table}' impossible (archive injoignable : {exc}) — réimportez-le manuellement.",
        ) from exc

    try:
        return file_import_service.create_import_from_bytes(
            db, current_user_id, file_bytes, original.source_file_name,
            original.format.value, original.format_options or {}, warehouse, archive_source,
            dataset_name, ImportMode.payload, FileImportWriteMode.create, original.source_location or {},
        )
    except file_import_service.FileImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Copie automatique du fichier source de '{hint.target_table}' impossible ({exc}) — réimportez-le manuellement.",
        ) from exc


def _materialize_bundle_datasets(
    db: Session, project: MedallionProject, bundle: ProjectExportBundle, warehouse_source_id: int, warehouse: DataSource, current_user_id: int,
) -> dict[int, int]:
    """Shared by commit_import and copy_flow_into_project — the layer-ordered dataset-creation
    loop (bronze FileImport precondition, structuration materialization, upstream_local_ids
    remapping), identical whether the destination project is brand-new or pre-existing.
    Returns the local_id -> real-id map, in case a future caller needs it."""
    hints_by_local_id = {h.dataset_local_id: h for h in bundle.bronze_hints}
    structurations_by_local_id = {s.dataset_local_id: s for s in bundle.structurations}
    local_to_real: dict[int, int] = {}

    for ds in sorted(bundle.datasets, key=lambda d: _LAYER_ORDER[d.layer]):
        if ds.layer == MedallionLayer.bronze:
            hint = hints_by_local_id.get(ds.local_id)
            if hint is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Dataset bronze '{ds.name}' sans indication de fichier source dans le bundle.")
            fi = _auto_copy_bronze_file_import(db, hint, warehouse, current_user_id, ds.name)
            if fi is None:
                fi = (
                    db.query(FileImport)
                    .filter(FileImport.target_source_id == warehouse_source_id, FileImport.target_table == hint.target_table, FileImport.status == FileImportStatus.imported)
                    .order_by(FileImport.id.desc())
                    .first()
                )
            if fi is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Importez d'abord le fichier source pour '{hint.target_table}' (onglet Imports de fichiers) avant de terminer la copie.",
                )
            dataset = medallion_crud.create_dataset_internal(db, project, _dataset_payload(ds, source_id=warehouse_source_id, source_object=f"{fi.target_schema}.{fi.target_table}"), attach_to_canvas=False)
            db.flush()
            local_to_real[ds.local_id] = dataset.id

            structuration = structurations_by_local_id.get(ds.local_id)
            if structuration is not None:
                column_mapping = structuration.column_mapping
                payload_structure.validate_column_mapping(column_mapping)
                payload_structure.render_unpacked_typed_models(column_mapping, dataset.name)
                payload_structure.materialize_unpacked_typed_sync(warehouse, column_mapping, dataset.name)
                db.add(PayloadStructuration(dataset_id=dataset.id, column_mapping=column_mapping, contract_hash=payload_structure.canonical_contract(column_mapping)))
        else:
            upstream_ids = [local_to_real[u] for u in ds.upstream_local_ids if u in local_to_real]
            dataset = medallion_crud.create_dataset_internal(db, project, _dataset_payload(ds, upstream_dataset_ids=upstream_ids), attach_to_canvas=False)
            db.flush()
            local_to_real[ds.local_id] = dataset.id

    return local_to_real


def _dataset_payload(ds: ExportedDataset, **overrides):
    from app.schemas.medallion import DatasetCreate

    fields = dict(
        layer=ds.layer, name=ds.name, load_mode=ds.load_mode, dbt_model_name=ds.dbt_model_name,
        sql=ds.sql, materialization=ds.materialization, transform_type=ds.transform_type,
        description=ds.description, upstream_dataset_ids=[],
    )
    fields.update(overrides)
    return DatasetCreate(**fields)
