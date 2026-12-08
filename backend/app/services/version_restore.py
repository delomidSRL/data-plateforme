import posixpath

import yaml
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.security import decrypt_secret
from app.models.data_source import DataSource
from app.models.flow import (
    Flow,
    FlowEdge,
    FlowEdgeCondition,
    FlowNode,
    FlowNodeKind,
    FlowParam,
    FlowParamType,
    FlowScope,
    ProjectConnection,
    ProjectLayer,
)
from app.models.medallion import (
    LoadMode,
    Materialization,
    MedallionDataset,
    MedallionLayer,
    MedallionProject,
    MedallionVersion,
    MLObjective,
    ProjectStatus,
    TransformType,
)
from app.models.user import User
from app.services import dag_render, dbt_project, flow_folders, layer_groups, ssh, version_snapshot, workspace
from app.services.airflow_instances import DeployTarget
from app.services.medallion_deploy import _deploy_dag_via_ssh, _deploy_files_via_ssh, _resolve_endpoint, _upsert_connection

_DATASET_FIELDS = (
    "source_id", "source_object", "load_mode", "incremental_key", "partition_by", "bronze_location",
    "dbt_model_name", "materialization", "sql", "transform_type", "ml_objective", "python_code",
    "output_table", "tests", "description",
)


def _reconcile_datasets(db: Session, project: MedallionProject, datasets_snapshot: list[dict]) -> list[MedallionDataset]:
    """Aligns the live MedallionDataset rows onto datasets_snapshot, matched by `name`
    (the stable key, §3.3) — present on both sides is updated in place (id kept, so
    lineage and any downstream reference stay intact); present live-only is deleted;
    present snapshot-only is recreated. Lineage is then re-resolved by name, since ids
    may differ from when the snapshot was taken."""
    live = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id).all()
    live_by_name = {d.name: d for d in live}
    snapshot_by_name = {d["name"]: d for d in datasets_snapshot}

    for name, d in list(live_by_name.items()):
        if name not in snapshot_by_name:
            db.delete(d)
            del live_by_name[name]
    db.flush()

    for name, snap in snapshot_by_name.items():
        fields = dict(
            layer=MedallionLayer(snap["layer"]),
            name=snap["name"],
            source_id=snap["source_id"],
            source_object=snap["source_object"],
            load_mode=LoadMode(snap["load_mode"]) if snap["load_mode"] else None,
            incremental_key=snap["incremental_key"],
            partition_by=snap["partition_by"],
            bronze_location=snap["bronze_location"],
            dbt_model_name=snap["dbt_model_name"],
            materialization=Materialization(snap["materialization"]) if snap["materialization"] else None,
            sql=snap["sql"],
            transform_type=TransformType(snap["transform_type"]),
            ml_objective=MLObjective(snap["ml_objective"]),
            python_code=snap["python_code"],
            output_table=snap["output_table"],
            tests=snap["tests"] or [],
            description=snap["description"],
        )
        existing = live_by_name.get(name)
        if existing:
            for k, v in fields.items():
                setattr(existing, k, v)
        else:
            new_ds = MedallionDataset(project_id=project.id, upstream_dataset_ids=[], **fields)
            db.add(new_ds)
            db.flush()
            live_by_name[name] = new_ds

    # re-resolve lineage by name now that every row exists with its (possibly new) id
    for name, snap in snapshot_by_name.items():
        ds = live_by_name[name]
        upstream_names = snap.get("upstream_dataset_names") or []
        ds.upstream_dataset_ids = [live_by_name[n].id for n in upstream_names if n in live_by_name]

    db.flush()
    return list(live_by_name.values())


