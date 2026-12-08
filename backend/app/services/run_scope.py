"""Bouton RUN par nœud — résout un clic sur un nœud du canvas en (a) le `conf` du dagRun
Airflow qui borne l'exécution à "ce nœud et tout ce qui est en amont", et (b) une carte
nœud -> task_id Airflow (+ nœud -> nom de modèle dbt, pour les nœuds qui partagent une tâche
Airflow — voir ci-dessous) pour que le canvas puisse suivre le statut de chaque nœud après le
déclenchement. Côté exécution (voir dag.py.j2 / dbt_run.py.j2 / ingest_bronze.py.j2/
ml_transform.py.j2) : un `conf` vide/absent (run complet existant) ne change rien au
comportement d'aujourd'hui — ce module est la seule source de vérité qui le remplit.
"""
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.models.flow import Flow, FlowFolder, FlowNode, FlowNodeKind, FlowScope
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, TransformType
from app.services import payload_structure
from app.services.dag_render import _dataset_table_name, _safe_identifier, flow_task_group_prefix_map

STAGE_PREFIX = {"unpacked": "01_unpacked", "typed": "02_typed"}


@dataclass
class RunScope:
    target_key: str
    target_layer: str
    target_node_names: list[str]
    silver_models: list[str]
    gold_models: list[str]
    node_task_map: dict[str, str]
    # Only for nodes whose task_id is dbt_run_silver/dbt_run_gold (bronze/ML nodes have their
    # own exact Airflow task already, no model name needed) — lets the node-status endpoint
    # resolve a precise per-model state from dbt's own incremental progress/run_results
    # instead of the shared task's one coarse state (see dbt_run.py.j2's progress_file).
    node_model_map: dict[str, str] = field(default_factory=dict)

    def conf(self) -> dict:
        return {
            "target_layer": self.target_layer,
            "target_node_names": self.target_node_names,
            "silver_models": self.silver_models,
            "gold_models": self.gold_models,
        }


def _upstream_closure(by_id: dict[int, MedallionDataset], start_id: int) -> list[MedallionDataset]:
    visited: set[int] = set()
    stack = [start_id]
    while stack:
        did = stack.pop()
        if did in visited:
            continue
        visited.add(did)
        ds = by_id.get(did)
        if ds:
            stack.extend(ds.upstream_dataset_ids or [])
    return [by_id[i] for i in visited if i in by_id]


def _add_dataset_to_maps(
    d: MedallionDataset, node_task_map: dict[str, str], node_model_map: dict[str, str],
    task_prefixes: dict[int, str] | None = None,
) -> None:
    """Module 21 — correctif pré-recette, point 4 : `task_prefixes` (depuis
    `dag_render.flow_task_group_prefix_map`, `{}` pour tout projet legacy) donne, pour un projet
    `orchestration_mode='flows'`, le `"{layer_safe}.{canvas_safe}"` dans lequel le task Airflow
    de CE dataset est imbriqué — absent (legacy, ou dataset non résolu dans un canvas) : nom
    plat identique à avant. Le nom lui-même change aussi pour silver/gold non-ML : un seul
    `run_dbt` par canvas (dag_flows.py.j2), jamais `dbt_run_silver`/`dbt_run_gold` qui n'existe
    que dans un DAG legacy (une tâche par couche ENTIÈRE, pas par canvas)."""
    prefix = (task_prefixes or {}).get(d.id)
    head = f"{prefix}." if prefix else ""
    if d.layer == MedallionLayer.bronze:
        node_task_map[str(d.id)] = f"{head}ingest_bronze_{_safe_identifier(d.name)}"
    elif d.layer == MedallionLayer.gold and d.transform_type == TransformType.python:
        node_task_map[str(d.id)] = f"{head}ml_{_safe_identifier(d.name)}"
    elif d.layer == MedallionLayer.silver:
        node_task_map[str(d.id)] = f"{head}run_dbt" if prefix else "dbt_run_silver"
        node_model_map[str(d.id)] = _dataset_table_name(d)
    else:
        node_task_map[str(d.id)] = f"{head}run_dbt" if prefix else "dbt_run_gold"
        node_model_map[str(d.id)] = _dataset_table_name(d)


