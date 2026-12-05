"""Module 21 étape 9 — imports : dupliquer, blocage de suppression si référencé par un flux,
sauvegarde + rétention.

Deux familles de cas :
- `POST /api/imports/{id}/duplicate` et le blocage 409 de `DELETE /api/imports/{id}` passent par
  `fastapi.testclient.TestClient` sur la vraie app (même patron que test_medallion_flows_api.py) —
  routes HTTP réelles, DB locale réelle.
- La politique de sauvegarde/rétention (`file_import_service._apply_backup_policy`/
  `_purge_old_backups`) est exercée directement en appel de service (même esprit que
  test_domain_resume.py) avec un faux client MinIO en mémoire (monkeypatch de
  `file_import_service.connections._minio_client`) — aucun MinIO réel requis, déterministe.

Usage : .venv/Scripts/python.exe tests/test_import_duplicate_backup.py   (depuis backend/)
"""
import hashlib
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.security import create_access_token, encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.file_import import FileImport, FileImportBackup, FileImportFormat, FileImportStatus, FileImportWriteMode  # noqa: E402
from app.models.flow import Flow, FlowNode, FlowNodeKind, FlowScope  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.services import connections, file_import as file_import_service  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))


class _FakeMinioObject:
    def __init__(self, data: bytes):
        self._data = data

    def read(self):
        return self._data

    def close(self):
        pass

    def release_conn(self):
        pass


class FakeMinioClient:
    """In-memory stand-in for minio.Minio — only the 3 calls _apply_backup_policy/
    _purge_old_backups actually make."""

    def __init__(self):
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, bucket, object_name, stream, length):
        self.objects[(bucket, object_name)] = stream.read()

    def get_object(self, bucket, object_name):
        return _FakeMinioObject(self.objects[(bucket, object_name)])

    def remove_object(self, bucket, object_name):
        self.objects.pop((bucket, object_name), None)


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()
client = TestClient(app)

