import re
from collections import deque
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from sqlalchemy.orm import Session

from app.models.data_source import DataSource
from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowScope, ProjectLayer
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, OrchestrationMode, TransformType
from app.services import payload_structure

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
_env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), keep_trailing_newline=True)

DBT_BIN = "/home/airflow/dbt_venv/bin/dbt"


def _safe_identifier(name: str) -> str:
    ident = re.sub(r"\W", "_", name.strip().lower())
    if ident and ident[0].isdigit():
        ident = f"_{ident}"
    return ident or "dataset"


def conn_id_for_source(source_id: int) -> str:
    return f"dp_source_{source_id}"


def conn_id_for_project_role(project_id: int, role: str) -> str:
    """Module 17 — a project-level, environment-STABLE connection id for the project's own
    warehouse/object store. Unlike conn_id_for_source (keyed by a DataSource's own id, which
    differs between the dev and prod bindings), this is a pure function of (project_id, role):
    the same string whether the frozen DAG it's baked into gets deployed to dev or promoted to
    prod (§2's "connexions résolues au déploiement" — only the Airflow connection's VALUE
    changes per binding, never the KEY the rendered DAG references). Bronze sources don't need
    this: MedallionDataset.source_id is already project-level/environment-agnostic, so
    conn_id_for_source(dataset.source_id) is already stable across bindings as-is."""
    return f"dp_project_{project_id}_{role}"


def dag_id_for_project(project: MedallionProject) -> str:
    """The BASE, environment-agnostic dag_id — what render_dag() always embeds, and the only
    form ever captured into a MedallionVersion snapshot (§2: an instantané never contains a
    suffixed dag_id). The actually-deployed, environment-suffixed id is dag_id_for_environment,
    applied to a rendered/captured DAG's text only at deployment time (apply_environment_suffix)."""
    return f"medallion_{project.id}_{_safe_identifier(project.dbt_project_name)}"


def dag_id_for_environment(project: MedallionProject, environment: str) -> str:
    """Module 17 §2 — the dag_id actually registered in Airflow and used for the deployed
    file's name, resolved at deployment time, never baked into a captured snapshot."""
    return f"{dag_id_for_project(project)}__{environment}"


def apply_environment_suffix(dag_content: str, project: MedallionProject, environment: str) -> str:
    """The one deterministic, targeted substitution that turns a captured/rendered DAG's
    text (always carrying the BASE dag_id, §2) into what actually gets deposited for a given
    binding — never a re-render, so every other line of the "frozen" DAG stays byte-identical.
    Safe because render_dag() emits the DAG constructor's `dag_id=` argument in exactly one,
    fixed, quoted form; a target file that doesn't contain it (template shape changed, or this
    was already suffixed) fails loudly rather than silently deploying the wrong dag_id."""
    base = dag_id_for_project(project)
    old = f'dag_id="{base}",'
    new = f'dag_id="{dag_id_for_environment(project, environment)}",'
    if old not in dag_content:
        raise ValueError(f"apply_environment_suffix: base dag_id anchor {old!r} not found in DAG content for project {project.id}.")
    return dag_content.replace(old, new, 1)


def dbt_project_host_dir(project: MedallionProject, stack_proj_dir: str) -> str:
    """Path on the target server's filesystem, where we SFTP the dbt project to."""
    return f"{stack_proj_dir}/dbt/{project.dbt_project_name}"


def dbt_project_container_dir(project: MedallionProject) -> str:
    """Path inside the Airflow containers — dbt/ is always mounted at /opt/airflow/dbt,
    regardless of where it lives on the host. This is what dbt/BashOperator must use."""
    return f"/opt/airflow/dbt/{project.dbt_project_name}"


def _dataset_table_name(ds: MedallionDataset) -> str:
    if ds.layer == MedallionLayer.bronze:
        return ds.name
    if ds.transform_type == TransformType.python:
        return ds.output_table or ds.name
    return ds.dbt_model_name or ds.name


