"""Module 6 extension §4.3/§5.3/§6.3 — file watcher core: scrutation, completeness,
deduplication, triggering the real M6 reimport on a genuinely new/complete file with a safe-
failure drift guard, and (Étape 3) an arrival SLA check + incident notification. A file is
never handed to Airflow on its own (§0/§2 invariant, inherited unchanged from Module 6) — the
new automatic-relaunch extension (§7) is an explicit opt-in per watch (`trigger_pipeline_run`),
never implied by the import.

Deliberately fully synchronous (matches file_import.py's own style): the only async entry
point is watch_loop() in app/main.py, which offloads the whole tick to a thread via
run_in_threadpool so a slow scan (e.g. a stable_size delay, or a real import) never blocks the
event loop / the rest of the app's request handling. The pipeline relaunch (§7) needs an async
Airflow API call (services/pipeline_trigger.py) — bridged with asyncio.run(), safe here since
this thread has no event loop of its own, same direction `main.py`'s own sync/async boundary
already crosses, just the other way.
"""
import asyncio
import hashlib
import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal, engine
from app.models.file_import import FileImport
from app.models.file_watch import (
    CompletenessStrategy, FileWatch, FileWatchEvent, FileWatchStatus, PostProcessMode,
    WatchOutcome, WatchRelaunchTargetKind, WatchSeverity,
)
from app.models.flow import Flow, FlowRunTrigger, FlowScope, MedallionDomain, ProjectConnection, ProjectLayer
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, MedallionRun, OrchestrationMode, RunState
from app.models.project_environment_binding import ProjectEnvironmentBinding
from app.models.server import Environment
from app.schemas.medallion import RunTriggerRequest
from app.services import cron
from app.services import domain_orchestrator
from app.services import file_import as file_import_service
from app.services import flow_params, pipeline_trigger, run_scope, run_status
from app.services import watch_notify
from app.services import watch_transport
from app.services.watch_transport import WatchTransportError

logger = logging.getLogger("app.file_watch")


def resolve_project_for_import(db: Session, fi: FileImport) -> MedallionProject | None:
    """§6.5/§7 — "une surveillance pointe le projet de son import" : FileImport carries no
    project_id itself (a target table isn't owned by one project — imports.* is a generic
    staging area). Walks target_source_id/schema/table -> a bronze MedallionDataset's own
    source_id/source_object to find which project references it. Zero or more than one match
    is treated as "no single project" — a shared or not-yet-wired staging table has no one
    project to notify or relaunch. Shared with watch_notify.py (was duplicated there)."""
    if not fi.target_table:
        return None
    source_object = f"{fi.target_schema}.{fi.target_table}"
    rows = (
        db.query(MedallionDataset.project_id)
        .filter(
            MedallionDataset.layer == MedallionLayer.bronze,
            MedallionDataset.source_id == fi.target_source_id,
            MedallionDataset.source_object == source_object,
        )
        .distinct()
        .all()
    )
    project_ids = {r[0] for r in rows}
    if len(project_ids) != 1:
        return None
    return db.get(MedallionProject, project_ids.pop())


def _trigger_pipeline_relaunch(db: Session, fi: FileImport, project: MedallionProject | None, event: FileWatchEvent, watch: FileWatch) -> None:
    """§7 — best-effort, synchronous wrapper around the async Airflow trigger. Never raises:
    a relaunch failure is recorded onto `event` (pipeline_triggered=False,
    pipeline_trigger_error=...) and never affects the import's own outcome, matching
    scan_watch's own "never raises past this function" discipline. `project` is resolved once
    by the caller (scan_watch, via resolve_project_for_import) and reused for the e-mail alert
    right after — avoids resolving it twice per tick, and is the only target this function uses
    it for.

    Module 21 étape 7 §b.7 — dispatcher sur `watch.relaunch_target_kind` : "flow"/"domain"
    résolvent leur propre cible EXPLICITE (`watch.relaunch_flow_id`/`relaunch_domain_id`) plutôt
    que `project` ci-dessus — une Watch peut cibler un flux/domaine sans qu'aucun projet ne soit
    résolvable depuis l'import lui-même (table ambiguë/non câblée), tant que la cible explicite,
    elle, l'est."""
    if watch.relaunch_target_kind == WatchRelaunchTargetKind.flow:
        _trigger_relaunch_flow(db, event, watch)
        return
    if watch.relaunch_target_kind == WatchRelaunchTargetKind.domain:
        _trigger_relaunch_domain(db, event, watch)
        return

    if project is None:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = "Projet médaillon introuvable ou ambigu pour cet import — relance annulée."
        return
    try:
        binding = project.home_binding
    except RuntimeError as exc:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = str(exc)
        return
    try:
        runs = asyncio.run(pipeline_trigger.trigger_run(db, project, binding, RunTriggerRequest(), trigger="watch"))
        event.pipeline_triggered = True
        event.pipeline_run_id = runs[0].id if runs else None
    except pipeline_trigger.PipelineTriggerError as exc:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = str(exc)[:2000]
    except Exception as exc:
        logger.warning("file_watch: pipeline relaunch failed for import %s: %s", fi.id, exc, exc_info=True)
        event.pipeline_triggered = False
        event.pipeline_trigger_error = str(exc)[:2000]


