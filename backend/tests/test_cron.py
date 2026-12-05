"""Module 21 étape 7 §a.1 — garde-fou pour le moteur cron minute-par-minute (aucun test
n'existait avant cette étape, ni pour la SLA existante (`file_watch.py::check_sla`) ni pour le
nouveau scheduler domaine/Master Flow). Écrit AVANT l'extraction de `file_watch.py` vers le
nouveau `app/services/cron.py` pour fixer le comportement actuel, rejoué après pour confirmer
zéro régression — seul l'import change, aucune ligne de logique n'est réécrite.

Usage : .venv/Scripts/python.exe tests/test_cron.py   (depuis backend/)
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services import cron  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))


def dt(y, m, d, h, mi):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


# --- validate_cron_expr ---
try:
    cron.validate_cron_expr("*/15 8-18 * * 1-5")
    check("validate_cron_expr accepte une expression valide", True)
except ValueError:
    check("validate_cron_expr accepte une expression valide", False)

try:
    cron.validate_cron_expr("* * * *")
    check("validate_cron_expr rejette 4 champs", False)
except ValueError:
    check("validate_cron_expr rejette 4 champs", True)

try:
    cron.validate_cron_expr("99 * * * *")
    check("validate_cron_expr rejette une minute hors plage", False)
except ValueError:
    check("validate_cron_expr rejette une minute hors plage", True)

# --- cron_matches : * partout ---
check("* * * * * matche n'importe quel instant", cron.cron_matches("* * * * *", dt(2026, 12, 4, 13, 37)))

# --- cron_matches : horaire fixe quotidien ---
check("0 8 * * * matche 08:00", cron.cron_matches("0 8 * * *", dt(2026, 12, 4, 8, 0)))
check("0 8 * * * ne matche pas 08:01", not cron.cron_matches("0 8 * * *", dt(2026, 12, 4, 8, 1)))
check("0 8 * * * ne matche pas 07:00", not cron.cron_matches("0 8 * * *", dt(2026, 12, 4, 7, 0)))

# --- step sur minute (0-indexé) ---
check("*/15 * * * * matche :00/:15/:30/:45", all(
    cron.cron_matches("*/15 * * * *", dt(2026, 12, 4, 10, m)) for m in (0, 15, 30, 45)
))
check("*/15 * * * * ne matche pas :05", not cron.cron_matches("*/15 * * * *", dt(2026, 12, 4, 10, 5)))

# --- step sur jour-du-mois (1-indexé) : */2 doit donner 1,3,5,7... jamais 0 ---
check("1 0 */2 * * matche le 1er du mois", cron.cron_matches("0 0 */2 * *", dt(2026, 12, 1, 0, 0)))
check("1 0 */2 * * ne matche pas le 2 du mois", not cron.cron_matches("0 0 */2 * *", dt(2026, 12, 2, 0, 0)))
check("1 0 */2 * * matche le 3 du mois", cron.cron_matches("0 0 */2 * *", dt(2026, 12, 3, 0, 0)))

# --- step sur mois (1-indexé) : */3 -> janvier, avril, juillet, octobre ---
check("0 0 1 */3 * matche janvier", cron.cron_matches("0 0 1 */3 *", dt(2026, 1, 1, 0, 0)))
check("0 0 1 */3 * ne matche pas février", not cron.cron_matches("0 0 1 */3 *", dt(2026, 2, 1, 0, 0)))
check("0 0 1 */3 * matche avril", cron.cron_matches("0 0 1 */3 *", dt(2026, 4, 1, 0, 0)))

# --- jour de semaine : conversion Python Mon=0..Sun=6 -> cron Sun=0..Sat=6 ---
# 2026-12-04 est un vendredi (cron dow=5) ; 2026-12-06 est un dimanche (cron dow=0).
check("1-5 (lun-ven) matche vendredi 2026-12-04", cron.cron_matches("* * * * 1-5", dt(2026, 12, 4, 0, 0)))
check("1-5 (lun-ven) ne matche pas dimanche 2026-12-06", not cron.cron_matches("* * * * 1-5", dt(2026, 12, 6, 0, 0)))
check("0 (dimanche cron) matche dimanche 2026-12-06", cron.cron_matches("* * * * 0", dt(2026, 12, 6, 0, 0)))

# --- last_cron_slot / next_cron_slot ---
last = cron.last_cron_slot("0 8 * * *", dt(2026, 12, 4, 9, 0))
check("last_cron_slot trouve le créneau du jour avant 09:00", last == dt(2026, 12, 4, 8, 0), str(last))

nxt = cron.next_cron_slot("0 8 * * *", dt(2026, 12, 4, 9, 0))
check("next_cron_slot trouve le créneau du lendemain après 09:00", nxt == dt(2026, 12, 5, 8, 0), str(nxt))

check("CRON_SEARCH_DAYS exposé publiquement", cron.CRON_SEARCH_DAYS == 35)

# --- presets schedule.validate_schedule (étape 7 §a — domaine/Master Flow) ---
check("@daily matche minuit", cron.cron_matches("@daily", dt(2026, 12, 4, 0, 0)))
check("@daily ne matche pas 00:01", not cron.cron_matches("@daily", dt(2026, 12, 4, 0, 1)))
check("@hourly matche chaque heure pile", cron.cron_matches("@hourly", dt(2026, 12, 4, 13, 0)))
check("@weekly matche dimanche minuit", cron.cron_matches("@weekly", dt(2026, 12, 6, 0, 0)))
check("@weekly ne matche pas lundi minuit", not cron.cron_matches("@weekly", dt(2026, 12, 7, 0, 0)))

print()
if failures:
    print(f"{len(failures)} échec(s) : {failures}")
    sys.exit(1)
print("Tous les contrôles sont passés.")
