import logging

import yaml
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.flow import Flow, FlowEdge, FlowNode, FlowParam, FlowScope, LayerGroup, ProjectConnection, ProjectLayer
from app.models.medallion import MedallionDataset, MedallionProject, MedallionVersion
from app.models.project_environment_binding import ProjectEnvironmentBinding
from app.models.user import User
from app.services import flow_folders, layer_groups

logger = logging.getLogger("app.version_snapshot")

_SECRET_PLACEHOLDER = "<reinjecte depuis data_sources au redeploiement>"


def _strip_profile_secrets(profiles_yml_content: str) -> str:
    """profiles.yml as actually deployed has real host/user/password/dbname inline (see
    dbt_project._profiles_yml) — a snapshot must never persist that. Keeps the YAML shape
    intact (useful for diffing) but blanks the secret values; version_restore.py rebuilds
    the real file fresh from the project's current data_sources instead of reusing this."""
    data = yaml.safe_load(profiles_yml_content) or {}
    for profile in data.values():
        for output in (profile.get("outputs") or {}).values():
            for key in ("host", "user", "password", "dbname"):
                if key in output:
                    output[key] = _SECRET_PLACEHOLDER
    return yaml.safe_dump(data, sort_keys=False)


def _serialize_datasets(datasets: list[MedallionDataset]) -> list[dict]:
    by_id = {d.id: d for d in datasets}
    out = []
    for d in datasets:
        out.append({
            "name": d.name,
            "layer": d.layer.value,
            "source_id": d.source_id,
            "source_object": d.source_object,
            "load_mode": d.load_mode.value if d.load_mode else None,
            "incremental_key": d.incremental_key,
            "partition_by": d.partition_by,
            "bronze_location": d.bronze_location,
            "dbt_model_name": d.dbt_model_name,
            "materialization": d.materialization.value if d.materialization else None,
            "sql": d.sql,
            "transform_type": d.transform_type.value,
            "ml_objective": d.ml_objective.value,
            "python_code": d.python_code,
            "output_table": d.output_table,
            "upstream_dataset_ids": list(d.upstream_dataset_ids or []),
            # Lineage by stable key (name), not just id — so a restore can rebuild the
            # graph even if primary keys differ after reconciliation (see version_restore).
            "upstream_dataset_names": [by_id[uid].name for uid in (d.upstream_dataset_ids or []) if uid in by_id],
            "tests": d.tests or [],
            "description": d.description,
        })
    return out