def _reconcile_flows(db: Session, project: MedallionProject, flows_snapshot: dict, live_datasets_by_name: dict[str, MedallionDataset]) -> None:
    """Module 21 étape 10 — même esprit que _reconcile_datasets : match par nom (id conservé
    pour une couche/un flux retrouvé, donc son historique FlowRun/FlowNodeRun au niveau run
    survit), couches/flux absents du snapshot supprimés, manquants recréés. Pour chaque flux
    retrouvé/créé, les nœuds/arêtes/paramètres sont intégralement remplacés (plus simple et plus
    fiable qu'un diff nœud-à-nœud) — compromis documenté : ça perd l'historique FlowNodeRun au
    niveau nœud d'un canvas dont la structure a changé (cascade ON DELETE sur node_id), jamais
    l'historique FlowRun lui-même tant que le flux est retrouvé par nom."""
    live_layers_by_name = {l.name: l for l in db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).all()}
    snapshot_layers = flows_snapshot.get("layers") or []
    snapshot_layer_names = {l["name"] for l in snapshot_layers}

    for name in list(live_layers_by_name):
        if name not in snapshot_layer_names:
            db.delete(live_layers_by_name.pop(name))
    db.flush()

    connections_by_alias = {c.alias: c for c in db.query(ProjectConnection).filter(ProjectConnection.project_id == project.id).all()}

    # Extension M21 (groupes de couches) — même principe de différence d'ensembles par nom que
    # les couches elles-mêmes (groupes absents du snapshot supprimés, jamais leurs couches
    # membres — voir layer_groups.delete_group), puis find-or-create pour le reste, résolu AVANT
    # la boucle des couches ci-dessous pour pouvoir y affecter group_id directement.
    live_groups_by_name = layer_groups.group_ids_by_project(db, project.id)
    snapshot_groups = flows_snapshot.get("groups") or []
    snapshot_group_names = {g["name"] for g in snapshot_groups}
    for name, group in list(live_groups_by_name.items()):
        if name not in snapshot_group_names:
            layer_groups.delete_group(db, group)
            del live_groups_by_name[name]
    group_id_by_name = layer_groups.resolve_or_create_groups(db, project.id, snapshot_groups)

    for snap in snapshot_layers:
        connection = connections_by_alias.get(snap.get("connection_alias")) if snap.get("connection_alias") else None
        group_id = group_id_by_name.get(snap.get("group_name")) if snap.get("group_name") else None
        existing = live_layers_by_name.get(snap["name"])
        if existing is not None:
            existing.role = MedallionLayer(snap["role"])
            existing.position = snap["position"]
            if connection is not None:
                existing.target_connection_id = connection.id
            existing.target_schema = snap.get("target_schema")
            existing.target_prefix = snap.get("target_prefix")
            existing.group_id = group_id
        elif connection is not None:
            # Une couche sans connexion résolue (alias renommé/supprimé depuis la capture) n'est
            # jamais recréée à l'aveugle — best-effort, comme le reste de cette reconciliation.
            new_layer = ProjectLayer(
                project_id=project.id, name=snap["name"], role=MedallionLayer(snap["role"]),
                position=snap["position"], target_connection_id=connection.id,
                target_schema=snap.get("target_schema"), target_prefix=snap.get("target_prefix"),
                group_id=group_id,
            )
            db.add(new_layer)
            db.flush()
            live_layers_by_name[snap["name"]] = new_layer

    # Extension M21 (sous-dossiers) — même principe que les couches/flux ci-dessus : différence
    # d'ensembles par (nom de couche, chemin complet) contre le snapshot, suppression des
    # dossiers vivants absents (le plus profond d'abord — parent_id n'a pas de ondelete=CASCADE,
    # voir FlowFolder), puis find-or-create (flow_folders.resolve_or_create_folders) pour le
    # reste. Les canvas eux-mêmes ne sont jamais supprimés par cette étape (seulement les
    # dossiers) — un canvas dont le dossier disparaît remonte, voir flow_folders.delete_folder,
    # mais ici la reconciliation des flux (ci-dessous) réassigne directement folder_id depuis le
    # snapshot, donc aucun appel à delete_folder n'est nécessaire.
    layer_name_by_id = {l.id: name for name, l in live_layers_by_name.items()}
    live_folders = flow_folders.folder_paths_by_project(db, project.id, layer_name_by_id)
    snapshot_folders = flows_snapshot.get("folders") or []
    snapshot_folder_keys = {
        (f.get("layer_name"), tuple((f.get("parent_path") or []) + [f["name"]])) for f in snapshot_folders
    }
    stale_folders = sorted(
        ((key, folder) for key, folder in live_folders.items() if key not in snapshot_folder_keys),
        key=lambda kv: -len(kv[0][1]),
    )
    for _, folder in stale_folders:
        db.delete(folder)
    db.flush()
    folder_id_by_path = flow_folders.resolve_or_create_folders(
        db, project.id, {name: l.id for name, l in live_layers_by_name.items()}, snapshot_folders,
    )

    live_flows_by_name = {
        f.name: f for f in db.query(Flow).filter(
            Flow.project_id == project.id, Flow.scope.in_([FlowScope.project_master, FlowScope.layer_master, FlowScope.child]),
        ).all()
    }
    snapshot_flows = flows_snapshot.get("flows") or []
    snapshot_flow_names = {f["name"] for f in snapshot_flows}

    for name in list(live_flows_by_name):
        if name not in snapshot_flow_names:
            db.delete(live_flows_by_name.pop(name))
    db.flush()

    for snap in snapshot_flows:
        layer = live_layers_by_name.get(snap["layer_name"]) if snap.get("layer_name") else None
        is_project_master = snap["scope"] == FlowScope.project_master.value
        # Extension M21 (sous-dossiers) — None si à la racine, chemin introuvable, ou pour tout
        # flux non scope=child (jamais renseigné pour eux côté capture) : best-effort, même
        # esprit que le reste de cette fonction (un alias/une couche introuvable ne bloque
        # jamais toute la restauration).
        folder_path = snap.get("folder_path")
        folder_id = folder_id_by_path.get((snap.get("layer_name"), tuple(folder_path))) if folder_path else None
        existing = live_flows_by_name.get(snap["name"])
        if existing is not None:
            existing.description = snap.get("description")
            existing.position_json = snap.get("position_json")
            existing.layer_id = layer.id if layer else None
            existing.folder_id = folder_id
            if is_project_master:
                existing.schedule = snap.get("schedule")
        else:
            new_flow = Flow(
                project_id=project.id, scope=FlowScope(snap["scope"]), name=snap["name"],
                description=snap.get("description"), position_json=snap.get("position_json"),
                layer_id=layer.id if layer else None, folder_id=folder_id,
                schedule=snap.get("schedule") if is_project_master else None,
            )
            db.add(new_flow)
            db.flush()
            live_flows_by_name[snap["name"]] = new_flow

    nodes_by_flow: dict[str, list[dict]] = {}
    for n in flows_snapshot.get("nodes") or []:
        nodes_by_flow.setdefault(n["flow_name"], []).append(n)
    edges_by_flow: dict[str, list[dict]] = {}
    for e in flows_snapshot.get("edges") or []:
        edges_by_flow.setdefault(e["flow_name"], []).append(e)
    params_by_flow: dict[str, list[dict]] = {}
    for p in flows_snapshot.get("params") or []:
        params_by_flow.setdefault(p["flow_name"], []).append(p)

    for flow_name, flow in live_flows_by_name.items():
        db.query(FlowEdge).filter(FlowEdge.flow_id == flow.id).delete(synchronize_session=False)
        db.query(FlowNode).filter(FlowNode.flow_id == flow.id).delete(synchronize_session=False)
        db.query(FlowParam).filter(FlowParam.flow_id == flow.id).delete(synchronize_session=False)
        db.flush()

        node_id_by_index: dict[int, int] = {}
        for n_snap in nodes_by_flow.get(flow_name, []):
            dataset = live_datasets_by_name.get(n_snap["dataset_name"]) if n_snap.get("dataset_name") else None
            ref_flow = live_flows_by_name.get(n_snap["ref_flow_name"]) if n_snap.get("ref_flow_name") else None
            new_node = FlowNode(
                flow_id=flow.id, kind=FlowNodeKind(n_snap["kind"]), dataset_id=dataset.id if dataset else None,
                is_ghost=n_snap.get("is_ghost", False), ref_flow_id=ref_flow.id if ref_flow else None,
                param_bindings=n_snap.get("param_bindings") or {}, x=n_snap.get("x", 0.0), y=n_snap.get("y", 0.0),
            )
            db.add(new_node)
            db.flush()
            node_id_by_index[n_snap["index_in_flow"]] = new_node.id

        for e_snap in edges_by_flow.get(flow_name, []):
            if e_snap["from_index"] not in node_id_by_index or e_snap["to_index"] not in node_id_by_index:
                continue
            db.add(FlowEdge(
                flow_id=flow.id, from_node_id=node_id_by_index[e_snap["from_index"]],
                to_node_id=node_id_by_index[e_snap["to_index"]], condition=FlowEdgeCondition(e_snap["condition"]),
            ))

        for p_snap in params_by_flow.get(flow_name, []):
            db.add(FlowParam(
                flow_id=flow.id, name=p_snap["name"], type=FlowParamType(p_snap["type"]), default=p_snap.get("default"),
                required=p_snap.get("required", False), enum_values=p_snap.get("enum_values"), is_secret_ref=p_snap.get("is_secret_ref", False),
            ))

    db.flush()