def _trigger_relaunch_flow(db: Session, event: FileWatchEvent, watch: FileWatch) -> None:
    """§b.7 — run borné au flux choisi (toujours un Master Flow projet, voir
    validate_relaunch_target), même mécanisme que l'Étape 4 §12 "Exécuter ce flux"
    (run_scope.compute_flow_scope + pipeline_trigger.trigger_scoped_run). N'importe jamais
    `_resolve_flow_params_for_trigger`/`_trigger_scoped_run` de `medallion.py` (couche route) —
    voir le constat de layering du plan de cette étape : ce service tourne hors contexte HTTP."""
    flow = db.get(Flow, watch.relaunch_flow_id)
    project = db.get(MedallionProject, flow.project_id) if flow is not None else None
    if flow is None or project is None:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = "Flux cible introuvable — relance annulée."
        return
    try:
        binding = project.home_binding
    except RuntimeError as exc:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = str(exc)
        return
    try:
        scope = run_scope.compute_flow_scope(db, flow.id)
        params = None
        if project.orchestration_mode == OrchestrationMode.flows:
            try:
                params = flow_params.resolve_project_params(db, project.id, {})
            except flow_params.FlowParamError as exc:
                event.pipeline_triggered = False
                event.pipeline_trigger_error = exc.message
                return
        run = asyncio.run(pipeline_trigger.trigger_scoped_run(db, project, scope, binding, params=params, trigger="watch"))
        event.pipeline_triggered = True
        event.pipeline_run_id = run.id
    except pipeline_trigger.PipelineTriggerError as exc:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = str(exc)[:2000]
    except Exception as exc:
        logger.warning("file_watch: flow relaunch failed for watch %s: %s", watch.id, exc, exc_info=True)
        event.pipeline_triggered = False
        event.pipeline_trigger_error = str(exc)[:2000]


def _trigger_relaunch_domain(db: Session, event: FileWatchEvent, watch: FileWatch) -> None:
    """§b.7 — "dev par défaut, prod demande une case explicite" (§b.9/§N-9) : seule cible où une
    relance automatique peut atteindre prod (project/flow passent toujours par
    project.home_binding, qui est toujours le binding home/dev)."""
    domain = db.get(MedallionDomain, watch.relaunch_domain_id)
    if domain is None:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = "Domaine cible introuvable — relance annulée."
        return
    if domain.default_environment == Environment.prod and not watch.relaunch_allow_prod:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = "Relance en production refusée : case « autoriser prod » non cochée pour cette surveillance."
        return
    try:
        run = domain_orchestrator.start_domain_run(db, domain, trigger=FlowRunTrigger.watch)
        run.triggered_by_watch_id = watch.id
        db.commit()
        event.pipeline_triggered = True
        event.pipeline_flow_run_id = run.id
    except domain_orchestrator.DomainOrchestratorError as exc:
        event.pipeline_triggered = False
        event.pipeline_trigger_error = exc.message
    except Exception as exc:
        logger.warning("file_watch: domain relaunch failed for watch %s: %s", watch.id, exc, exc_info=True)
        event.pipeline_triggered = False
        event.pipeline_trigger_error = str(exc)[:2000]