def render_dag(project: MedallionProject, datasets: list[MedallionDataset], object_store: DataSource, dbt_bin: str = DBT_BIN) -> str:
    bronze = [d for d in datasets if d.layer == MedallionLayer.bronze]
    gold = [d for d in datasets if d.layer == MedallionLayer.gold]
    ml_nodes = [d for d in gold if d.transform_type == TransformType.python]
    by_id = {d.id: d for d in datasets}

    bronze_ctx = [
        {
            "safe_name": _safe_identifier(b.name),
            "name": b.name,
            "source_conn_id": conn_id_for_source(b.source_id),
            "source_object": b.source_object,
            "load_mode": b.load_mode.value if b.load_mode else "full",
            "incremental_key": b.incremental_key,
        }
        for b in bronze
    ]

    ml_ctx = [
        {
            "safe_name": _safe_identifier(m.name),
            "output_table": _dataset_table_name(m),
            "input_schemas": {
                _dataset_table_name(by_id[uid]): by_id[uid].layer.value
                for uid in m.upstream_dataset_ids
                if uid in by_id
            },
            "python_code_repr": repr(m.python_code or ""),
        }
        for m in ml_nodes
    ]

    ctx = {
        "project": project,
        "dag_id": dag_id_for_project(project),
        "dbt_project_dir": dbt_project_container_dir(project),
        "dbt_bin": dbt_bin,
        # Module 17 — project-role-based, not source-id-based: stays the same string whether
        # this DAG (rendered once, at capture time) is later redeployed to a different binding
        # whose warehouse/object store is a completely different DataSource (see
        # conn_id_for_project_role's own docstring).
        "warehouse_conn_id": conn_id_for_project_role(project.id, "warehouse"),
        "object_store_conn_id": conn_id_for_project_role(project.id, "object_store"),
        "bronze_bucket": object_store.name and _default_bucket(object_store),
        "bronze_datasets": bronze_ctx,
        "ml_nodes": ml_ctx,
        # Literal, never-moving start_date (Module 3 correctif, décision D) — the project's
        # own creation date, baked into the .py at render time. Never datetime.now(): a
        # moving start_date makes the scheduler's notion of "missed intervals" moving too.
        "created_year": project.created_at.year,
        "created_month": project.created_at.month,
        "created_day": project.created_at.day,
    }

    template = _env.get_template("medallion/dag.py.j2")
    rendered = template.render(**ctx)

    compile(rendered, filename=f"{ctx['dag_id']}.py", mode="exec")
    return rendered


def _default_bucket(object_store: DataSource) -> str:
    # Same "bucket" option already exposed on the source form to scope test/introspect to
    # one bucket for least-privilege IAM (see connections.py) — reused here so a bucket the
    # user pre-created for that reason is also the one the pipeline archives bronze into,
    # instead of the platform silently assuming it can create its own "dataplateforme-bronze".
    return (object_store.options or {}).get("bucket") or "dataplateforme-bronze"


def render_dag_for_project(db: Session, project: MedallionProject, datasets: list[MedallionDataset], object_store: DataSource, dbt_bin: str = DBT_BIN) -> str:
    """Module 21 étape 4 — point d'entrée unique des 3 call sites qui rendaient `render_dag()`
    directement (medallion.py::preview_project, medallion_workspace.py::_render_airflow_dag_file,
    medallion_deploy.py::build_project). Dispatch volontairement HORS de `render_dag()` elle-même
    (jamais à l'intérieur) : `test_dag_byte_identical.py` construit son `project` de test sans
    le champ `orchestration_mode` — y toucher dans `render_dag()` casserait ce test par
    AttributeError, indépendamment de toute logique. `render_dag()` reste donc intouchée, à
    l'octet, pour tout projet `legacy` (l'écrasante majorité)."""
    if project.orchestration_mode == OrchestrationMode.flows:
        return render_dag_flows(db, project, datasets, object_store, dbt_bin)
    return render_dag(project, datasets, object_store, dbt_bin)


