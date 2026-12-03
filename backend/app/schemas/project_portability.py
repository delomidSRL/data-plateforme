from pydantic import BaseModel, Field

from app.models.medallion import LoadMode, Materialization, MedallionLayer, TransformType

# Bundle format for moving one medallion project between platform deployments ("Exporter" /
# "Importer un projet"). Real database ids never survive a move (the target deployment has its
# own id space entirely) — every cross-reference inside the bundle uses a bundle-local sequential
# id instead, remapped to real ids only once each dataset is actually (re)created on import.


class ExportedDataset(BaseModel):
    local_id: int
    layer: MedallionLayer
    name: str
    load_mode: LoadMode | None = None
    dbt_model_name: str | None = None
    sql: str | None = None
    materialization: Materialization | None = None
    transform_type: TransformType = TransformType.dbt
    upstream_local_ids: list[int] = Field(default_factory=list)
    description: str | None = None


class ExportedStructuration(BaseModel):
    dataset_local_id: int
    column_mapping: list[dict]


class ExportedMacro(BaseModel):
    name: str
    description: str | None = None
    definition: str


class ExportedDqFlag(BaseModel):
    flag_name: str
    category: str
    source_rule: str | None = None
    issue_type: str | None = None


class ExportedBronzeHint(BaseModel):
    """What the target deployment needs to (re)create this bronze entity's real data before
    the dataset itself can be created: the physical bronze table name every reference inside
    the bundle already assumes (dataset.name == bronze mirror table == FileImport.target_table,
    the same convention `_sources_yml` requires — see payload_structure.render_unpacked_typed_models),
    and, when still known, the original file name purely as a human hint in the re-upload wizard.

    `source_file_import_id`/`auto_transferable` — flow-copy feature, same-deployment copy only
    (never meaningful once a bundle has been saved to disk and re-uploaded on a DIFFERENT
    deployment, where this id wouldn't resolve to anything local): when the bronze entity's
    last import is still archived and was loaded in payload mode (the only mode that reloads
    synchronously with no human mapping-validation step), the backend fetches those archived
    bytes and replays the import against the destination itself — see
    project_portability._auto_copy_bronze_file_import — so the wizard never has to ask the user
    to re-upload the file by hand. `auto_transferable` is the pre-computed, re-validated-at-use
    verdict the wizard/preview can trust without re-deriving this eligibility logic itself;
    `source_file_import_id` is the internal token actually used server-side."""

    dataset_local_id: int
    target_table: str
    suggested_filename: str | None = None
    source_file_import_id: int | None = None
    auto_transferable: bool = False


class ProjectExportBundle(BaseModel):
    format_version: int = 1
    project_name: str
    dbt_project_name: str
    target: str
    description: str | None = None
    datasets: list[ExportedDataset]
    structurations: list[ExportedStructuration]
    macros: list[ExportedMacro]
    dq_flags: list[ExportedDqFlag]
    bronze_hints: list[ExportedBronzeHint]


class ProjectImportCommit(BaseModel):
    bundle: ProjectExportBundle
    project_name: str = Field(min_length=1, max_length=120)
    dbt_project_name: str = Field(min_length=1, max_length=120)
    object_store_source_id: int
    warehouse_source_id: int
    airflow_instance_id: int
    superset_instance_id: int | None = None


class BundleRenameRequest(BaseModel):
    """Flow-copy feature — resolves a 409 name collision (see
    project_portability._check_name_collisions/_check_cross_project_table_collisions)
    in-place instead of sending the user away to fix it by hand: renames one conflicting
    dataset INSIDE a not-yet-committed bundle and propagates that rename to every reference to
    it in the bundle's own SQL — see project_portability.rename_bundle_dataset. Stateless, no
    project/DB access, pure JSON in/out."""

    bundle: ProjectExportBundle
    layer: MedallionLayer
    old_name: str
    new_name: str = Field(min_length=1, max_length=120)