def _bronze_layer_overlaps_location(layer: ProjectLayer, connection: ProjectConnection | None, transport: str, location: dict) -> bool:
    """§b.8 garde anti-boucle — recouvrement de préfixe S3 entre le répertoire surveillé et la
    cible de dépôt d'une couche bronze : égal, ou l'un préfixe de l'autre (une Watch sur
    `ors/incoming/` doit être refusée si la couche cible `ors/incoming/admissions/`, et
    inversement)."""
    if transport != "minio" or connection is None or layer.target_prefix is None:
        return False
    if connection.data_source_id != location.get("source_id"):
        return False
    watch_prefix = (location.get("prefix") or "").rstrip("/")
    layer_prefix = layer.target_prefix.rstrip("/")
    return watch_prefix == layer_prefix or watch_prefix.startswith(layer_prefix + "/") or layer_prefix.startswith(watch_prefix + "/")


def validate_relaunch_target(
    db: Session, relaunch_target_kind: str, relaunch_flow_id: int | None, relaunch_domain_id: int | None,
    transport: str, location: dict,
) -> None:
    """§b.7/§b.8 — appelée à la création/l'édition d'une Watch (jamais au déclenchement : un
    rejet explicite et immédiat vaut mieux qu'un échec silencieux à l'exécution). Lève
    `ValueError` (le routeur la traduit en 400) sur :
    - une cible flow/domain qui ne pointe vers rien, ou vers un flux qui n'est pas un Master Flow
      projet (seule forme de cible "flux" supportée en v1 — cohérent avec
      services/scheduler.py::tick_project_master_flows, qui ne connaît que celle-là) ;
    - la garde anti-boucle (§b.8 spec) : le répertoire surveillé recouvre la cible de dépôt d'une
      couche bronze du/des projet(s) concerné(s) par le flux/domaine ciblé. Ne s'applique PAS à
      la cible `project` (comportement déjà en production avant cette étape, non retouché)."""
    if relaunch_target_kind == "flow":
        flow = db.get(Flow, relaunch_flow_id)
        if flow is None or flow.scope != FlowScope.project_master:
            raise ValueError("relaunch_flow_id doit référencer un Master Flow projet existant.")
        projects = [db.get(MedallionProject, flow.project_id)] if flow.project_id else []
    elif relaunch_target_kind == "domain":
        domain = db.get(MedallionDomain, relaunch_domain_id)
        if domain is None:
            raise ValueError("relaunch_domain_id doit référencer un domaine existant.")
        projects = db.query(MedallionProject).filter(MedallionProject.domain_id == domain.id).all()
    else:
        return  # "project" — comportement historique, hors périmètre de cette garde (§b.8)

    if transport != "minio":
        return  # aucune couche bronze ne cible jamais le filesystem local (Décision 4 du spec)

    for project in projects:
        if project is None:
            continue
        layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id, ProjectLayer.role == MedallionLayer.bronze).all()
        for layer in layers:
            connection = db.get(ProjectConnection, layer.target_connection_id)
            if _bronze_layer_overlaps_location(layer, connection, transport, location):
                raise ValueError(
                    f"Cette surveillance ne peut pas déclencher ce flux/domaine : le répertoire surveillé "
                    f"recouvre la cible de dépôt de la couche bronze « {layer.name} » (projet « {project.name} ») — "
                    "boucle de déclenchement potentielle."
                )