async def restore(
    db: Session,
    project: MedallionProject,
    target_version: MedallionVersion,
    warehouse: DataSource,
    object_store: DataSource,
    target: DeployTarget,
    user: User | None,
) -> MedallionVersion:
    """Redeploys `target_version`'s captured artifacts verbatim (never regenerated), then
    reconciles the live dataset definitions onto its datasets_snapshot, and records the
    restore itself as a new version. Never drops a warehouse table, never triggers a run —
    the data is rebuilt on the next run the engineer launches when ready (§4.3)."""
    base_url, admin_user, admin_password = target.airflow.base_url, target.airflow.username, target.airflow.password

    # 1. faithful redeploy — snapshot files verbatim, except profiles.yml, whose
    # credentials are never stored and are re-injected fresh from the project's *current*
    # data_sources (never from the snapshot, never from an old/possibly-rotated secret).
    wh_host, wh_port = _resolve_endpoint(db, warehouse, target)
    warehouse_dict = {
        "host": wh_host, "port": wh_port, "username": warehouse.username,
        "password": decrypt_secret(warehouse.secret_encrypted), "database_name": warehouse.database_name,
    }
    dbt_files = dict(target_version.dbt_project_snapshot)
    dbt_files["profiles.yml"] = yaml.safe_dump(dbt_project._profiles_yml(project, warehouse_dict), sort_keys=False)

    await run_in_threadpool(_deploy_files_via_ssh, target, target.dbt_dir, target.plugins_dir, dbt_files)

    async def _upsert(source: DataSource, conn_id: str):
        await _upsert_connection(db, base_url, admin_user, admin_password, source, target, conn_id)

    # Module 17 — restore redeploys a captured dag_snapshot VERBATIM (never re-rendered), so
    # its embedded warehouse/object-store conn_id could be either scheme depending on when
    # that version was captured: the pre-Module-17 id-based one (conn_id_for_source) or the
    # current project-role one (conn_id_for_project_role, stable across environments). Rather
    # than parse the snapshot text to tell which, register the current credentials under BOTH
    # — a small registration redundancy that guarantees a historical restore keeps working
    # either way (§0 "zéro régression" on real, already-deployed projects).
    await _upsert(warehouse, dag_render.conn_id_for_source(project.warehouse_source_id))
    await _upsert(object_store, dag_render.conn_id_for_source(project.object_store_source_id))
    await _upsert(warehouse, dag_render.conn_id_for_project_role(project.id, "warehouse"))
    await _upsert(object_store, dag_render.conn_id_for_project_role(project.id, "object_store"))

    bronze_source_ids = {
        d["source_id"] for d in target_version.datasets_snapshot
        if d["layer"] == "bronze" and d.get("source_id")
    }
    bronze_sources = db.query(DataSource).filter(DataSource.id.in_(bronze_source_ids)).all() if bronze_source_ids else []
    for source in bronze_sources:
        await _upsert(source, dag_render.conn_id_for_source(source.id))

    # Module 17 — restore stays scoped to the HOME binding (disclosed scope: a general
    # restore-any-binding isn't part of this module's promotion story). `dag_snapshot` is
    # always captured in BASE, unsuffixed form (§2); the environment suffix is applied here,
    # the same as a normal build, never baked into what MedallionVersion stores.
    home_binding = project.home_binding
    environment = home_binding.environment.value
    dag_id_base = dag_render.dag_id_for_project(project)
    dag_id = dag_render.dag_id_for_environment(project, environment)
    dag_content = dag_render.apply_environment_suffix(target_version.dag_snapshot, project, environment)
    dag_path = posixpath.join(target.dags_dir, f"{dag_id}.py")

    if home_binding.dag_file_path and home_binding.dag_file_path != dag_path:
        def _delete_stale_dag():
            try:
                with ssh.ssh_session(target.ssh_host, target.ssh_port, target.ssh_user, target.ssh_auth_method, target.ssh_secret) as client:
                    ssh.run_command(client, f"rm -f {home_binding.dag_file_path}")
            except Exception:
                pass
        await run_in_threadpool(_delete_stale_dag)

    await run_in_threadpool(_deploy_dag_via_ssh, target, dag_path, dag_content)

    # 2. reconcile the editable screen onto the restored definition (§0) — never touches
    # what was just deposited on Airflow.
    reconciled = _reconcile_datasets(db, project, target_version.datasets_snapshot)

    # Module 21 étape 10 — structure de flux (couches/flux/nœuds/arêtes/paramètres), absente de
    # toute version antérieure à cette étape (flows_snapshot nullable) : sautée proprement sur
    # une vieille version plutôt que de planter la restauration.
    if target_version.flows_snapshot is not None:
        _reconcile_flows(db, project, target_version.flows_snapshot, {d.name: d for d in reconciled})

    # Module 19 §5.4 — the workspace (Code tab) is replaced wholesale by this same snapshot,
    # bases realigned to match: a plain overwrite, not a merge (restoring is already the
    # explicit, user-confirmed act the caller's own impact preview warned about).
    workspace.replace_all(db, project, dict(target_version.dbt_project_snapshot), datasets=reconciled)

    home_binding.dag_id = dag_id
    home_binding.dag_file_path = dag_path
    home_binding.status = ProjectStatus.deployed
    project.has_pending_changes = False
    db.commit()

    # 3. trace: the restore is itself a new version, never lost — reuses the exact
    # artifacts just redeployed (already credential-free), no second capture logic. Captured
    # in BASE form, like every other capture (§2) — dag_id_base/target_version.dag_snapshot,
    # never the environment-suffixed dag_id/dag_content just deployed above.
    new_version = version_snapshot.capture(
        db, project, home_binding, reconciled, dict(target_version.dbt_project_snapshot), target_version.dag_snapshot,
        dag_id_base, dag_path, user,
    )
    new_version.is_restore_of = target_version.id
    db.commit()
    db.refresh(new_version)
    return new_version