def _add_structuration_stages(
    bronze: MedallionDataset, stages: list[str],
    silver_models: set[str], node_task_map: dict[str, str], node_model_map: dict[str, str],
    task_prefixes: dict[int, str] | None = None,
) -> None:
    """Réorganisation Erasmus / §0 — pour un projet `orchestration_mode='flows'`, le task_id
    réel de `01_unpacked_<x>`/`02_typed_<x>` n'est plus `dbt_run_silver` (qui n'existe pas dans
    ce DAG) mais le `run_dbt` que `render_dag_flows` ajoute DANS le TaskGroup du canvas BRONZE
    qui porte `bronze` lui-même (dag_flows.py.j2) — le même préfixe que celui déjà résolu pour
    ce dataset bronze par `flow_task_group_prefix_map` (jamais un second calcul séparé, pour
    qu'il soit structurellement impossible que les deux divergent). `task_prefixes` absent/{}` —
    legacy, ou bronze non résolu dans un canvas — : nom plat `dbt_run_silver` inchangé."""
    group_prefix = (task_prefixes or {}).get(bronze.id)
    for s in stages:
        prefix = STAGE_PREFIX[s]
        model_name = f"{prefix}_{bronze.name}"
        node_key = f"silver-{s}-{bronze.id}"
        silver_models.add(model_name)
        node_task_map[node_key] = f"{group_prefix}.run_dbt" if group_prefix else "dbt_run_silver"
        node_model_map[node_key] = model_name


def compute_full_scope(
    datasets: list[MedallionDataset], structured_bronze_ids: set[int] = frozenset(),
    task_prefixes: dict[int, str] | None = None,
) -> dict[str, dict[str, str]]:
    """node_task_map/node_model_map for an UNSCOPED run ("Exécuter maintenant" / schedule) —
    every real dataset, plus every structured bronze's structuration stages, touches
    everything by definition. UX ask — per-node run history must show these runs too, not
    only RUN-button clicks, so they need a node_plan populated exactly like a targeted one.

    `task_prefixes` — see `_add_dataset_to_maps`; `None`/`{}` for a legacy project (the only
    case the caller can skip computing it, since it's always empty there anyway)."""
    node_task_map: dict[str, str] = {}
    node_model_map: dict[str, str] = {}
    silver_models: set[str] = set()  # unused by the caller, _add_structuration_stages needs it
    for d in datasets:
        _add_dataset_to_maps(d, node_task_map, node_model_map, task_prefixes)
        if d.layer == MedallionLayer.bronze and d.id in structured_bronze_ids:
            _add_structuration_stages(d, ["unpacked", "typed"], silver_models, node_task_map, node_model_map, task_prefixes)
    return {"nodes": node_task_map, "models": node_model_map}


def compute_run_scope(
    datasets: list[MedallionDataset], dataset: MedallionDataset, stage: str | None,
    structured_bronze_ids: set[int] = frozenset(), task_prefixes: dict[int, str] | None = None,
) -> RunScope:
    """`dataset` is always a real row — for the 01_unpacked/02_typed synthetic canvas nodes
    (never their own MedallionDataset, see workspace_sync.resolve()) the caller passes the
    BRONZE dataset itself plus `stage`, mirroring GET .../structuration/preview's own
    (dataset_id=bronze_id, stage) convention.

    `structured_bronze_ids` (payload_structure.bulk_structured) — any bronze dataset in the
    closure that has a saved structuration contract always has its 01_unpacked_<name>/
    02_typed_<name> built before any REAL downstream silver/gold model that reads it (dbt's
    own ref() graph requires it); UX ask — "depuis le début jusqu'à ce nœud" must show that
    whole chain lighting up too, not just the real registered datasets on top of it."""
    by_id = {d.id: d for d in datasets}
    closure = _upstream_closure(by_id, dataset.id)

    bronze_names = {d.name for d in closure if d.layer == MedallionLayer.bronze}
    ml_names = {_dataset_table_name(d) for d in closure if d.layer == MedallionLayer.gold and d.transform_type == TransformType.python}
    silver_models = {_dataset_table_name(d) for d in closure if d.layer == MedallionLayer.silver}
    gold_models = {_dataset_table_name(d) for d in closure if d.layer == MedallionLayer.gold and d.transform_type != TransformType.python}

    node_task_map: dict[str, str] = {}
    node_model_map: dict[str, str] = {}
    for d in closure:
        _add_dataset_to_maps(d, node_task_map, node_model_map, task_prefixes)

    if stage:
        # Direct click on a synthetic stage node itself — only as far as that one stage.
        stages = ["unpacked"] if stage == "unpacked" else ["unpacked", "typed"]
        _add_structuration_stages(dataset, stages, silver_models, node_task_map, node_model_map, task_prefixes)
        target_layer = "silver"
        target_key = f"structuration:{dataset.id}:{stage}"
    else:
        # Any real downstream dataset always needs the FULL typed chain of every structured
        # bronze it (transitively) reads — dbt's ref('02_typed_<name>') already requires it.
        for b in closure:
            if b.layer == MedallionLayer.bronze and b.id in structured_bronze_ids:
                _add_structuration_stages(b, ["unpacked", "typed"], silver_models, node_task_map, node_model_map, task_prefixes)
        target_layer = dataset.layer.value
        target_key = f"dataset:{dataset.id}"

    return RunScope(
        target_key=target_key,
        target_layer=target_layer,
        target_node_names=sorted(bronze_names | ml_names),
        silver_models=sorted(silver_models),
        gold_models=sorted(gold_models),
        node_task_map=node_task_map,
        node_model_map=node_model_map,
    )