def check_pending_relaunch_notifications(db: Session) -> int:
    """§c.12 — pendant "fin de run" pour une cible project/flow (un MedallionRun, jamais avancé
    par aucune boucle de fond existante — contrairement à un FlowRun de domaine, lui avancé par
    domain_orchestrator.tick() indépendamment de toute Watch). Un passage par tick de
    poll_due_watches (même verrou/session), indépendant de la cadence par watch (comme
    check_sla). `pipeline_finished_notified` garde le "un coup" — jamais réémis une fois posé."""
    pending = (
        db.query(FileWatchEvent)
        .filter(FileWatchEvent.pipeline_triggered.is_(True), FileWatchEvent.pipeline_run_id.isnot(None), FileWatchEvent.pipeline_finished_notified.is_(False))
        .all()
    )
    notified = 0
    for event in pending:
        run = db.get(MedallionRun, event.pipeline_run_id)
        if run is None:
            event.pipeline_finished_notified = True  # run supprimé — plus rien à attendre
            db.commit()
            continue
        if run.state in (RunState.queued, RunState.running):
            project = db.get(MedallionProject, run.project_id)
            binding = db.get(ProjectEnvironmentBinding, run.binding_id) if run.binding_id else (project.home_binding if project else None)
            if project is not None and binding is not None:
                try:
                    target = pipeline_trigger._resolve_binding_deploy_target(db, project, binding)
                    run = asyncio.run(run_status.refresh_run_state(db, project, run, target, binding))
                except Exception:
                    logger.warning("file_watch: échec du rafraîchissement du run %s pour la notification de fin", run.id, exc_info=True)
                    continue
        if run.state in (RunState.success, RunState.failed):
            watch = db.get(FileWatch, event.watch_id)
            if watch is not None:
                try:
                    watch_notify.notify_watch_run_finished(db, watch, run=run)
                except Exception:
                    logger.warning("file_watch: notification de fin échouée pour l'event %s", event.id, exc_info=True)
            event.pipeline_finished_notified = True
            db.commit()
            notified += 1
    return notified


def check_sla(db: Session, watch: FileWatch) -> FileWatchEvent | None:
    """§6.3 — independent check, same tick as the file scan: at the last expected slot + grace
    period, has anything been imported since that slot? One absent_sla event per slot, ever
    (§6.3 anti-bruit) — enforced the same way as a real file's dedup (Decision F): a
    deterministic pseudo-checksum keyed on the slot itself, so re-evaluating the same slot on
    every subsequent tick hits the (watch_id, file_checksum) unique constraint and inserts
    nothing new."""
    if not watch.arrival_cron or watch.arrival_grace_minutes is None:
        return None
    now = datetime.now(timezone.utc)
    last_slot = cron.last_cron_slot(watch.arrival_cron, now)
    if last_slot is None:
        return None
    check_time = last_slot + timedelta(minutes=watch.arrival_grace_minutes)
    if now < check_time:
        return None  # still inside the grace window — nothing to report yet

    arrived = (
        db.query(FileWatchEvent.id)
        .filter(FileWatchEvent.watch_id == watch.id, FileWatchEvent.outcome == WatchOutcome.imported, FileWatchEvent.detected_at >= last_slot)
        .first()
    )
    if arrived is not None:
        return None  # on time — no event for a nominal slot (§6.7 DoD #6)

    pseudo_checksum = _checksum(f"__absent_sla__:{watch.id}:{last_slot.isoformat()}".encode())
    if _event_exists(db, watch.id, pseudo_checksum):
        return None  # already alerted for this exact slot

    event = FileWatchEvent(
        watch_id=watch.id, file_name="", file_checksum=pseudo_checksum, file_size=0,
        outcome=WatchOutcome.absent_sla, severity=WatchSeverity.critical,
        error=f"Aucun fichier importé depuis le créneau attendu du {last_slot.strftime('%d/%m/%Y %H:%M')} UTC.",
    )
    db.add(event)
    db.commit()
    return event


def sla_view(db: Session, watch: FileWatch) -> dict:
    """§6.6 — the drawer/detail's own "prochaine arrivée attendue" + "état SLA" fields, derived
    read-only from arrival_cron at read time; never stored (same "computed at read time"
    discipline as Module 16's composite score). "late" means: the last expected slot has
    already passed its grace period and nothing has been imported since — the exact same
    condition check_sla itself uses to decide whether to log an absent_sla event, just without
    writing one (a GET request is never the place to mutate state)."""
    if not watch.arrival_cron or watch.arrival_grace_minutes is None:
        return {"next_expected_arrival": None, "sla_state": None}
    now = datetime.now(timezone.utc)
    next_slot = cron.next_cron_slot(watch.arrival_cron, now)
    last_slot = cron.last_cron_slot(watch.arrival_cron, now)
    state = "on_time"
    if last_slot is not None:
        arrived = (
            db.query(FileWatchEvent.id)
            .filter(FileWatchEvent.watch_id == watch.id, FileWatchEvent.outcome == WatchOutcome.imported, FileWatchEvent.detected_at >= last_slot)
            .first()
        )
        if arrived is None and now >= last_slot + timedelta(minutes=watch.arrival_grace_minutes):
            state = "late"
    return {"next_expected_arrival": next_slot.isoformat() if next_slot else None, "sla_state": state}


