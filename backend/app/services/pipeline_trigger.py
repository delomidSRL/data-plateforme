"""Extracted from app/api/routes/medallion.py's `_trigger_run` (the "Exécuter maintenant"
trigger) so it can be called from outside the request/route layer — specifically by the file
watcher's automatic pipeline relaunch (app/services/file_watch.py), which runs in a background
thread with no FastAPI request context. Raises PipelineTriggerError (plain, HTTP-agnostic)
instead of HTTPException; the route layer converts it back to one, preserving the exact same
HTTP behavior the two existing routes (/run, /bindings/{env}/run) already have."""
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.airflow_instance import AirflowInstance
from app.models.medallion import MedallionDataset, MedallionProject, MedallionRun, OrchestrationMode, RunState
from app.models.project_environment_binding import ProjectEnvironmentBinding
from app.schemas.medallion import RunTriggerRequest
from app.services import airflow_api, airflow_instances, dag_render, flow_params, payload_structure, run_scope
from app.services.run_scope import RunScope


class PipelineTriggerError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def _dag_run_url(base_url: str, dag_id: str) -> str:
    """Module 21 étape 8 — colonne `MedallionRun.logs_url` posée ici, au seul endroit où chaque
    run connaît encore son `base_url`/`dag_id` Airflow. Pointe vers la page du DAG (liste des
    runs), pas un run précis : le format d'URL profond vers un run donné diffère selon la
    version d'Airflow et n'a pas pu être vérifié de façon fiable ici — mieux vaut un lien stable
    qui marche partout qu'un lien profond deviné qui casse."""
    return f"{base_url.rstrip('/')}/dags/{dag_id}"


def _resolve_binding_deploy_target(db: Session, project: MedallionProject, binding: ProjectEnvironmentBinding):
    instance = db.get(AirflowInstance, binding.airflow_instance_id)
    if instance is None:
        raise PipelineTriggerError("Instance Airflow introuvable pour ce binding.", status_code=400)
    try:
        return airflow_instances.resolve_deploy_target(db, instance, project.dbt_project_name)
    except airflow_instances.AirflowInstanceError as exc:
        raise PipelineTriggerError(str(exc), status_code=400) from exc


async def trigger_run(db: Session, project: MedallionProject, binding: ProjectEnvironmentBinding, payload: RunTriggerRequest, trigger: str = "manual") -> list[MedallionRun]:
    """Module 20 — generalized "Exécuter maintenant", shared by the home-alias route, the
    explicit-environment one, and (new) the file watcher's automatic relaunch. Everything
    infra-shaped is read from `binding`, never `project` directly — the only way this correctly
    runs a NON-home binding too.

    Module 21 étape 5 — `trigger` distingue "manual" (routes HTTP) de "watch" (file_watch.py) ;
    résolu une seule fois pour tout le backfill (même valeur pour chaque date), et seulement pour
    un projet déjà en orchestration_mode='flows' (voir _trigger_scoped_run dans routes/medallion.py
    pour la même garde) — None pour tout projet legacy, conf ne reçoit jamais "params"."""
    if not binding.dag_id:
        raise PipelineTriggerError("Déployez cet environnement avant de l'exécuter.", status_code=400)

    resolved_params = None
    if project.orchestration_mode == OrchestrationMode.flows:
        try:
            resolved_params = flow_params.resolve_project_params(db, project.id, payload.params)
        except flow_params.FlowParamError as exc:
            raise PipelineTriggerError(exc.message, status_code=422) from exc
        resolved_params = flow_params.with_system_params(resolved_params, environment=project.target.value, trigger=trigger)

    target = _resolve_binding_deploy_target(db, project, binding)
    airflow_conf = target.airflow

    # A DAG with no schedule stays paused after deploy by design (Module 3 correctif — a
    # manual project rests paused between runs). But Airflow's scheduler never executes ANY
    # run, including this manually-triggered one, while its DAG is paused — it would just sit
    # in "queued" forever with no visible error. "Exécuter maintenant" is exactly the case
    # where that pause must be lifted for the trigger to actually do anything.
    try:
        dag = await airflow_api.get_dag(airflow_conf.base_url, airflow_conf.username, airflow_conf.password, binding.dag_id)
        if dag is not None and dag.get("is_paused"):
            await airflow_api.set_dag_paused(airflow_conf.base_url, airflow_conf.username, airflow_conf.password, binding.dag_id, False)
    except airflow_api.AirflowAPIError:
        pass  # best-effort — if this fails, trigger_dag_run below will surface its own clear error

    dates = [None]
    if payload.backfill_from and payload.backfill_to:
        if payload.backfill_to < payload.backfill_from:
            raise PipelineTriggerError("La date de fin doit suivre la date de début.", status_code=400)
        span = (payload.backfill_to - payload.backfill_from).days
        dates = [payload.backfill_from + timedelta(days=i) for i in range(span + 1)]

    # UX ask — per-node run history (GET .../run-history) must also show an ordinary
    # "Exécuter maintenant"/scheduled run, not only RUN-button clicks: an unscoped run
    # touches every node, so it gets the same kind of node_plan a targeted one does.
    datasets = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id).all()
    structured = payload_structure.bulk_structured(db, datasets)
    structured_bronze_ids = {did for did, is_structured in structured.items() if is_structured}
    task_prefixes = dag_render.flow_task_group_prefix_map(db, project, datasets)
    full_scope = run_scope.compute_full_scope(datasets, structured_bronze_ids, task_prefixes)

    conf = {"params": resolved_params} if resolved_params is not None else None

    runs = []
    for d in dates:
        logical_date = datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc) if d else None
        try:
            result = await airflow_api.trigger_dag_run(airflow_conf.base_url, airflow_conf.username, airflow_conf.password, binding.dag_id, logical_date, conf=conf)
        except airflow_api.AirflowAPIError as exc:
            raise PipelineTriggerError(str(exc), status_code=502) from exc

        node_plan = {"target_key": "full", **full_scope}
        if resolved_params is not None:
            node_plan["params_effective"] = {**resolved_params, "ROOT_RUN_ID": result.get("dag_run_id")}

        run = MedallionRun(
            project_id=project.id, binding_id=binding.id, dag_run_id=result.get("dag_run_id"), state=RunState.queued, started_at=datetime.now(timezone.utc),
            node_plan=node_plan, logs_url=_dag_run_url(airflow_conf.base_url, binding.dag_id),
        )
        db.add(run)
        runs.append(run)

    db.commit()
    for r in runs:
        db.refresh(r)
    return runs