def _topological_order(node_ids: list[int], edges: list[tuple[int, int]]) -> list[int]:
    """Tri topologique (Kahn), stable (ties départagés par id croissant — déterministe pour des
    nœuds parallèles non reliés par une arête). `flow_graph.find_edge_cycle` empêche déjà tout
    cycle à l'écriture (add_edge/add_node) — un cycle ici serait un bug ailleurs, jamais un état
    qu'un utilisateur peut atteindre ; les nœuds restants sont alors simplement ajoutés triés par
    id plutôt que de planter le rendu du DAG."""
    indegree = {n: 0 for n in node_ids}
    adjacency: dict[int, list[int]] = {n: [] for n in node_ids}
    for frm, to in edges:
        if frm in adjacency and to in indegree:
            adjacency[frm].append(to)
            indegree[to] += 1
    queue = deque(sorted(n for n in node_ids if indegree[n] == 0))
    order: list[int] = []
    while queue:
        current = queue.popleft()
        order.append(current)
        for nxt in sorted(adjacency[current]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if len(order) != len(node_ids):
        order.extend(sorted(set(node_ids) - set(order)))
    return order


def _ordered_ref_flow_ids(db: Session, master_flow_id: int) -> list[int]:
    """Pour un Master Flow (projet ou couche) : l'ordre de dépendance de ses nœuds FLOW
    (ref_flow_id), résolu depuis les VRAIES arêtes du flux plutôt qu'une hypothèse Bronze/
    Silver/Gold figée — aujourd'hui toujours cet ordre car c'est ce que le backfill de l'Étape 1
    a câblé en arêtes réelles, mais ce code lit les arêtes, ne les présuppose pas (§6 du plan)."""
    nodes = db.query(FlowNode).filter(FlowNode.flow_id == master_flow_id, FlowNode.kind == FlowNodeKind.FLOW).all()
    if not nodes:
        return []
    edges = db.query(FlowEdge).filter(FlowEdge.flow_id == master_flow_id).all()
    node_ids = [n.id for n in nodes]
    pairs = [(e.from_node_id, e.to_node_id) for e in edges]
    order = _topological_order(node_ids, pairs)
    by_id = {n.id: n for n in nodes}
    return [by_id[nid].ref_flow_id for nid in order if by_id[nid].ref_flow_id is not None]


def _resolve_ref_edges(db: Session, parent_flow_id: int, safe_name_by_ref_id: dict[int, str]) -> list[tuple[str, str]]:
    """Réorg Erasmus déc. 2026 — arêtes réelles entre nœuds FLOW d'un Master Flow (couche ou
    projet), traduites en paires de noms-sûrs de TaskGroup pour `dag_flows.py.j2`. Remplace
    l'ancien chaînage séquentiel implicite (toutes les couches, puis tous les canvas d'une
    couche, dans UN seul ordre total) par le vrai graphe — nécessaire dès qu'un projet a deux
    couches de même rôle (branches parallèles, ex. BM Raw/PMM Raw) ou de vraies dépendances
    entre canvas d'une même couche (ex. les 7 canvas du Golden Record). Une arête dont une
    extrémité n'a pas de TaskGroup rendu (couche/canvas sans contenu réel, filtré plus haut)
    est omise plutôt que de produire un nom non défini côté Jinja."""
    nodes = db.query(FlowNode).filter(FlowNode.flow_id == parent_flow_id, FlowNode.kind == FlowNodeKind.FLOW).all()
    ref_by_node_id = {n.id: n.ref_flow_id for n in nodes}
    edges = db.query(FlowEdge).filter(FlowEdge.flow_id == parent_flow_id).all()
    pairs: list[tuple[str, str]] = []
    for e in edges:
        from_safe = safe_name_by_ref_id.get(ref_by_node_id.get(e.from_node_id))
        to_safe = safe_name_by_ref_id.get(ref_by_node_id.get(e.to_node_id))
        if from_safe and to_safe:
            pairs.append((from_safe, to_safe))
    return pairs


class _ResolvedCanvasGroup:
    """Un groupe couche+canvas résolu — le même regroupement que les deux `TaskGroup` imbriqués
    de `render_dag_flows` pour un dataset de ce groupe. Partagé par `flow_task_group_prefix_map`
    (encode layer/canvas en identifiants sûrs pour Airflow) et `flow_node_grouping_map` (couche/
    canvas humains, pour le point 5 — arbre et Gantt des runs) : une seule résolution, deux
    projections, pour qu'il soit structurellement impossible qu'elles divergent."""

    __slots__ = ("layer", "canvas_id", "canvas_name", "datasets")

    def __init__(self, layer: ProjectLayer, canvas_id: int, canvas_name: str, datasets: list[MedallionDataset]):
        self.layer = layer
        self.canvas_id = canvas_id
        self.canvas_name = canvas_name
        self.datasets = datasets


def _resolve_canvas_groups(db: Session, project: MedallionProject, datasets: list[MedallionDataset]) -> list[_ResolvedCanvasGroup]:
    """Résolution couche/canvas/orphelins EXACTEMENT identique à celle de `render_dag_flows`
    ci-dessous (même ordre de Master Flow, même rattachement d'un dataset orphelin au premier
    canvas résolu de son rôle, mêmes canvas bronze vides ignorés) — si `render_dag_flows` change
    cette résolution, cette fonction doit être mise à jour en miroir, sinon le statut par nœud
    (et l'arbre/Gantt du point 5) pointerait vers un canvas qui n'existe plus dans le DAG
    réellement déployé. `[]` pour tout projet legacy (l'appelant garde alors le comportement à
    plat)."""
    if project.orchestration_mode != OrchestrationMode.flows:
        return []

    datasets_by_flow_id: dict[int, list[MedallionDataset]] = {}
    for d in datasets:
        if d.flow_id is not None:
            datasets_by_flow_id.setdefault(d.flow_id, []).append(d)

    project_layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position, ProjectLayer.id).all()
    layers_by_id = {layer.id: layer for layer in project_layers}

    project_master = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.project_master).first()
    ordered_layer_master_ids = _ordered_ref_flow_ids(db, project_master.id) if project_master else []
    layer_masters = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.layer_master).all()
    layer_master_by_id = {f.id: f for f in layer_masters}
    seen_layer_ids = {layer_master_by_id[fid].layer_id for fid in ordered_layer_master_ids if fid in layer_master_by_id}
    for layer in project_layers:
        layer_master = next((f for f in layer_masters if f.layer_id == layer.id), None)
        if layer_master is not None and layer.id not in seen_layer_ids:
            ordered_layer_master_ids.append(layer_master.id)

    groups: list[_ResolvedCanvasGroup] = []
    for layer_master_id in ordered_layer_master_ids:
        layer_master = layer_master_by_id.get(layer_master_id)
        layer = layers_by_id.get(layer_master.layer_id) if layer_master else None
        if layer is None:
            continue
        role = layer.role

        ordered_canvas_ids = _ordered_ref_flow_ids(db, layer_master.id)
        canvases: list[tuple[int, str, list[MedallionDataset]]] = []
        for canvas_id in ordered_canvas_ids:
            canvas_datasets = [d for d in datasets_by_flow_id.get(canvas_id, []) if d.layer == role]
            if role == MedallionLayer.bronze and not canvas_datasets:
                continue  # même garde que render_dag_flows : pas de TaskGroup bronze vide
            canvas = db.get(Flow, canvas_id)
            canvases.append((canvas_id, canvas.name if canvas else f"#{canvas_id}", canvas_datasets))

        # Module 21 — réorg Erasmus (déc. 2026) : un dataset déjà rattaché à UNE AUTRE couche du
        # même rôle (ex. PMM Silver quand on résout BM Silver) n'est pas un orphelin de celle-ci
        # — sans ce filtre sur `layer_id`, deux couches de même rôle se volent mutuellement leurs
        # datasets (chacune les voit comme orphelins via le seul `d.layer == role`), les faisant
        # apparaître en double dans le DAG rendu. `layer_id is None` reste le cas réel d'orphelin
        # (dataset jamais affecté à un canvas) et continue de retomber sur canvases[0].
        all_canvas_dataset_ids = {d.id for _, _, ds in canvases for d in ds}
        orphans = [
            d for d in datasets
            if d.layer == role and d.id not in all_canvas_dataset_ids and (d.layer_id is None or d.layer_id == layer.id)
        ]
        if orphans and canvases:
            canvases[0][2].extend(orphans)
        elif orphans:
            canvases.append((0, _LAYER_LABEL_FALLBACK.get(role, role.value), orphans))

        for canvas_id, canvas_name, canvas_datasets in canvases:
            groups.append(_ResolvedCanvasGroup(layer, canvas_id, canvas_name, canvas_datasets))

    return groups


