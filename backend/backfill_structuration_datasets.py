"""Réorganisation Erasmus / §0 — backfill ponctuel, pas une migration Alembic (CLAUDE.md
interdit d'importer app.* dans une migration ; ce script, lui, utilise l'ORM librement comme
seed.py).

update_dataset_structuration matérialise désormais 01_unpacked_<name>/02_typed_<name> comme de
vraies lignes MedallionDataset/FlowNode à chaque sauvegarde de contrat — mais un contrat déjà
sauvegardé AVANT ce correctif n'a jamais rejoué cette sauvegarde, donc n'a encore aucune ligne
réelle (toujours synthétisé côté client dans Lignée complète, toujours absent de Flows). Ce
script rejoue, pour chaque contrat déjà validé, exactement ce que la route PUT fait pour les
deux lignes — sans retoucher le warehouse (les tables existent déjà depuis le save original).

Idempotent : relancer ne crée rien de plus (upsert_dataset_internal est par nom).

Usage : .venv/Scripts/python.exe backfill_structuration_datasets.py   (depuis backend/)
"""
from app.db.session import SessionLocal
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, Materialization, TransformType
from app.models.payload_structuration import PayloadStructuration
from app.schemas.medallion import DatasetCreate
from app.services import payload_structure
from app.services.medallion_crud import upsert_dataset_internal


def main():
    db = SessionLocal()
    try:
        rows = db.query(PayloadStructuration).filter(PayloadStructuration.contract_hash.isnot(None)).all()
        print(f"{len(rows)} contrat(s) de structuration validé(s) trouvé(s).")
        done = 0
        for row in rows:
            bronze = db.get(MedallionDataset, row.dataset_id)
            if bronze is None or bronze.layer != MedallionLayer.bronze:
                print(f"  - contrat {row.id} : dataset bronze {row.dataset_id} introuvable, ignoré.")
                continue
            project = db.get(MedallionProject, bronze.project_id)
            if project is None:
                print(f"  - contrat {row.id} : projet {bronze.project_id} introuvable, ignoré.")
                continue
            try:
                rendered = payload_structure.render_unpacked_typed_models(row.column_mapping, bronze.name)
            except payload_structure.PayloadStructureError as exc:
                print(f"  - {project.name} / {bronze.name} : contrat invalide ({exc}), ignoré.")
                continue

            unpacked = upsert_dataset_internal(db, project, DatasetCreate(
                layer=MedallionLayer.silver, name=f"01_unpacked_{bronze.name}",
                dbt_model_name=f"01_unpacked_{bronze.name}", materialization=Materialization.table,
                transform_type=TransformType.dbt, sql=rendered["unpacked_sql"], upstream_dataset_ids=[bronze.id],
            ))
            upsert_dataset_internal(db, project, DatasetCreate(
                layer=MedallionLayer.silver, name=f"02_typed_{bronze.name}",
                dbt_model_name=f"02_typed_{bronze.name}", materialization=Materialization.table,
                transform_type=TransformType.dbt, sql=rendered["typed_sql"], upstream_dataset_ids=[unpacked.id],
            ))
            print(f"  - {project.name} / {bronze.name} : OK")
            done += 1
        db.commit()
        print(f"Terminé : {done}/{len(rows)} contrat(s) backfillé(s).")
    finally:
        db.close()


if __name__ == "__main__":
    main()
