"""Module 6 extension §6.4 — thin delivery layer for watch incidents. Rides entirely on
Module 5's own NotificationChannel model and delivery primitives (SMTP via services/email.py,
webhook via httpx, config encode/decode from services/quality_notify.py) — no new channel
model, no new config screen (§6.5: "réutilise la config de canaux du Module 5, pas de nouvel
écran de canaux"). The only new code here is FileWatchEvent-specific formatting: the M5
digest functions are hardcoded to DataQualityAlert's own shape and can't be reused as-is.

§7 adds a second, independent delivery path (`notify_project_email`) straight to the project's
own `watch_alert_email` — deliberately NOT going through NotificationChannel/decode_config
(that's an admin-gated, incident-only, list-of-recipients channel; this is a single plain
field, fires on success too). Both paths take the project already resolved by the caller
(file_watch.py's `resolve_project_for_import`) rather than re-resolving it here, to avoid a
file_watch.py <-> watch_notify.py import cycle (file_watch already imports this module)."""
import logging

import httpx
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.data_quality import NotificationChannel, NotificationChannelType
from app.models.file_import import FileImport
from app.models.file_watch import FileWatch, FileWatchEvent
from app.models.medallion import MedallionProject
from app.services.email import send_email
from app.services.quality_notify import decode_config

logger = logging.getLogger("app.watch_notify")

_SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
_NOTIFIABLE_OUTCOMES = {"absent_sla", "drift_rejected", "fetch_error"}
_OUTCOME_LABEL = {
    "absent_sla": "fichier attendu absent",
    "drift_rejected": "dérive de forme détectée",
    "fetch_error": "erreur de lecture",
}


def _message_for(watch: FileWatch, event: FileWatchEvent) -> str:
    label = _OUTCOME_LABEL.get(event.outcome.value, event.outcome.value)
    detail = event.error or event.file_name or ""
    return f"[{event.severity.value.upper()}] {label}{f' — {detail}' if detail else ''}"


def _send_email(channel: NotificationChannel, watch: FileWatch, fi: FileImport, events: list[FileWatchEvent]) -> None:
    config = decode_config(channel)
    lines = "".join(f"<li>{_message_for(watch, e)}</li>" for e in events)
    subject = f"Data Plateforme — Surveillance « {watch.name} »"
    body = f"<p>Surveillance <b>{watch.name}</b> (import « {fi.name} ») — {len(events)} incident(s) :</p><ul>{lines}</ul>"
    for recipient in config.get("recipients", []):
        send_email(recipient, subject, body)


def _send_webhook(channel: NotificationChannel, watch: FileWatch, fi: FileImport, events: list[FileWatchEvent]) -> None:
    config = decode_config(channel)
    url = config.get("url")
    if not url:
        raise ValueError("URL webhook manquante.")
    payload = {
        "watch": watch.name, "watch_id": watch.id, "file_import": fi.name, "file_import_id": fi.id,
        "events": [
            {"outcome": e.outcome.value, "severity": e.severity.value, "message": e.error, "file_name": e.file_name or None, "detected_at": e.detected_at.isoformat()}
            for e in events
        ],
    }
    headers = {}
    if config.get("secret"):
        headers["Authorization"] = f"Bearer {config['secret']}"
    with httpx.Client(timeout=10) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()


def notify_events(db: Session, watch: FileWatch, fi: FileImport, events: list[FileWatchEvent], project: MedallionProject | None = None) -> None:
    """§6.4 — one call per scan tick: every notifiable incident from THIS tick is grouped into
    one digest per channel (same anti-spam framing as quality_notify.notify_alerts), never one
    notification per event. Best-effort — a channel failure is logged, never raised (never
    affects the scan that produced these events, already committed by the time this runs).
    `project` is resolved once by the caller (file_watch.resolve_project_for_import) — None
    falls back to project-independent (global) channels, same as an ambiguous/unwired import."""
    notifiable = [e for e in events if e.outcome.value in _NOTIFIABLE_OUTCOMES]
    if not notifiable:
        return

    project_id = project.id if project is not None else None
    q = db.query(NotificationChannel).filter(NotificationChannel.enabled.is_(True))
    q = q.filter(or_(NotificationChannel.project_id == project_id, NotificationChannel.project_id.is_(None))) if project_id is not None else q.filter(NotificationChannel.project_id.is_(None))
    channels = q.all()

    for channel in channels:
        relevant = [e for e in notifiable if _SEVERITY_RANK[e.severity.value] >= _SEVERITY_RANK[channel.min_severity.value]]
        if not relevant:
            continue
        try:
            if channel.type == NotificationChannelType.email:
                _send_email(channel, watch, fi, relevant)
            else:
                _send_webhook(channel, watch, fi, relevant)
        except Exception as exc:
            logger.warning("watch_notify: channel %s failed for watch %s: %s", channel.id, watch.id, exc)


def _project_email_message_for(event: FileWatchEvent) -> str:
    parts = [f"Fichier détecté et importé : {event.file_name} ({event.rows_imported or 0} ligne(s))."]
    if event.pipeline_triggered:
        parts.append(f"Pipeline relancé automatiquement (run #{event.pipeline_run_id}).")
    elif event.pipeline_trigger_error:
        parts.append(f"Relance automatique du pipeline échouée : {event.pipeline_trigger_error}")
    return " ".join(parts)


def notify_project_email(db: Session, watch: FileWatch, fi: FileImport, project: MedallionProject | None, events: list[FileWatchEvent]) -> None:
    """§7 — the project's own dedicated alert recipient (`project.watch_alert_email`), fired on
    every successful detection/import this tick, independent of notify_events above (which only
    ever covers incidents, never a plain "imported"). Direct send_email — no NotificationChannel,
    no encrypted config, just the one plain address on the project."""
    if project is None or not project.watch_alert_email:
        return
    imported_events = [e for e in events if e.outcome.value == "imported"]
    if not imported_events:
        return
    lines = "".join(f"<li>{_project_email_message_for(e)}</li>" for e in imported_events)
    subject = f"Data Plateforme — {project.name} : fichier détecté"
    body = f"<p>Surveillance <b>{watch.name}</b> (projet <b>{project.name}</b>) :</p><ul>{lines}</ul>"
    send_email(project.watch_alert_email, subject, body)