_LAYER_LABEL_FALLBACK = {MedallionLayer.bronze: "Bronze", MedallionLayer.silver: "Silver", MedallionLayer.gold: "Gold"}


def flow_task_group_prefix_map(db: Session, project: MedallionProject, datasets: list[MedallionDataset]) -> dict[int, str]:
    """Module 21 — correctif pré-recette, point 4 : pour un projet `orchestration_mode='flows'`,
    le task_id Airflow réel d'un dataset n'est plus le nom "plat" du mode legacy
    (`ingest_bronze_x`/`dbt_run_silver`/`dbt_run_gold`/`ml_x`) mais ce même nom imbriqué dans
    deux `TaskGroup` (couche puis canvas) — Airflow expose alors son task_id complet comme
    `"{layer_safe}.{canvas_safe}.{nom}"` (cf. dag_flows.py.j2 et la lecture de task_id dans
    `GET .../taskInstances`, voir medallion.py::get_run_node_status). Ce dict dataset_id ->
    "{layer_safe}.{canvas_safe}" est ce que `run_scope.py` préfixe à ses task_ids pour un tel
    projet ; `{}` pour tout projet legacy (l'appelant doit alors garder le nom plat)."""
    prefix_by_dataset: dict[int, str] = {}
    for group in _resolve_canvas_groups(db, project, datasets):
        role = group.layer.role
        layer_safe = f"layer_{_safe_identifier(role.value)}_{group.layer.id}"
        canvas_safe = (
            f"{_safe_identifier(role.value)}_{_safe_identifier(group.canvas_name)}_{group.canvas_id}"
            if group.canvas_id else f"{_safe_identifier(role.value)}_default"
        )
        full_prefix = f"{layer_safe}.{canvas_safe}"
        for d in group.datasets:
            prefix_by_dataset[d.id] = full_prefix
    return prefix_by_dataset