def _serialize_layers_and_flows(db: Session, project: MedallionProject, datasets: list[MedallionDataset]) -> dict:
    """Module 21 étape 10 — même esprit que _serialize_datasets : tout par nom stable (jamais
    par id réel), pour que version_restore._reconcile_flows puisse rebâtir la structure même si
    les ids ont changé depuis la capture. Portée : project_master/layer_master/child uniquement
    (jamais scope=domain — un projet n'exporte pas le domaine qui le pilote)."""
    dataset_by_id = {d.id: d for d in datasets}

    layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position).all()
    connection_alias_by_id = {
        c.id: c.alias for c in db.query(ProjectConnection).filter(ProjectConnection.project_id == project.id).all()
    }
    layer_group_by_id = {g.id: g for g in db.query(LayerGroup).filter(LayerGroup.project_id == project.id).all()}
    layers_out = [
        {
            "name": layer.name, "role": layer.role.value, "position": layer.position,
            "connection_alias": connection_alias_by_id.get(layer.target_connection_id),
            "target_schema": layer.target_schema, "target_prefix": layer.target_prefix,
            # Extension M21 (groupes de couches) — nom stable, jamais id réel (même convention
            # que folder_path plus bas) ; None si la couche n'est dans aucun groupe.
            "group_name": layer_group_by_id[layer.group_id].name if layer.group_id in layer_group_by_id else None,
        }
        for layer in layers
    ]
    layer_name_by_id = {layer.id: layer.name for layer in layers}
    folders_out = flow_folders.serialize_folders(db, project.id, layer_name_by_id)
    groups_out = layer_groups.serialize_groups(db, project.id)

    flows = (
        db.query(Flow)
        .filter(Flow.project_id == project.id, Flow.scope.in_([FlowScope.project_master, FlowScope.layer_master, FlowScope.child]))
        .all()
    )
    flow_name_by_id = {flow.id: flow.name for flow in flows}

    flows_out, nodes_out, edges_out, params_out = [], [], [], []
    for flow in flows:
        flows_out.append({
            "name": flow.name, "scope": flow.scope.value, "description": flow.description,
            "position_json": flow.position_json, "layer_name": layer_name_by_id.get(flow.layer_id),
            "schedule": flow.schedule if flow.scope == FlowScope.project_master else None,
            # Extension M21 (sous-dossiers) — chemin complet (racine -> ... -> son propre
            # dossier inclus), None si à la racine ou pour tout flux non scope=child (jamais
            # renseigné pour eux, voir flow_folders.move_flow_to_folder).
            "folder_path": flow_folders.folder_path(db, flow.folder_id) or None,
        })

        nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id).order_by(FlowNode.id).all()
        node_index_by_id = {node.id: i for i, node in enumerate(nodes)}
        for i, node in enumerate(nodes):
            nodes_out.append({
                "flow_name": flow.name, "index_in_flow": i, "kind": node.kind.value,
                "dataset_name": dataset_by_id[node.dataset_id].name if node.dataset_id in dataset_by_id else None,
                "is_ghost": node.is_ghost, "ref_flow_name": flow_name_by_id.get(node.ref_flow_id),
                "param_bindings": node.param_bindings or {}, "x": node.x, "y": node.y,
            })

        for edge in db.query(FlowEdge).filter(FlowEdge.flow_id == flow.id).all():
            if edge.from_node_id not in node_index_by_id or edge.to_node_id not in node_index_by_id:
                continue
            edges_out.append({
                "flow_name": flow.name, "from_index": node_index_by_id[edge.from_node_id],
                "to_index": node_index_by_id[edge.to_node_id], "condition": edge.condition.value,
            })

        for param in db.query(FlowParam).filter(FlowParam.flow_id == flow.id).all():
            params_out.append({
                "flow_name": flow.name, "name": param.name, "type": param.type.value, "default": param.default,
                "required": param.required, "enum_values": param.enum_values, "is_secret_ref": param.is_secret_ref,
            })

    return {"layers": layers_out, "groups": groups_out, "folders": folders_out, "flows": flows_out, "nodes": nodes_out, "edges": edges_out, "params": params_out}


def capture(
    db: Session,
    project: MedallionProject,
    binding: ProjectEnvironmentBinding,
    datasets: list[MedallionDataset],
    dbt_files: dict[str, str],
    dag_content: str,
    dag_id: str,
    dag_file_path: str,
    user: User | None,
) -> MedallionVersion:
    """Snapshots the artifacts a successful build *already generated* — nothing is
    regenerated here. Best-effort by design: call sites must catch and log, never let a
    capture failure undo an already-successful deploy.

    Module 17 — `binding` is the ProjectEnvironmentBinding this build/restore/promotion just
    deployed to (home, or any other environment); its `active_version_id` is what gets
    updated, never `project.active_version_id` directly (that's a read/write SHIM onto the
    HOME binding specifically — correct only when `binding.is_home`, wrong for any other one).
    `dag_id`/`dag_content` passed in here are always the BASE, unsuffixed form (§2) — callers
    (medallion_deploy.build_project's own `dag_id_base`/`dag_content`) already guarantee this;
    this function has no way to tell a suffixed one apart, so it never re-derives anything."""
    snapshot_files = dict(dbt_files)
    if "profiles.yml" in snapshot_files:
        snapshot_files["profiles.yml"] = _strip_profile_secrets(snapshot_files["profiles.yml"])

    next_number = (
        db.query(func.max(MedallionVersion.version_number))
        .filter(MedallionVersion.project_id == project.id)
        .scalar()
        or 0
    ) + 1

    version = MedallionVersion(
        project_id=project.id,
        version_number=next_number,
        created_by_id=user.id if user else None,
        dbt_project_snapshot=snapshot_files,
        dag_snapshot=dag_content,
        datasets_snapshot=_serialize_datasets(datasets),
        flows_snapshot=_serialize_layers_and_flows(db, project, datasets),
        dag_id=dag_id,
        dag_file_path=dag_file_path,
        is_restore_of=None,
    )
    db.add(version)
    db.flush()
    binding.active_version_id = version.id
    db.commit()
    db.refresh(version)
    logger.info("captured version %s for project %s (binding %s, environment %s)", version.version_number, project.id, binding.id, binding.environment.value)
    return version