try:
    user = User(name="M21 Étape 9 Test", email=f"m21-etape9-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    archive_src = DataSource(name=f"archive-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="x", secret_encrypted=encrypt_secret("pw"))
    target_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="x", username="x", secret_encrypted=encrypt_secret("pw"))
    backup_src = DataSource(name=f"backup-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3-backup.invalid", port=9000, database_name=None, username="x", secret_encrypted=encrypt_secret("pw"))
    db.add_all([archive_src, target_src, backup_src])
    db.flush()

    token = create_access_token(str(user.id), user.role.value)
    headers = {"Authorization": f"Bearer {token}"}

    # --- Cas A : dupliquer puis supprimer la copie ---
    fi = FileImport(
        name=f"Import A {suffix}", imported_by=user.id, source_file_name="a.csv", file_size=10,
        checksum="x", archive_source_id=archive_src.id, archive_path=f"bucket/imports/1/a.csv",
        format=FileImportFormat.csv, format_options={}, column_mapping=[{"source_name": "c1", "target_name": "c1", "target_type": "text", "include": True}],
        target_source_id=target_src.id, target_schema="imports", target_table=f"t_a_{suffix}",
        write_mode=FileImportWriteMode.create, status=FileImportStatus.imported,
    )
    db.add(fi)
    db.commit()

    resp = client.post(f"/api/imports/{fi.id}/duplicate", headers=headers)
    check("duplicate: 201", resp.status_code == 201, str(resp.text))
    dup = resp.json() if resp.status_code == 201 else {}
    check("duplicate: nom suffixé", dup.get("name") == f"{fi.name} (copie)", dup.get("name"))
    check("duplicate: table cible suffixée", dup.get("target_table") == f"t_a_{suffix}_copie", dup.get("target_table"))
    check("duplicate: statut awaiting_validation", dup.get("status") == "awaiting_validation", dup.get("status"))
    check("duplicate: même archive_path", dup.get("archive_path") == fi.archive_path)
    check("duplicate: row_count réinitialisé", dup.get("row_count") is None)

    dup_id = dup.get("id")
    resp = client.delete(f"/api/imports/{dup_id}", headers=headers)
    check("delete copie: 204", resp.status_code == 204, str(resp.text))
    check("delete copie: disparue en base", db.get(FileImport, dup_id) is None)

    # --- Cas B : suppression bloquée si référencée par un flux ---
    project = MedallionProject(name=f"ProjB {suffix}", owner_id=user.id, dbt_project_name=f"projb_{suffix}", has_pending_changes=False)
    db.add(project)
    db.flush()
    dataset = MedallionDataset(project_id=project.id, layer=MedallionLayer.bronze, name=f"ds_b_{suffix}", source_id=fi.target_source_id, source_object=f"{fi.target_schema}.{fi.target_table}")
    db.add(dataset)
    db.flush()
    flow = Flow(project_id=project.id, scope=FlowScope.child, name=f"canvas_b_{suffix}")
    db.add(flow)
    db.flush()
    node = FlowNode(flow_id=flow.id, kind=FlowNodeKind.DATASET, dataset_id=dataset.id, is_ghost=False)
    db.add(node)
    db.commit()

    resp = client.delete(f"/api/imports/{fi.id}", headers=headers)
    check("delete référencé: 409", resp.status_code == 409, str(resp.text))
    check("delete référencé: toujours en base", db.get(FileImport, fi.id) is not None)

    # Suppression du projet uniquement : flow/node/dataset n'ont pas de relationship() ORM
    # déclarée sur ces modèles (colonnes pures), donc SQLAlchemy ne connaît ces liens QUE via le
    # ON DELETE CASCADE Postgres — les supprimer explicitement en plus provoquerait une double
    # suppression dans le même flush (la cascade DB les a déjà effacés avant que SQLAlchemy
    # n'émette son propre DELETE pour ces objets).
    db.delete(project)
    db.commit()

    resp = client.delete(f"/api/imports/{fi.id}", headers=headers)
    check("delete après retrait du flux: 204", resp.status_code == 204, str(resp.text))

    # --- Cas C : sauvegarde + rétention (service direct, MinIO en mémoire) ---
    original_minio_client = connections._minio_client
    fake_client = FakeMinioClient()
    connections._minio_client = lambda *a, **kw: fake_client
    try:
        fi2 = FileImport(
            name=f"Import C {suffix}", imported_by=user.id, source_file_name="c.csv", file_size=5,
            archive_source_id=archive_src.id, archive_path=f"archive-bucket/imports/2/c.csv",
            format=FileImportFormat.csv, format_options={}, column_mapping=[],
            target_source_id=target_src.id, target_schema="imports", target_table=f"t_c_{suffix}",
            write_mode=FileImportWriteMode.append, status=FileImportStatus.imported,
            backup_enabled=True, backup_connection_id=backup_src.id, backup_prefix="bk", backup_retention=5,
        )
        db.add(fi2)
        db.commit()

        for i in range(6):
            payload = f"contents-{i}".encode()
            fi2.checksum = hashlib.sha256(payload).hexdigest()
            db.commit()
            file_import_service._apply_backup_policy(db, fi2, payload)

        rows = db.query(FileImportBackup).filter(FileImportBackup.file_import_id == fi2.id).order_by(FileImportBackup.occurred_at.asc(), FileImportBackup.id.asc()).all()
        check("backup: retention=5 -> 5 lignes survivantes", len(rows) == 5, f"{len(rows)} lignes")
        check("backup: la plus ancienne (contents-0) a été purgée", all("contents-0" not in (r.backup_path or "") for r in rows))
        check("backup: objets MinIO réellement purgés en mémoire", len(fake_client.objects) == 5, str(len(fake_client.objects)))

        # vérification échouée (checksum ne correspond jamais) -> aucune ligne ajoutée, aucune purge
        before = db.query(FileImportBackup).filter(FileImportBackup.file_import_id == fi2.id).count()
        fi2.checksum = "never-matches"
        db.commit()
        file_import_service._apply_backup_policy(db, fi2, b"contents-bad")
        after = db.query(FileImportBackup).filter(FileImportBackup.file_import_id == fi2.id).count()
        check("backup: vérification échouée -> aucune ligne ajoutée", after == before, f"{before} -> {after}")

        db.query(FileImportBackup).filter(FileImportBackup.file_import_id == fi2.id).delete()
        db.delete(fi2)
        db.commit()
    finally:
        connections._minio_client = original_minio_client

finally:
    db.query(FileImportBackup).filter(FileImportBackup.file_import_id.in_(
        db.query(FileImport.id).filter(FileImport.name.like(f"%{suffix}%"))
    )).delete(synchronize_session=False)
    db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.name.like(f"%{suffix}%")))).delete(synchronize_session=False)
    db.query(Flow).filter(Flow.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(MedallionDataset).filter(MedallionDataset.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(MedallionProject).filter(MedallionProject.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(FileImport).filter(FileImport.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(DataSource).filter(DataSource.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(User).filter(User.email.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.commit()
    db.close()

print()
if failures:
    print(f"{len(failures)} échec(s) : {failures}")
    sys.exit(1)
print("Tous les contrôles sont passés.")
