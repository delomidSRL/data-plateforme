"""Module 21 étape 7 §a.1 — moteur cron minute-par-minute, extrait tel quel de
`file_watch.py` (§6.3, où il servait uniquement la SLA d'arrivée) pour être réutilisé par le
nouveau scheduler domaine/Master Flow (`app/services/scheduler.py`). Aucune ligne de logique
n'est réécrite ici — seuls les noms deviennent publics ; voir `backend/tests/test_cron.py` pour
le garde-fou de non-régression écrit avant ce déplacement.

Pas de dépendance croniter/cron (§1 "aucune dépendance nouvelle") — cron a une granularité de
1 minute, donc une recherche minute-par-minute bornée est simple, correcte et assez rapide pour
une boucle de fond (quelques dizaines de milliers de comparaisons de champs, pas de l'I/O).
"""
from datetime import datetime, timedelta

CRON_SEARCH_DAYS = 35

# services/schedule.py::validate_schedule accepte ces 3 presets (délégués à Airflow tel quel
# côté binding.schedule, qui les comprend nativement) — ce moteur, lui, n'entend que du cron à
# 5 champs : toute valeur écrite via validate_schedule (domaine/Master Flow, étape 7) doit donc
# être résolue vers son équivalent cron avant toute comparaison.
_PRESETS = {"@hourly": "0 * * * *", "@daily": "0 0 * * *", "@weekly": "0 0 * * 0"}


def _resolve_preset(cron_expr: str) -> str:
    return _PRESETS.get(cron_expr.strip(), cron_expr)


def _cron_field_matches(field: str, value: int, field_min: int) -> bool:
    """`field_min` compte pour un `*/N` nu : minute/heure/jour-de-semaine commencent à 0, mais
    jour-du-mois et mois commencent à 1 — `*/2` sur le mois veut dire 1,3,5,7,9,11, jamais
    0,2,4... qui n'est même pas un mois valide. Se tromper ici décale silencieusement tout
    calendrier basé sur un step pour jour-du-mois/mois, donc passé explicitement plutôt que
    supposé."""
    for part in field.split(","):
        if part == "*":
            return True
        if "/" in part:
            base, _, step_s = part.partition("/")
            step = int(step_s)
            if base == "*":
                start, end = field_min, None
            elif "-" in base:
                start, end = map(int, base.split("-"))
            else:
                start, end = int(base), None
            if value < start or (end is not None and value > end):
                continue
            if (value - start) % step == 0:
                return True
        elif "-" in part:
            lo, hi = map(int, part.split("-"))
            if lo <= value <= hi:
                return True
        else:
            if int(part) == value:
                return True
    return False


def validate_cron_expr(cron_expr: str) -> None:
    """Validation à la création/l'édition : une valeur malformée ne lèverait jamais plus tard
    (un champ invalide ne matche simplement jamais, last_cron_slot/next_cron_slot renvoient
    silencieusement None après une recherche de 35 jours) — donc ce qui serait sinon accepté
    silencieusement et ne se déclencherait simplement jamais."""
    parts = cron_expr.split()
    if len(parts) != 5:
        raise ValueError(f"Cron invalide : « {cron_expr} » — 5 champs attendus (minute heure jour mois jour_semaine), {len(parts)} trouvé(s).")
    ranges = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
    for field, (lo, hi) in zip(parts, ranges):
        for part in field.split(","):
            base = part.split("/")[0]
            for sub in ([base] if base == "*" else base.split("-")):
                if sub == "*":
                    continue
                if not sub.lstrip("-").isdigit() or not (lo <= int(sub) <= hi):
                    raise ValueError(f"Cron invalide : valeur « {sub} » hors de la plage [{lo}, {hi}] dans « {cron_expr} ».")


def cron_matches(cron_expr: str, dt: datetime) -> bool:
    parts = _resolve_preset(cron_expr).split()
    if len(parts) != 5:
        return False
    minute, hour, dom, month, dow = parts
    cron_dow = (dt.weekday() + 1) % 7  # Python Mon=0..Sun=6 -> cron Sun=0..Sat=6
    return (
        _cron_field_matches(minute, dt.minute, 0) and _cron_field_matches(hour, dt.hour, 0)
        and _cron_field_matches(dom, dt.day, 1) and _cron_field_matches(month, dt.month, 1)
        and _cron_field_matches(dow, cron_dow, 0)
    )


def last_cron_slot(cron_expr: str, before: datetime) -> datetime | None:
    candidate = before.replace(second=0, microsecond=0)
    limit = candidate - timedelta(days=CRON_SEARCH_DAYS)
    while candidate >= limit:
        if cron_matches(cron_expr, candidate):
            return candidate
        candidate -= timedelta(minutes=1)
    return None


def next_cron_slot(cron_expr: str, after: datetime) -> datetime | None:
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = candidate + timedelta(days=CRON_SEARCH_DAYS)
    while candidate <= limit:
        if cron_matches(cron_expr, candidate):
            return candidate
        candidate += timedelta(minutes=1)
    return None