async def trigger_scoped_run(
    db: Session, project: MedallionProject, scope: RunScope, binding: ProjectEnvironmentBinding,
    params: dict[str, str] | None = None, trigger: str = "manual",
) -> MedallionRun:
    """Module 21 étape 7 — extrait de `app/api/routes/medallion.py::_trigger_scoped_run` (même
    corps, `PipelineTriggerError` au lieu de `HTTPException`) pour être appelable hors contexte
    HTTP : le scheduler domaine/Master Flow (`services/scheduler.py`) et la relance Watch -> flux
    (`services/file_watch.py`) en ont besoin, tout comme `trigger_run` ci-dessus pour la relance
    Watch -> projet. La route garde exactement le même comportement — elle devient un mince
    wrapper qui traduit `PipelineTriggerError` en `HTTPException`, voir medallion.py.

    Partagé par le bouton RUN d'un seul nœud et "Lancer la sélection" (plusieurs nœuds à la fois,
    voir run_scope.merge_scopes), pour dev comme pour un binding prod (Module 20) — tout ce qui
    suit le calcul du `RunScope` est identique dans tous les cas : dépause le DAG si besoin,
    déclenche le dagRun borné via `scope.conf()`, et pose le node_plan qui alimente le statut par
    nœud et l'historique. Tout est résolu depuis `binding`, jamais `project` directement — c'est
    ce qui permet de cibler un binding non-home.

    `params` (déjà résolu par l'appelant, None pour tout projet legacy) est fusionné dans
    `conf["params"]` ; absent, `conf` ne porte jamais cette clé, donc dbt_run.py.j2/
    ingest_bronze.py.j2/ml_transform.py.j2 ne prennent jamais leur branche "--vars"/"params" pour
    un projet legacy — comportement runtime inchangé."""
    target = _resolve_binding_deploy_target(db, project, binding)
    airflow_conf = target.airflow
    try:
        dag = await airflow_api.get_dag(airflow_conf.base_url, airflow_conf.username, airflow_conf.password, binding.dag_id)
        if dag is not None and dag.get("is_paused"):
            await airflow_api.set_dag_paused(airflow_conf.base_url, airflow_conf.username, airflow_conf.password, binding.dag_id, False)
    except airflow_api.AirflowAPIError:
        pass  # best-effort — if this fails, trigger_dag_run below surfaces its own clear error

    conf = scope.conf()
    resolved_params = None
    if params is not None:
        resolved_params = flow_params.with_system_params(params, environment=project.target.value, trigger=trigger)
        conf["params"] = resolved_params

    try:
        result = await airflow_api.trigger_dag_run(
            airflow_conf.base_url, airflow_conf.username, airflow_conf.password, binding.dag_id, conf=conf,
        )
    except airflow_api.AirflowAPIError as exc:
        raise PipelineTriggerError(str(exc), status_code=502) from exc

    node_plan = {"target_key": scope.target_key, "nodes": scope.node_task_map, "models": scope.node_model_map}
    if resolved_params is not None:
        node_plan["params_effective"] = {**resolved_params, "ROOT_RUN_ID": result.get("dag_run_id")}

    run = MedallionRun(
        project_id=project.id, binding_id=binding.id, dag_run_id=result.get("dag_run_id"), state=RunState.queued, started_at=datetime.now(timezone.utc),
        node_plan=node_plan, logs_url=_dag_run_url(airflow_conf.base_url, binding.dag_id),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run