def _checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _event_exists(db: Session, watch_id: int, checksum: str) -> bool:
    return (
        db.query(FileWatchEvent.id)
        .filter(FileWatchEvent.watch_id == watch_id, FileWatchEvent.file_checksum == checksum)
        .first()
        is not None
    )


def _is_complete(transport, ref: "watch_transport.FileRef", watch: FileWatch) -> bool:
    if watch.completeness_strategy == CompletenessStrategy.none:
        return True
    if watch.completeness_strategy == CompletenessStrategy.control_file:
        return transport.exists(ref.name + watch.control_file_suffix)
    # stable_size (default) — §4.3 trade-off, assumed: a double-stat separated by a real
    # delay, sequential and bounded, sized for modest per-tenant volumes; control_file is the
    # documented alternative for large/slow transfers (no wait, a clean witness-file verdict).
    size1, _ = transport.stat(ref)
    time.sleep(watch.stable_size_delay_seconds)
    try:
        size2, _ = transport.stat(ref)
    except Exception:
        return False  # disappeared mid-check — not complete; re-evaluated (or simply gone) next tick
    return size1 == size2


def _move_after_outcome(transport, ref: "watch_transport.FileRef", watch: FileWatch, success: bool) -> None:
    """§5.3 step 3 — record_only (default) never moves anything; the checksum-based dedup
    (Decision F) is already sufficient to never reprocess a file, so a move is a convenience,
    not something correctness depends on. A missing target for the outcome at hand is treated
    as "not configured for this path" and silently skipped, not an error — most watches will
    only ever set one of done_target/error_target, not both.

    Module 21 étape 9 — `delete` (« devenir de la source ») n'agit jamais sur un échec, même si
    error_target n'est pas renseigné : supprimer le fichier source après un import raté
    détruirait la seule copie qui aurait permis de corriger et de réessayer (spec §5 étape 9 —
    "move/delete uniquement après copie vérifiée et import réussi")."""
    if watch.post_process == PostProcessMode.delete:
        if not success:
            return
        try:
            transport.delete(ref)
        except Exception as exc:
            logger.info("file_watch: post-process delete failed for watch %s file %s: %s", watch.id, ref.name, exc)
        return
    if watch.post_process != PostProcessMode.move:
        return
    target = watch.done_target if success else watch.error_target
    if not target:
        return
    try:
        transport.move(ref, target)
    except Exception as exc:
        logger.info("file_watch: post-process move failed for watch %s file %s -> %s: %s", watch.id, ref.name, target, exc)


