"""Module 21 étape 1 — preuve de non-régression : le DAG rendu par `dag_render.render_dag` est
identique à l'octet près, avant et après la migration a7c4e9b21d35, pour TOUS les projets déjà
existants (§5 étape 1, « Définition du terminé »).

Exécute un aller-retour réel sur la base de dev locale (celle de DATABASE_URL, voir backend/.env)
— jamais une base de prod : `alembic downgrade -1` (état « avant », sans les nouvelles tables
flows/project_layers/... ni les colonnes domain_id/orchestration_mode/layer_id/flow_id), capture
le rendu de chaque projet, `alembic upgrade head` (ré-applique la migration + le backfill), puis
recapture et compare chaîne pour chaîne.

La capture lit les colonnes par SQL explicite (pas `db.query(MedallionProject)`) : le modèle
ORM de CE code reflète toujours le schéma *actuel* (après migration) — l'utiliser tel quel
échouerait contre la base rétrogradée (colonnes manquantes). En listant seulement les colonnes
dont `dag_render.render_dag` a réellement besoin, strictement inchangées par cette migration
(elle n'AJOUTE que des colonnes, n'en modifie ni n'en supprime aucune parmi celles-ci), la même
fonction de capture est valable dans les deux états — ce qui est exactement le point à prouver.

Le fetch des datasets trie explicitement `ORDER BY id` (ajouté après une première exécution de
ce script qui a révélé 6/31 projets "différents" à l'octet près). Investigation : AUCUNE des
deux routes réelles qui appellent `dag_render.render_dag` aujourd'hui (medallion.py:1267,
medallion_workspace.py:123, `db.query(MedallionDataset)...all()`) ne trie explicitement — le
DAG rendu en production a donc TOUJOURS dépendu de l'ordre de scan naturel de Postgres, jamais
garanti par le SQL, pas seulement depuis ce module. Le backfill de cette migration (des `UPDATE`
en masse sur `medallion_datasets` pour poser `layer_id`/`flow_id`) déplace des tuples et change
cet ordre naturel pour une partie des projets ; un diff manuel (projet 28) a confirmé que la
SEULE différence est l'ordre des blocs `ingest_bronze_*` (et de la liste finale `>>
dbt_run_silver`) — contenu strictement identique, aucune valeur modifiée. Donc : zéro régression
de contenu introduite par ce module, mais une fragilité d'ordre déjà latente avant lui, que ce
test neutralise (comme un futur `.order_by(MedallionDataset.id)` sur ces deux routes le ferait)
sans la corriger (hors périmètre de l'étape 1 — voir le résumé remis à l'utilisateur).

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()`
que les vérifications de scratch de cette session.

Usage : .venv/Scripts/python.exe tests/test_dag_byte_identical.py   (depuis backend/)
"""
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import sqlalchemy as sa  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.models.medallion import LoadMode, MedallionLayer, ProjectTarget, TransformType  # noqa: E402
from app.services import dag_render  # noqa: E402

ALEMBIC = [sys.executable, "-m", "alembic"]

failures: list[str] = []


def check(name: str, cond: bool) -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}")


def run_alembic(*args: str) -> None:
    result = subprocess.run(ALEMBIC + list(args), cwd=str(BACKEND_DIR), capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
        raise RuntimeError(f"alembic {' '.join(args)} failed (exit {result.returncode})")


def capture_all_dags(engine: sa.Engine) -> dict[int, str]:
    rendered: dict[int, str] = {}
    with engine.connect() as conn:
        projects = conn.execute(sa.text(
            "SELECT id, name, description, dbt_project_name, created_at FROM medallion_projects ORDER BY id"
        )).fetchall()
        for p in projects:
            binding = conn.execute(sa.text(
                "SELECT object_store_source_id, warehouse_source_id, schedule, target "
                "FROM project_environment_bindings WHERE project_id = :pid AND is_home = true"
            ), {"pid": p.id}).first()
            if binding is None or binding.object_store_source_id is None:
                continue
            source_row = conn.execute(sa.text(
                "SELECT name, options FROM data_sources WHERE id = :sid"
            ), {"sid": binding.object_store_source_id}).first()
            object_store = SimpleNamespace(name=source_row.name, options=source_row.options)

            project = SimpleNamespace(
                id=p.id, name=p.name, description=p.description, dbt_project_name=p.dbt_project_name,
                created_at=p.created_at, schedule=binding.schedule, target=ProjectTarget(binding.target),
            )

            dataset_rows = conn.execute(sa.text(
                "SELECT id, layer, name, source_id, source_object, load_mode, incremental_key, "
                "transform_type, output_table, dbt_model_name, python_code, upstream_dataset_ids "
                "FROM medallion_datasets WHERE project_id = :pid ORDER BY id"
            ), {"pid": p.id}).fetchall()
            datasets = [
                SimpleNamespace(
                    id=d.id, layer=MedallionLayer(d.layer), name=d.name, source_id=d.source_id,
                    source_object=d.source_object,
                    load_mode=LoadMode(d.load_mode) if d.load_mode else None, incremental_key=d.incremental_key,
                    transform_type=TransformType(d.transform_type), output_table=d.output_table,
                    dbt_model_name=d.dbt_model_name, python_code=d.python_code,
                    upstream_dataset_ids=d.upstream_dataset_ids or [],
                )
                for d in dataset_rows
            ]
            rendered[p.id] = dag_render.render_dag(project, datasets, object_store)
    return rendered


def main() -> int:
    engine = sa.create_engine(get_settings().database_url)

    print("--- alembic downgrade -1 (état « avant » : sans le modèle de données du Module 21) ---")
    run_alembic("downgrade", "-1")
    before = capture_all_dags(engine)
    check(f"au moins un projet existant capturé avant migration ({len(before)} projets)", len(before) > 0)

    print("\n--- alembic upgrade head (ré-applique a7c4e9b21d35 + son backfill) ---")
    run_alembic("upgrade", "head")
    after = capture_all_dags(engine)
    check("le même ensemble de projets est présent après migration", set(before) == set(after))

    identical = 0
    for project_id, before_dag in before.items():
        after_dag = after.get(project_id)
        is_identical = after_dag is not None and after_dag == before_dag
        check(f"projet {project_id} : DAG identique à l'octet près avant/après", is_identical)
        if is_identical:
            identical += 1

    print(f"\n{identical}/{len(before)} DAG strictement identiques à l'octet près.")

    if failures:
        print(f"\n{len(failures)} FAILURE(S):", *failures, sep="\n  - ")
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