def flow_node_grouping_map(db: Session, project: MedallionProject, datasets: list[MedallionDataset]) -> dict[int, dict]:
    """Module 21 — correctif pré-recette, point 5 : regroupement couche/canvas humainement
    lisible d'un dataset, pour l'arbre et le Gantt des runs (RunsTab.jsx) — même résolution que
    `flow_task_group_prefix_map` ci-dessus (voir `_resolve_canvas_groups`), mais couche/canvas
    "id + nom" plutôt qu'identifiants sûrs pour Airflow. `{}` pour tout projet legacy (l'appelant
    retombe alors sur un affichage plat, sans arbre)."""
    grouping: dict[int, dict] = {}
    for group in _resolve_canvas_groups(db, project, datasets):
        for d in group.datasets:
            grouping[d.id] = {
                "layer_id": group.layer.id, "layer_name": group.layer.name, "layer_role": group.layer.role.value,
                "canvas_id": group.canvas_id or None, "canvas_name": group.canvas_name,
            }
    return grouping


def render_dag_flows(db: Session, project: MedallionProject, datasets: list[MedallionDataset], object_store: DataSource, dbt_bin: str = DBT_BIN) -> str:
    """Module 21 étape 4 — équivalent de `render_dag()` pour `orchestration_mode='flows'` :
    un `TaskGroup` par ProjectLayer, imbriquant un `TaskGroup` par canvas enfant, avec un seul
    `run_dbt` par canvas (`--select` explicite) plutôt qu'un par couche entière. Réutilise tous
    les helpers de ce module tels quels — aucun dupliqué.

    Réorganisation Erasmus / §0 — `01_unpacked_<x>`/`02_typed_<x>` d'un bronze payload-structuré
    ne sont jamais des `MedallionDataset` (`payload_structure.render_unpacked_typed_models` les
    écrit directement sous `models/silver/`) : sans ce qui suit, aucun canvas ne les sélectionne
    jamais en mode flows (`canvas_models` ne connaît que de vrais datasets), alors qu'en mode
    legacy le `--select silver` à plat de `dag.py.j2` les ramassait sans distinction. Résolu une
    fois ici (`structured_bronze_ids`), consommé par `_structuration_model_names` ci-dessous pour
    chaque canvas bronze."""
    structured = payload_structure.bulk_structured(db, datasets)
    structured_bronze_ids = {did for did, is_structured in structured.items() if is_structured}
    # Réorganisation Erasmus / §0 — un bronze dont le contrat a déjà été resauvegardé depuis ce
    # correctif a de vraies lignes silver 01_unpacked_<name>/02_typed_<name> (voir
    # update_dataset_structuration) : leur propre canvas silver les sélectionne déjà via
    # `dbt_models` plus bas — ne pas les réinjecter en double sous le canvas bronze.
    real_silver_names = {d.name for d in datasets if d.layer == MedallionLayer.silver}

    by_id = {d.id: d for d in datasets}
    datasets_by_flow_id: dict[int, list[MedallionDataset]] = {}
    for d in datasets:
        if d.flow_id is not None:
            datasets_by_flow_id.setdefault(d.flow_id, []).append(d)

    project_layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position, ProjectLayer.id).all()
    layers_by_id = {layer.id: layer for layer in project_layers}

    project_master = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.project_master).first()
    ordered_layer_master_ids = _ordered_ref_flow_ids(db, project_master.id) if project_master else []
    # Un Master Flow projet peut ne pas (encore) référencer toutes les couches du projet (une
    # couche ajoutée depuis l'Étape 2 sans jamais avoir été glissée dans le Master Flow projet,
    # par ex.) — ajoutées à la fin, dans l'ordre `position`, pour qu'aucune couche ne disparaisse
    # jamais silencieusement du DAG compilé.
    layer_masters = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.layer_master).all()
    layer_master_by_id = {f.id: f for f in layer_masters}
    seen_layer_ids = {layer_master_by_id[fid].layer_id for fid in ordered_layer_master_ids if fid in layer_master_by_id}
    for layer in project_layers:
        layer_master = next((f for f in layer_masters if f.layer_id == layer.id), None)
        if layer_master is not None and layer.id not in seen_layer_ids:
            ordered_layer_master_ids.append(layer_master.id)

    layers_ctx = []
    for layer_master_id in ordered_layer_master_ids:
        layer_master = layer_master_by_id.get(layer_master_id)
        layer = layers_by_id.get(layer_master.layer_id) if layer_master else None
        if layer is None:
            continue
        role = layer.role

        ordered_canvas_ids = _ordered_ref_flow_ids(db, layer_master.id)
        canvases_ctx = []
        canvas_safe_by_id: dict[int, str] = {}
        for canvas_id in ordered_canvas_ids:
            canvas_datasets = [d for d in datasets_by_flow_id.get(canvas_id, []) if d.layer == role]
            canvas = db.get(Flow, canvas_id)
            canvas_safe = f"{_safe_identifier(role.value)}_{_safe_identifier(canvas.name if canvas else str(canvas_id))}_{canvas_id}"

            if role == MedallionLayer.bronze:
                bronze_ctx = _bronze_ctx(canvas_datasets)
                if not bronze_ctx:
                    # Un canvas bronze sans aucun dataset bronze produirait un TaskGroup vide —
                    # Airflow n'a rien à y accrocher pour les dépendances `>>` entre TaskGroups ;
                    # l'omettre est sans perte, puisqu'il n'y a par construction aucune tâche à
                    # perdre (voir le fallback des datasets orphelins plus bas, qui garantit que
                    # cette liste n'est vide QUE si ce canvas n'a vraiment aucun dataset bronze).
                    continue
                canvas_safe_by_id[canvas_id] = canvas_safe
                canvases_ctx.append({
                    "safe_name": canvas_safe, "bronze_datasets": bronze_ctx, "dbt_models": [], "ml_nodes": [],
                    "structuration_models": _structuration_model_names(canvas_datasets, structured_bronze_ids, real_silver_names),
                })
            else:
                dbt_models = sorted({d.dbt_model_name for d in canvas_datasets if d.transform_type == TransformType.dbt and d.dbt_model_name})
                ml_ctx = _ml_ctx([d for d in canvas_datasets if d.transform_type == TransformType.python], by_id)
                canvas_safe_by_id[canvas_id] = canvas_safe
                canvases_ctx.append({"safe_name": canvas_safe, "bronze_datasets": [], "dbt_models": dbt_models, "ml_nodes": ml_ctx, "structuration_models": []})

        # Datasets orphelins (flow_id absent/invalide — tout dataset créé hors du flux
        # flow_crud.* depuis l'Étape 1, cf. dbt_project.py::_resolve_schema même logique) :
        # rattachés au premier canvas déjà résolu de cette couche plutôt que silencieusement
        # absents du DAG compilé.
        # Même correctif que _resolve_canvas_groups ci-dessus (réorg Erasmus déc. 2026) : un
        # dataset déjà affecté à UNE AUTRE couche du même rôle n'est pas orphelin de celle-ci.
        all_canvas_dataset_ids = {d.id for cid in ordered_canvas_ids for d in datasets_by_flow_id.get(cid, []) if d.layer == role}
        orphans = [
            d for d in datasets
            if d.layer == role and d.id not in all_canvas_dataset_ids and (d.layer_id is None or d.layer_id == layer.id)
        ]
        if orphans and canvases_ctx:
            target = canvases_ctx[0]
            if role == MedallionLayer.bronze:
                target["bronze_datasets"] += _bronze_ctx(orphans)
                target["structuration_models"] = sorted(set(target["structuration_models"]) | set(_structuration_model_names(orphans, structured_bronze_ids, real_silver_names)))
            else:
                target["dbt_models"] = sorted(set(target["dbt_models"]) | {d.dbt_model_name for d in orphans if d.transform_type == TransformType.dbt and d.dbt_model_name})
                target["ml_nodes"] += _ml_ctx([d for d in orphans if d.transform_type == TransformType.python], by_id)
        elif orphans and role != MedallionLayer.bronze:
            # Couche sans aucun canvas résolu encore (couche ajoutée à l'Étape 2 jamais câblée
            # dans un Master Flow) mais qui a déjà des datasets orphelins dessus — un seul canvas
            # de secours plutôt que de perdre ces datasets.
            canvases_ctx.append({
                "safe_name": f"{_safe_identifier(role.value)}_default",
                "bronze_datasets": [], "ml_nodes": _ml_ctx([d for d in orphans if d.transform_type == TransformType.python], by_id),
                "dbt_models": sorted({d.dbt_model_name for d in orphans if d.transform_type == TransformType.dbt and d.dbt_model_name}),
                "structuration_models": [],
            })
        elif orphans:
            canvases_ctx.append({
                "safe_name": f"{_safe_identifier(role.value)}_default", "bronze_datasets": _bronze_ctx(orphans), "dbt_models": [], "ml_nodes": [],
                "structuration_models": _structuration_model_names(orphans, structured_bronze_ids, real_silver_names),
            })

        if not canvases_ctx:
            continue
        # Réorg Erasmus déc. 2026 — arêtes réelles entre canvas de CETTE couche (ex. les 12
        # dépendances du Golden Record) ; vide pour toute couche sans arête intra-couche (ex.
        # BM/PMM Silver, "pas d'arête entre ces canvas" par construction) — alors chaque canvas
        # reste un TaskGroup indépendant, comme aujourd'hui.
        canvas_edges = _resolve_ref_edges(db, layer_master.id, canvas_safe_by_id)
        layers_ctx.append({
            "role": role.value, "layer_master_id": layer_master_id, "safe_name": f"layer_{_safe_identifier(role.value)}_{layer.id}",
            "canvases": canvases_ctx, "canvas_edges": canvas_edges,
        })

    bronze_layer = next((l for l in project_layers if l.role == MedallionLayer.bronze), None)
    # Réorg Erasmus déc. 2026 — chaînage couche-à-couche par les VRAIES arêtes du Master Flow
    # projet, plutôt que l'ancienne hypothèse d'une unique chaîne séquentielle couvrant toutes
    # les couches : un projet avec deux couches du même rôle (ex. BM Raw + PMM Raw) a des
    # branches parallèles qui ne se rejoignent qu'à Golden Record, et les forcer en une seule
    # chaîne crée une fausse dépendance (l'échec de l'une bloque l'autre, à tort). Une couche
    # couche racine (y compris bronze : son canvas peut porter un run_dbt de structuration,
    # §0, qui a besoin des seeds comme tout autre run_dbt) dépend directement de dbt_seed —
    # pas seulement « la première » d'une chaîne unique qui n'existe plus. Toute couche feuille
    # (aucune arête sortante) alimente dbt_test.
    layer_master_safe_by_id = {l["layer_master_id"]: l["safe_name"] for l in layers_ctx}
    layer_edges = _resolve_ref_edges(db, project_master.id, layer_master_safe_by_id) if project_master else []
    incoming_targets = {b for _, b in layer_edges}
    outgoing_sources = {a for a, _ in layer_edges}
    layer_roots = [l["safe_name"] for l in layers_ctx if l["safe_name"] not in incoming_targets]
    layer_leaves = [l["safe_name"] for l in layers_ctx if l["safe_name"] not in outgoing_sources]
    has_ml_nodes = any(c["ml_nodes"] for l in layers_ctx for c in l["canvases"])

    ctx = {
        "project": project,
        "dag_id": dag_id_for_project(project),
        "dbt_project_dir": dbt_project_container_dir(project),
        "dbt_bin": dbt_bin,
        "warehouse_conn_id": conn_id_for_project_role(project.id, "warehouse"),
        "object_store_conn_id": conn_id_for_project_role(project.id, "object_store"),
        "bronze_bucket": object_store.name and _default_bucket(object_store),
        # Module 21 étape 4 §9 — préfixe S3 réel de la couche bronze (ProjectLayer.target_prefix,
        # `None` par défaut → ingest_bronze.py.j2 retombe sur le littéral "bronze" d'aujourd'hui).
        "bronze_prefix": bronze_layer.target_prefix if bronze_layer else None,
        "layers": layers_ctx,
        "layer_edges": layer_edges,
        "layer_roots": layer_roots,
        "layer_leaves": layer_leaves,
        "has_ml_nodes": has_ml_nodes,
        "created_year": project.created_at.year,
        "created_month": project.created_at.month,
        "created_day": project.created_at.day,
    }

    template = _env.get_template("medallion/dag_flows.py.j2")
    rendered = template.render(**ctx)

    compile(rendered, filename=f"{ctx['dag_id']}.py", mode="exec")
    return rendered