def scan_watch(db: Session, watch: FileWatch) -> None:
    """One watch, one tick. Never raises past this function — a broken transport/listing
    bumps last_error and is retried next tick; it never takes down poll_due_watches's loop
    over the other watches (§2 "indépendant par indicateur"-style isolation, same discipline
    Module 5's collectors already established)."""
    try:
        transport = watch_transport.build_transport(db, watch.transport, watch.location)
        candidates = transport.list_candidates(watch.pattern, watch.pattern_type)
    except (WatchTransportError, Exception) as exc:
        logger.info("file_watch: scan failed for watch %s (%s): %s", watch.id, watch.name, exc)
        watch.last_error = str(exc)[:2000]
        watch.last_poll_at = datetime.now(timezone.utc)
        db.commit()
        return

    fi = db.get(FileImport, watch.file_import_id)
    if fi is None:
        # FK is CASCADE — this shouldn't happen (the watch row would already be gone with its
        # import), but never crash the loop over a data inconsistency either way.
        watch.last_error = "Import cible introuvable."
        watch.last_poll_at = datetime.now(timezone.utc)
        db.commit()
        return

    # §7 — resolved once per tick, reused for both the relaunch target and the project's own
    # alert e-mail below. None is a normal outcome (ambiguous/unwired staging table), handled
    # gracefully by both call sites.
    project = resolve_project_for_import(db, fi)

    settings = get_settings()
    new_events: list[FileWatchEvent] = []  # §6.4 — every notifiable event from THIS tick, sent as one grouped digest per channel at the end

    for ref in candidates:
        try:
            if not _is_complete(transport, ref, watch):
                continue  # §4.2 note — no event for a still-arriving file, re-evaluated next tick
        except Exception as exc:
            logger.info("file_watch: completeness check failed for watch %s file %s: %s", watch.id, ref.name, exc)
            continue

        try:
            content = transport.fetch(ref)
        except Exception as exc:
            # A fetch failure (incl. §2.1's size ceiling) still deserves a real, visible event —
            # unlike a listing/completeness hiccup, this IS a concrete file the watch found and
            # then failed to bring in. There's no real content to hash, but the unique
            # constraint on (watch_id, file_checksum) still applies — a name+size pseudo-
            # checksum keeps two DIFFERENT failing files from colliding, while also meaning a
            # file that keeps failing the same way logs exactly one event, not one per tick
            # forever (same "one row per terminal verdict" spirit as a real checksum).
            logger.warning("file_watch: fetch failed for watch %s file %s: %s", watch.id, ref.name, exc)
            pseudo_checksum = _checksum(f"__fetch_error__:{ref.name}:{ref.size}".encode())
            if not _event_exists(db, watch.id, pseudo_checksum):
                fetch_error_event = FileWatchEvent(
                    watch_id=watch.id, file_name=ref.name, file_checksum=pseudo_checksum, file_size=ref.size,
                    outcome=WatchOutcome.fetch_error, severity=WatchSeverity.critical, error=str(exc)[:2000],
                )
                db.add(fetch_error_event)
                new_events.append(fetch_error_event)
                watch.consecutive_failures += 1
                if watch.consecutive_failures >= settings.watch_max_consecutive_failures:
                    watch.status = FileWatchStatus.error
                    watch.last_error = f"{watch.consecutive_failures} échecs consécutifs — voir le journal pour le détail. Dernier : {str(exc)[:300]}"
                _move_after_outcome(transport, ref, watch, success=False)
            watch.last_file = ref.name
            db.commit()
            if watch.status == FileWatchStatus.error:
                break
            continue

        checksum = _checksum(content)
        if _event_exists(db, watch.id, checksum):
            # Decision F: the (watch_id, file_checksum) unique constraint IS the dedup
            # mechanism — a second row for an already-seen checksum can never be inserted, by
            # design. So "skipped_duplicate" is never itself a persisted row in this path: the
            # journal simply doesn't grow, which is the literal, testable behavior §4.6 DoD #3
            # asks for ("il est ignoré... pas de double détection"). last_file still reflects
            # that this name was seen again.
            watch.last_file = ref.name
            continue

        # §5.2/§5.3 — replay the real M6 contract; never re-invents the import itself.
        result = file_import_service.watch_reimport(db, fi, ref.name, content)

        if result["outcome"] == "imported":
            imported_event = FileWatchEvent(
                watch_id=watch.id, file_name=ref.name, file_checksum=checksum, file_size=ref.size,
                outcome=WatchOutcome.imported, rows_imported=result["row_count"], cast_errors=result["cast_errors"],
                file_import_reimport_ref=result["imported_at"],
                severity=WatchSeverity.warning if result["cast_errors"] else WatchSeverity.info,
            )
            db.add(imported_event)
            # §7 — opt-in automatic relaunch, home/dev binding only (never prod — that stays an
            # explicit gesture elsewhere). Commit the import itself first: a relaunch failure
            # must never roll back or block the import that already genuinely succeeded.
            db.commit()
            if watch.trigger_pipeline_run:
                _trigger_pipeline_relaunch(db, fi, project, imported_event, watch)
                db.commit()
            # §6.4/§7 — always surfaced to the per-tick digest, success or not: the email
            # alert ("à chaque détection ET à chaque relancement") needs every imported event,
            # not just incidents (unlike the Module-5 channel digest below, which still filters
            # to incidents only via _NOTIFIABLE_OUTCOMES).
            new_events.append(imported_event)
            watch.last_triggered_at = datetime.now(timezone.utc)
            watch.consecutive_failures = 0
        elif result["outcome"] == "drift":
            drift_event = FileWatchEvent(
                watch_id=watch.id, file_name=ref.name, file_checksum=checksum, file_size=ref.size,
                outcome=WatchOutcome.drift_rejected, error=result["drift_message"], severity=WatchSeverity.critical,
            )
            db.add(drift_event)
            new_events.append(drift_event)
            watch.consecutive_failures += 1
        else:  # "error" — read/shape/write failures all land here (§4.2 has no dedicated write-error outcome)
            error_event = FileWatchEvent(
                watch_id=watch.id, file_name=ref.name, file_checksum=checksum, file_size=ref.size,
                outcome=WatchOutcome.fetch_error, error=result["error"], severity=WatchSeverity.critical,
            )
            db.add(error_event)
            new_events.append(error_event)
            watch.consecutive_failures += 1

        watch.last_file = ref.name
        if watch.consecutive_failures >= settings.watch_max_consecutive_failures:
            # §5.3 step 4 — self-pause rather than keep hammering a broken location/contract;
            # "Réactiver" (routes/file_watch.py) clears this back to active.
            watch.status = FileWatchStatus.error
            reason = result.get("drift_message") or result.get("error") or "voir le journal pour le détail."
            watch.last_error = f"{watch.consecutive_failures} échecs consécutifs — dernier : {reason[:300]}"
        db.commit()

        _move_after_outcome(transport, ref, watch, success=(result["outcome"] == "imported"))

        if watch.status == FileWatchStatus.error:
            break  # stop processing further candidates this tick — matches "la scrutation s'arrête"

    watch.last_poll_at = datetime.now(timezone.utc)
    if watch.status != FileWatchStatus.error:
        watch.last_error = None
    db.commit()

    # §6.3 — independent of the file loop above (runs even on a tick with zero candidates).
    try:
        sla_event = check_sla(db, watch)
        if sla_event is not None:
            new_events.append(sla_event)
    except Exception:
        logger.warning("file_watch: SLA check failed for watch %s", watch.id, exc_info=True)

    # §6.4 — one grouped digest per channel for everything notifiable this tick.
    try:
        watch_notify.notify_events(db, watch, fi, new_events, project=project)
    except Exception:
        logger.warning("file_watch: notification dispatch failed for watch %s", watch.id, exc_info=True)

    # §7 — the project's own dedicated alert e-mail, independent of the Module-5 channel
    # digest above: fires on every successful detection/import and on each relaunch attempt.
    try:
        watch_notify.notify_project_email(db, watch, fi, project, new_events)
    except Exception:
        logger.warning("file_watch: project alert e-mail failed for watch %s", watch.id, exc_info=True)