def bronze_closure(datasets: list[MedallionDataset], target_ids: list[int] | None) -> list[MedallionDataset]:
    """Popup de pré-lancement (run-preflight) — les sources bronze dont dépend réellement un
    run donné : `target_ids` vide/None = tout le projet (run complet/schedule), sinon l'union
    des fermetures amont de chaque cible (même notion que compute_run_scope/merge_scopes, mais
    on ne veut ici que les datasets bronze eux-mêmes, pas le `conf` Airflow)."""
    if not target_ids:
        return [d for d in datasets if d.layer == MedallionLayer.bronze]
    by_id = {d.id: d for d in datasets}
    seen: dict[int, MedallionDataset] = {}
    for tid in target_ids:
        for d in _upstream_closure(by_id, tid):
            if d.layer == MedallionLayer.bronze:
                seen[d.id] = d
    return list(seen.values())


def selection_closure(datasets: list[MedallionDataset], seed_ids: list[int]) -> list[MedallionDataset]:
    """Flow-copy feature — plusieurs nœuds cochés manuellement sur le canvas (pas un seul clic
    auto-étendu à toute la composante connexe) : chaque dataset sélectionné a besoin de TOUTE
    sa chaîne amont présente dans la copie (son SQL référence ces modèles via ref()) ; l'aval
    n'est jamais ajouté automatiquement — un dataset omis de la sélection reste valide sans
    être copié, alors qu'un AMONT omis casserait le SQL copié une fois dans la cible. Même
    notion que bronze_closure, toutes couches confondues ; chaque seed id est toujours inclus
    dans le résultat, même sans aucun amont."""
    by_id = {d.id: d for d in datasets}
    seen: dict[int, MedallionDataset] = {}
    for sid in seed_ids:
        for d in _upstream_closure(by_id, sid):
            seen[d.id] = d
    return list(seen.values())


def merge_scopes(scopes: list[RunScope]) -> RunScope:
    """Plusieurs pipelines choisies à la fois (sélection multiple sur le canvas) — un seul
    dagRun borné à l'UNION de leurs chaînes amont respectives, pas un run par pipeline.
    `target_layer` n'a plus de sens pour une sélection mélangeant des couches : aucun
    run_dbt()/ingest_bronze/ml_transform ne le lit (seuls target_node_names/silver_models/
    gold_models pilotent le scoping au runtime) — la valeur ici n'est qu'informative."""
    target_node_names: set[str] = set()
    silver_models: set[str] = set()
    gold_models: set[str] = set()
    node_task_map: dict[str, str] = {}
    node_model_map: dict[str, str] = {}
    for s in scopes:
        target_node_names.update(s.target_node_names)
        silver_models.update(s.silver_models)
        gold_models.update(s.gold_models)
        node_task_map.update(s.node_task_map)
        node_model_map.update(s.node_model_map)
    return RunScope(
        target_key="selection:" + ",".join(sorted(s.target_key for s in scopes)),
        target_layer="mixed",
        target_node_names=sorted(target_node_names),
        silver_models=sorted(silver_models),
        gold_models=sorted(gold_models),
        node_task_map=node_task_map,
        node_model_map=node_model_map,
    )


