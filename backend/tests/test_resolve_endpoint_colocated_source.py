"""Correctif réseau — `medallion_deploy._resolve_endpoint` ne réécrivait l'hôte en alias Docker
interne (`postgres-standalone`/`minio`) que pour les sources `origin=platform` de la même stack.
Diagnostiqué en direct le 08/12 sur `erasmus_golden_record_v2` (projet 42) : une source
`origin=external` ("erasmusDB") physiquement sur le MÊME serveur/port que le Postgres platform
de sa propre stack (confirmé par SSH : les 5 conteneurs Airflow de la stack n'atteignent jamais
l'IP LAN brute du serveur — hairpin NAT Docker classique — mais atteignent tous
`postgres-standalone:5432` sans problème) voyait malgré tout son IP brute poussée vers Airflow,
qui timeoutait alors systématiquement sur ses tâches d'ingestion.

`_resolve_endpoint` reconnaît désormais toute source dont le `(host, port)` coïncide avec celui
du Postgres/MinIO platform de la stack cible — pas seulement la source platform elle-même — et
la fait résoudre vers le même alias interne, sans jamais toucher `source.host`/`.port` tels que
lus par le backend (toujours l'IP brute, qu'il atteint directement).

Pas de pytest dans ce dépôt — script autonome, même patron `check()` que les autres.

Usage : .venv/Scripts/python.exe tests/test_resolve_endpoint_colocated_source.py   (depuis backend/)
"""
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.security import encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.infra_stack import InfraStack  # noqa: E402
from app.models.server import AuthMethod, Server  # noqa: E402
from app.models.server import Environment as ServerEnvironment  # noqa: E402
from app.services.airflow_instances import AirflowConfig, DeployTarget  # noqa: E402
from app.services.medallion_deploy import _resolve_endpoint  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()


def _target(is_platform: bool, stack_id: int | None) -> DeployTarget:
    airflow = AirflowConfig(base_url="http://airflow.invalid", username="x", password="x", verify_tls=False)
    return DeployTarget(
        airflow=airflow, ssh_host="ssh.invalid", ssh_port=22, ssh_user="x", ssh_auth_method="password", ssh_secret="x",
        dags_dir="/dags", dbt_dir="/dbt", plugins_dir="/plugins", dbt_bin="dbt", is_platform=is_platform, stack_id=stack_id,
    )


try:
    server = Server(
        name=f"server-{suffix}", hostname="192.168.20.10", ssh_user="x", auth_method=AuthMethod.password,
        secret_encrypted=encrypt_secret("pw"), environment=ServerEnvironment.dev,
    )
    db.add(server)
    db.flush()
    stack = InfraStack(server_id=server.id, name=f"stack-{suffix}", services={})
    db.add(stack)
    db.flush()
    STACK_ID = stack.id

    platform_pg = DataSource(
        name=f"platform-pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.platform, stack_id=STACK_ID,
        host="192.168.20.10", port=5432, database_name="dataplateforme", username="x", secret_encrypted=encrypt_secret("pw"),
    )
    colocated_external_pg = DataSource(
        name=f"erasmusdb-like-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, stack_id=None,
        host="192.168.20.10", port=5432, database_name="erasmus", username="x", secret_encrypted=encrypt_secret("pw"),
    )
    other_external_pg = DataSource(
        name=f"other-external-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, stack_id=None,
        host="192.168.40.40", port=5432, database_name="other", username="x", secret_encrypted=encrypt_secret("pw"),
    )
    platform_minio = DataSource(
        name=f"platform-minio-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.platform, stack_id=STACK_ID,
        host="192.168.20.10", port=9000, database_name=None, username="x", secret_encrypted=encrypt_secret("pw"),
    )
    db.add_all([platform_pg, colocated_external_pg, other_external_pg, platform_minio])
    db.commit()

    platform_target = _target(is_platform=True, stack_id=STACK_ID)
    external_target = _target(is_platform=False, stack_id=None)

    check(
        "source externe co-localisée (même host:port que le Postgres platform) -> alias interne",
        _resolve_endpoint(db, colocated_external_pg, platform_target) == ("postgres-standalone", 5432),
    )
    check(
        "la source platform elle-même continue de résoudre vers l'alias interne (non-régression)",
        _resolve_endpoint(db, platform_pg, platform_target) == ("postgres-standalone", 5432),
    )
    check(
        "une source externe sur un AUTRE host:port garde son host:port brut, inchangée",
        _resolve_endpoint(db, other_external_pg, platform_target) == ("192.168.40.40", 5432),
    )
    check(
        "MinIO platform co-localisé -> alias interne 'minio'",
        _resolve_endpoint(db, platform_minio, platform_target) == ("minio", 9000),
    )
    check(
        "un Airflow EXTERNE (is_platform=False) n'est jamais co-localisé, même host:port identique",
        _resolve_endpoint(db, colocated_external_pg, external_target) == ("192.168.20.10", 5432),
    )
    check(
        "une stack platform SANS Postgres platform enregistré ne réécrit rien (fallback sûr)",
        _resolve_endpoint(db, colocated_external_pg, _target(is_platform=True, stack_id=STACK_ID - 1)) == ("192.168.20.10", 5432),
    )

finally:
    print("--- nettoyage ---")
    db.rollback()
    g = globals()
    source_names = [g[name].name for name in ("platform_pg", "colocated_external_pg", "other_external_pg", "platform_minio") if name in g]
    if source_names:
        db.query(DataSource).filter(DataSource.name.in_(source_names)).delete(synchronize_session=False)
    if "stack" in g:
        db.query(InfraStack).filter(InfraStack.id == g["stack"].id).delete(synchronize_session=False)
    if "server" in g:
        db.query(Server).filter(Server.id == g["server"].id).delete(synchronize_session=False)
    db.commit()
    db.close()

print()
if failures:
    print(f"{len(failures)} échec(s) : {failures}")
    sys.exit(1)
print("Tous les contrôles sont passés.")