def poll_due_watches() -> int:
    """Décision B — one advisory-locked pass: select watches whose poll_interval has elapsed,
    scan them sequentially, release the lock. Returns the number of watches scanned (0 if the
    lock wasn't acquired — another worker is already scrutinizing). Never raises: a connection-
    level failure here is a transient infra hiccup, retried at the next tick by watch_loop."""
    settings = get_settings()
    lock_conn = engine.connect()
    try:
        got_lock = lock_conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": settings.watch_lock_key}).scalar()
        if not got_lock:
            return 0

        db = SessionLocal()
        scanned = 0
        try:
            now = datetime.now(timezone.utc)
            active = db.query(FileWatch).filter(FileWatch.status == FileWatchStatus.active).all()
            due = [w for w in active if w.last_poll_at is None or (now - w.last_poll_at).total_seconds() >= w.poll_interval_seconds]
            for watch in due:
                try:
                    scan_watch(db, watch)
                    scanned += 1
                except Exception:
                    logger.warning("file_watch: unhandled error scanning watch %s", watch.id, exc_info=True)
                    db.rollback()
            # §c.12 — indépendant de `due` (pas une cadence par watch) : un passage par tick,
            # même verrou/session que la scrutation ci-dessus.
            try:
                check_pending_relaunch_notifications(db)
            except Exception:
                logger.warning("file_watch: échec du passage de notifications de fin", exc_info=True)
                db.rollback()
        finally:
            db.close()
        return scanned
    finally:
        try:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": settings.watch_lock_key})
        except Exception:
            pass
        lock_conn.close()