def _structuration_model_names(bronze_datasets: list[MedallionDataset], structured_bronze_ids: set[int], real_silver_names: set[str]) -> list[str]:
    """Réorganisation Erasmus / §0 — les deux modèles dbt physiques qu'un bronze
    payload-structuré génère toujours (`payload_structure.render_unpacked_typed_models`),
    pour le canvas **bronze**, tant qu'ils n'ont pas (encore) de vraie ligne silver. Seule
    fonction qui nomme ces modèles pour le rendu du DAG — `run_scope._add_structuration_stages`
    les nomme séparément (même convention littérale) pour le statut par nœud, les deux ne
    pouvant pas diverger puisqu'ils dérivent tous les deux du même `bronze.name`.

    `real_silver_names` (Réorganisation Erasmus, suite) — depuis que `update_dataset_structuration`
    matérialise 01_unpacked_<name>/02_typed_<name> comme de vraies lignes `MedallionDataset`
    silver (upsert_dataset_internal), leur propre canvas silver les sélectionne déjà via
    `dbt_models` (résolution normale par canvas) : les réinjecter ici en plus les construirait
    deux fois. Un bronze dont les deux noms sont déjà réels est donc exclu ; un contrat pas
    encore resauvegardé depuis ce correctif (pas de ligne réelle) continue d'être injecté ici
    comme avant — transition additive, sans redéploiement forcé."""
    return sorted(
        name
        for d in bronze_datasets if d.id in structured_bronze_ids
        and not ({f"01_unpacked_{d.name}", f"02_typed_{d.name}"} <= real_silver_names)
        for name in (f"01_unpacked_{d.name}", f"02_typed_{d.name}")
    )


def _bronze_ctx(bronze_datasets: list[MedallionDataset]) -> list[dict]:
    return [
        {
            "safe_name": _safe_identifier(b.name),
            "name": b.name,
            "source_conn_id": conn_id_for_source(b.source_id),
            "source_object": b.source_object,
            "load_mode": b.load_mode.value if b.load_mode else "full",
            "incremental_key": b.incremental_key,
        }
        for b in bronze_datasets
    ]


def _ml_ctx(ml_datasets: list[MedallionDataset], by_id: dict[int, MedallionDataset]) -> list[dict]:
    return [
        {
            "safe_name": _safe_identifier(m.name),
            "output_table": _dataset_table_name(m),
            "input_schemas": {
                _dataset_table_name(by_id[uid]): by_id[uid].layer.value
                for uid in m.upstream_dataset_ids
                if uid in by_id
            },
            "python_code_repr": repr(m.python_code or ""),
        }
        for m in ml_datasets
    ]