def _flow_dataset_ids(db: Session, flow_id: int, seen_flows: set[int] | None = None) -> set[int]:
    """Module 21 étape 4 §11 — ferme récursivement les FlowNode(DATASET) d'un flux et de ses
    sous-flux (kind=FLOW -> ref_flow_id). Garde anti-cycle défensive (flow_graph.py empêche déjà
    tout cycle FLOW -> FLOW à l'écriture, add_node — ne devrait jamais se déclencher en
    pratique). Nœuds PROJECT (portée inter-projets, Étape 6) ignorés — hors d'atteinte ici,
    comme dans le reste du module 21 à ce stade."""
    seen_flows = seen_flows if seen_flows is not None else set()
    if flow_id in seen_flows:
        return set()
    seen_flows.add(flow_id)
    dataset_ids: set[int] = set()
    for node in db.query(FlowNode).filter(FlowNode.flow_id == flow_id).all():
        if node.kind == FlowNodeKind.DATASET and node.dataset_id is not None:
            dataset_ids.add(node.dataset_id)
        elif node.kind == FlowNodeKind.FLOW and node.ref_flow_id is not None:
            dataset_ids |= _flow_dataset_ids(db, node.ref_flow_id, seen_flows)
    return dataset_ids


def compute_flow_scope(db: Session, flow_id: int) -> RunScope:
    """Module 21 étape 4 §11 — "Exécuter ce flux" (bouton sur un canvas ou un nœud FLOW) :
    ferme le flux sur ses datasets réels (`_flow_dataset_ids`), puis réutilise tel quel
    `compute_run_scope` (par dataset) + `merge_scopes` — même pipeline que "Lancer la
    sélection", zéro nouveau code de déclenchement Airflow (voir _trigger_scoped_run,
    medallion.py)."""
    flow = db.get(Flow, flow_id)
    project_id = flow.project_id if flow else None
    dataset_ids = _flow_dataset_ids(db, flow_id)

    empty = RunScope(target_key=f"flow:{flow_id}", target_layer="mixed", target_node_names=[], silver_models=[], gold_models=[], node_task_map={}, node_model_map={})
    if project_id is None or not dataset_ids:
        return empty

    project = db.get(MedallionProject, project_id)
    datasets = db.query(MedallionDataset).filter(MedallionDataset.project_id == project_id).all()
    by_id = {d.id: d for d in datasets}
    structured = payload_structure.bulk_structured(db, datasets)
    structured_bronze_ids = {did for did, is_structured in structured.items() if is_structured}
    # Module 21 — correctif pré-recette, point 4 : "Exécuter ce flux" n'a de sens que pour un
    # projet `orchestration_mode='flows'` (le bouton n'existe pas en legacy) — task_prefixes
    # est donc toujours non vide ici, contrairement aux autres appelants de compute_run_scope.
    task_prefixes = flow_task_group_prefix_map(db, project, datasets) if project else {}

    scopes = [compute_run_scope(datasets, by_id[did], None, structured_bronze_ids, task_prefixes) for did in dataset_ids if did in by_id]
    if not scopes:
        return empty
    merged = merge_scopes(scopes)
    merged.target_key = f"flow:{flow_id}"
    return merged


def _descendant_folder_ids(db: Session, folder_id: int) -> set[int]:
    """Extension M21 (sous-dossiers) — ferme récursivement un dossier sur lui-même et tous ses
    sous-dossiers, pour « Exécuter les canvas du dossier » (bonus)."""
    ids = {folder_id}
    children = db.query(FlowFolder.id).filter(FlowFolder.parent_id == folder_id).all()
    for (child_id,) in children:
        ids |= _descendant_folder_ids(db, child_id)
    return ids


def compute_folder_scope(db: Session, folder_id: int) -> RunScope:
    """« Exécuter les canvas du dossier » (bonus, sous-dossiers de l'explorateur) : ferme le
    dossier sur ses sous-dossiers, ne retient que les canvas enfants (scope=child — un dossier
    ne contient jamais de Master Flow) qu'ils contiennent, puis réutilise tel quel
    compute_flow_scope + merge_scopes par canvas — même pipeline que compute_flow_scope
    lui-même, zéro nouveau code de déclenchement Airflow."""
    folder_ids = _descendant_folder_ids(db, folder_id)
    flow_ids = [
        fid for (fid,) in db.query(Flow.id).filter(Flow.folder_id.in_(folder_ids), Flow.scope == FlowScope.child).all()
    ]

    empty = RunScope(target_key=f"folder:{folder_id}", target_layer="mixed", target_node_names=[], silver_models=[], gold_models=[], node_task_map={}, node_model_map={})
    if not flow_ids:
        return empty

    scopes = [compute_flow_scope(db, fid) for fid in flow_ids]
    scopes = [s for s in scopes if s.target_node_names or s.silver_models or s.gold_models]
    if not scopes:
        return empty
    merged = merge_scopes(scopes)
    merged.target_key = f"folder:{folder_id}"
    return merged
