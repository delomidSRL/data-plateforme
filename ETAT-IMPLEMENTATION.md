# État d'implémentation — Data Plateforme by Delomid IT (dépôt `dataplatformev2`)

> Établie le 2026-11-14, mise à jour le 2026-12-08 (Module 21 — extension sous-dossiers de
> l'explorateur de flux + auto-génération des arêtes de canvas depuis la lignée réelle + popup
> dataset au clic dans Flows, par-dessus le correctif pré-recette du 2026-12-05 points 1-5 +
> tâches de fin de correctif) à partir du code et de l'historique Git (191 commits, 2026-09-16 →
> 2026-12-03).
> Dernières images publiées : **backend 1.15.63 / frontend 1.15.68** (Docker Hub).
> Sert de référence commune entre les sessions Claude (chat) et Claude Code — voir aussi
> `CLAUDE.md` à la racine, qui pointe ici et vers les specs `module-*.md`.

## 1. Stack réellement en place

| Couche | Technologies |
|---|---|
| Control plane | FastAPI 0.115, SQLAlchemy 2.0, Alembic (51 migrations), psycopg3, Pydantic 2, PyJWT, argon2, Fernet (`cryptography`), paramiko (SSH), Jinja2 |
| Données | PostgreSQL (plateforme + warehouse), MinIO (S3), connecteurs Oracle (`oracledb`), MySQL (`PyMySQL`) |
| Pipelines | dbt-core 1.8.8 + dbt-postgres 1.8.2 **épinglés au control plane** (identiques à l'image Airflow), sqlglot 30 (validateur AST), pandas/openpyxl/lxml (import fichiers) |
| Orchestration / resti­tution | Apache Airflow 3.x (instances externes), Apache Superset (instances), Jupyter |
| IA | Endpoint OpenAI-compatible configuré par `.env` (`MISTRAL_BASE_URL/_API_KEY/_MODEL/_VERIFY_TLS/_TIMEOUT`) |
| Frontend | React 19, Vite, react-router 7, i18next (**fr / en / nl**), `@xyflow/react` + `dagre` (canvas lignée), Monaco (éditeur de code) |
| Déploiement | `docker-compose.prod.yml` (postgres + backend + frontend), images Docker Hub, guide `DEPLOIEMENT-CLIENT.md` (serveur Ubuntu vierge → plateforme en ligne) |

Volumes : ~26 400 lignes Python backend, ~16 200 lignes JS/JSX frontend, 202 endpoints REST, 23 routers, 70 services, 25 modèles SQLAlchemy.

## 2. Modules — spécifié vs implémenté

Numérotation réelle des fichiers de spec (⚠ le fichier `module-19-editeur-code-projet.md` porte encore le titre « Module 18 » à l'intérieur ; c'est bien le **Module 19**).

| Module | Spec | Implémentation | Code clé |
|---|---|---|---|
| 1–2 Serveurs, stacks, sources | spec complète | ✅ | `servers.py`, `stacks.py`, `sources.py`, `services/compose.py`, `deploy.py`, `ssh.py`, `stack_secrets.py`, templates `compose/*.j2` |
| 3 Médaillon + correctif planification | ✅ | ✅ | `medallion.py`, `medallion_crud.py`, `schedule.py`, `dag_render.py`, `templates/medallion/*.j2` |
| 4 Notebook Python / ML | ✅ | ✅ | `ml_templates.py`, `ml_transform.py.j2`, migration seed `patient_dedup_ml_template` |
| 5 Monitoring / qualité (drift, alertes, canaux) | ✅ | ✅ | `quality.py`, `quality_collector.py`, `quality_rules.py`, `quality_notify.py`, `monitor.py` |
| 6 Import fichiers + ext. payload/structuration + ext. File Watcher | ✅ | ✅ | `imports.py`, `file_import.py`, `schema_infer.py`, `payload_structure.py` (01_unpacked / 02_typed), `file_watch.py`, `watch_transport.py`, `watch_notify.py` |
| 7 Orchestrateur Airflow externe | ✅ | ✅ | `airflow_instances.py`, `airflow_api.py`, `airflow_preflight.py` |
| 8 Versionnement / restauration | ✅ | ✅ | `version_snapshot.py`, `version_diff.py`, `version_restore.py` |
| 9 Propriété / supervision admin | ✅ | ✅ | `medallion_admin.py`, `owner_id` |
| 10 Aperçu données canvas | ✅ | ✅ | `preview.py`, `silver_preview.py`, `DataPreviewPanel.jsx` |
| 11 Restitution Superset + export CSV gold | ✅ | ✅ | `superset_instances.py`, `superset_api.py`, `superset_publish.py`, `gold_export.py`, `export_log` |
| 12 Suggestion indicateurs / dashboard + annexe catalogue viz | ✅ | ✅ | `indicator_suggest.py`, `chart_catalog.py` + `chart_catalog.json`, `dashboard_specs` (+ `contract_version`) |
| 13 Agent génération pipeline + raffinage prompts | ✅ | ✅ | `medallion_agent.py`, `intent_mapping.py`, `pipeline_plan.py`, `pipeline_execute.py`, `ai_client.py`, `ai_json.py`, `semantic_annotations` |
| 14 Fiabilisation silver (relations, primitives gold) | ✅ | ✅ | `relationship_detect.py`, `source_relationships`, `sql_validator.py`, `gold_builder.py`, `join_builder.py`, `grain_check.py`, `gold_profile.py` |
| 15 Dossiers de projets | ✅ | ✅ | `medallion_folders.py` |
| 16 Qualité intrinsèque + ext. dbt-expectations/export | ✅ | ✅ (étape 1 auto-portante ; indicateurs contrat IA différés — voir docstring `quality_intrinsic.py`) | `quality_intrinsic.py`, `quality_contract.py`, `expectation_catalog.py/.json`, `dbt_test_renderer.py`, `dbt_export.py`, `dbt_test_materialization` |
| 17 Promotion dev → prod (bindings) | ✅ | ✅ + **sélecteur d'environnement dev/prod sur la fiche projet** (23/10) | `promotion.py`, `project_environment_binding`, `binding_source_mapping`, `medallion_dataset_binding_stats`, routes `/bindings/{env}/(build|run|run-selection)` |
| 18 Raffinage silver déclaratif par champ (03/04/05 + registre DQ) | ✅ | ✅ | `payload_structure.py` (03_standardized, 04_annotated, 05_validated/quarantine), `dq_flag_registry.py` (registre admin plateforme-wide), `StructurationPanel/Popup.jsx`, `builtinMacros.js` |
| 19 Éditeur de code projet (code-first, 5 étapes) | ✅ | ✅ étapes 1→5 (30/09–01/10) | `medallion_workspace.py`, `workspace.py`, `workspace_sync.py`, `workspace_merge.py`, `dbt_runner.py`, `jinja_guard.py`, `impact.py`, tables `project_files`, `project_file_conflicts`, `project_file_audit`, `CodeTab.jsx`, `ConflictsPanel.jsx` |
| 21 Flux modulaires, canvas imbriqués et orchestration inter-projets | ✅ (`module-21-flux-modulaires-orchestration.md`) | ✅ étapes 0→10 (05/12) + extension sous-dossiers de l'explorateur (07/12, non committée) | `models/flow.py` (+ `FlowFolder`), `services/flow_folders.py`, `models/file_import.py::FileImportBackup`, migrations `a7c4e9b21d35`/`b8e3f9a1c2d4`/`c8a2f0e6b913`/`d4f1b7a3c9e2`, `services/flow_graph.py`, `services/flow_crud.py`, `services/flow_params.py` (résolution/validation des paramètres de flux), `services/domain_orchestrator.py` (avancement des runs de domaine + cron domaine + reprise au nœud en échec), `services/scheduler.py` (cron Master Flow projet hors domaine), `services/cron.py` (moteur cron minute-par-minute extrait de `file_watch.py`, + presets `@hourly`/`@daily`/`@weekly`), `services/pipeline_trigger.py::trigger_scoped_run`/`_dag_run_url` (extrait de `medallion.py::_trigger_scoped_run` ; `logs_url` posé à chaque déclenchement), `services/run_scope.py` (`compute_flow_scope`), `services/dag_render.py` (`render_dag_for_project`/`render_dag_flows`), `templates/medallion/dag_flows.py.j2`, `services/file_import.py` (`duplicate_import`, `_apply_backup_policy`/`_purge_old_backups`), `services/file_watch.py` (post-traitement `delete`), `services/version_snapshot.py::_serialize_layers_and_flows`, `services/version_restore.py::_reconcile_flows`, `services/project_portability.py` (`_export_layers_and_flows`, `_materialize_bundle_flows`, `_check_name_collisions` étendu couches/flux), `api/routes/medallion_domains.py` (+ `POST /{did}/runs/{run_id}/resume`), `api/routes/file_watch.py` (cible de relance configurable + garde anti-boucle + `GET /resolve-target`), `api/routes/imports.py` (`POST /{id}/duplicate`, blocage 409 suppression référencée), `pages/medallion/flowWorkspace/FlowWorkspace.jsx` (+ `CopyCanvasModal.jsx`), `pages/medallion/flowWorkspace/FlowParamsModal.jsx`, `pages/medallion/flowWorkspace/FlowNodeBindingsModal.jsx`, `pages/medallion/DomainsList.jsx`, `pages/medallion/DomainDetail.jsx` (+ planification cron du domaine, arbre des tentatives, Gantt inline, bouton Reprendre), `pages/medallion/ProjectDetail.jsx` (+ planification cron du Master Flow), `pages/medallion/RunsTab.jsx` (+ lien logs Airflow), `pages/medallion/ImportProjectWizard.jsx`/`CopyFlowToExistingProjectModal.jsx` (+ reconnexion guidée des alias), `pages/medallion/BundleConflictResolver.jsx` (généralisé couches/flux), `pages/medallion/ConnectionMappingFields.jsx`, `pages/imports/WatchCreateDrawer.jsx` (sélecteur de cible projet/flux/domaine + post-traitement keep/move/delete), `pages/imports/ImportsList.jsx`/`SchemaValidationModal.jsx` (Modifier/Dupliquer, politique de sauvegarde), `tests/test_flow_graph.py`, `tests/test_dag_byte_identical.py`, `tests/test_medallion_flows_api.py`, `tests/test_flows_compilation.py`, `tests/test_flow_params.py`, `tests/test_domain_orchestrator.py`, `tests/test_medallion_domains_api.py`, `tests/test_cron.py`, `tests/test_watch_targets.py`, `tests/test_domain_resume.py`, `tests/test_import_duplicate_backup.py`, `tests/test_flows_snapshot_restore.py`, `tests/test_project_portability_flows.py` — **extension sous-dossiers (07/12)** : migration `23f48da5b42c` (table `flow_folders` + `flows.folder_id`), `services/flow_folders.py` (CRUD + chemin stable + réconciliation/export partagés), `services/run_scope.py::compute_folder_scope` (bonus "Exécuter les canvas du dossier"), `api/routes/medallion_flow_folders.py`, `schemas/flow.py` (`FolderCreate/Update/Move/Out`, `FlowUpdate.folder_id`), intégration dans `version_snapshot.py`/`version_restore.py` (`folders` dans `flows_snapshot`, `folder_path` par flux) et `project_portability.py`/`schemas/project_portability.py` (`ExportedFlowFolder`, `ProjectExportBundle.flow_folders`), `tests/test_flow_folders.py` ; frontend `pages/medallion/flowWorkspace/Explorer.jsx` (arbre récursif par dossier) et `ExplorerTreeNode.jsx` (nœud `"folder"`, glisser-déposer dédié `application/x-explorer-item`), `FlowWorkspace.jsx` (état `folders`, replis persistés, menu contextuel dossier), `NewFlowFolderModal.jsx`/`RenameFlowFolderModal.jsx`/`MoveFlowFolderModal.jsx`/`DeleteFlowFolderModal.jsx`, `CommandPalette.jsx` (chemin de dossier en sous-libellé Ctrl+K) |

> Numérotation : le code utilise déjà « Module 20 » dans ses docstrings pour le sélecteur
> d'environnement dev/prod de la ligne 17 ci-dessus (les specs le rangent dans M17) — 20 est donc
> pris, d'où **21** pour ce nouveau module (voir l'en-tête de son propre fichier de spec).

### Nuance M17 (adaptation déclarée dans le code)
La spec disait « un check en *Bloquer* bloque la promotion » ; M16 n'ayant pas de sévérité par check, l'implémentation bloque sur une **alerte CRITICAL ouverte**, les alertes warning/info sont des avis non bloquants dans la prévisualisation de promotion.

## 3. Fonctionnalités implémentées **hors spec formelle** (octobre 2026)

À documenter / à spécifier a posteriori si on veut garder le format « spec-first » :

1. **Macros dbt personnalisées** (18/09) — par projet puis **globales admin** (`dbt_macros` table, page Settings › DbtMacros) ; écrites dans `macros/` de tout projet dbt généré ; proposées dans l'éditeur SQL 03_standardized.
2. **Bouton RUN par nœud** du canvas + historique de runs par dataset (10/10) — `run_scope.py` borne l'exécution au nœud et son amont via `conf` du dagRun ; `medallion_runs.node_plan`.
3. **Import en masse** (`BulkImportWizard.jsx`) et **lancement multi-pipelines sélectionnés** (`/run-selection`).
4. **Réimport de fichier avec historique** (13/10) — local ou S3/MinIO, table `file_import_reimport_events`, `source_location` sur `file_imports`.
5. **Popup de pré-lancement** (`/run-preflight`, `RunPreflightModal.jsx`) — sources bronze + réimport inline en mode Append.
6. **Scaffolding dbt + DAG dès la création du projet médaillon** (en arrière-plan, 15/10).
7. **Sync bidirectionnelle onglet Code ↔ dossier dbt physique** (15/10) — `workspace_remote.py` : push best-effort après chaque écriture, poll périodique disque → plateforme via `workspace_merge.apply_generated(generator="remote_disk")`, trigger de conflit `remote_sync`.
8. **Dépôt forcé** : `/build-force` (crée le projet physiquement malgré les erreurs) et `/build-force-raw` (aucune vérification) depuis l'onglet Code (16/10).
9. **Export / import de projet médaillon** (22/10) — bundle JSON portable (datasets bronze/silver/gold, contrats de structuration, macros et flags DQ réellement utilisés) ; `ImportProjectWizard.jsx` en 4 étapes avec réupload guidé des fichiers bronze. Routes `GET /{pid}/export`, `POST /import`.
10. **Canvas** : layout dagre basé sur les dépendances réelles (remplace les colonnes fixes), nœuds déplaçables, détails en grande popup, sidebar repliable, conteneur élargi à 1600 px.
11. **Renommage UX** : modes d'import « Schema-on-Write / Schema-on-Read » ; clé source composite → PK pré-remplie ; `source_system` ; `loaded_at` sur la table payload.
12. **Robustesse déploiement** (20–23/10) : correction corruption SSL sur gros inserts bronze ; erreurs SSH/CORS trompeuses ; remplacement de l'image `minio/minio` (retirée de Docker Hub) ; vérification des `mkdir` distants ; correctif permissions logs/dags/config/dbt/plugins qui faisait planter le dag-processor Airflow.
13. **Auth** : mot de passe oublié / réinitialisation par e-mail (SMTP), timeout d'inactivité (`IdleTimeoutModal`).
14. **File Watcher — relance auto du pipeline + alerte e-mail par projet** (03/12, `356127d`) — une détection réussie déclenche désormais le pipeline du projet (dev uniquement) via `pipeline_trigger.py` (extrait hors route, réutilisable), puis notifie `watch_alert_email` (colonne sur `medallion_projects`) à la fin du run.
15. **Copie d'un flow médaillon** (03/12, `cbc8dcb`/`5de2c09`) — sélection manuelle multi-nœuds sur le canvas (case à cocher, comme « Lancer la sélection »), fermeture amont uniquement par nœud (`run_scope.selection_closure`) ; copie vers un projet médaillon existant (nouvelle route `POST /{pid}/import-flow`) ou création d'un nouveau projet à partir du sous-ensemble (réutilise `ImportProjectWizard.jsx` via `initialBundle`) ; transfert automatique des données bronze quand le dernier `FileImport` d'origine est `status=imported`/mode `payload`/archivé (`_auto_copy_bronze_file_import`), sinon réimport manuel comme avant.
16. **Résolution de conflit de nom à la copie de flow** (03/12, `81d479d`) — un 409 de collision (même nom dans le projet cible, ou collision physique d'entrepôt avec un AUTRE projet) porte désormais `detail.conflicts` structuré ; `rename_bundle_dataset` renomme le dataset en conflit dans le bundle en mémoire avant commit (réécriture SQL des `ref()`/`source('bronze', ...)` selon la couche) ; UI partagée `BundleConflictResolver.jsx` sur les deux chemins (copie vers existant / création).
17. **01_unpacked/02_typed matérialisés comme vrais datasets silver** (08/12) — jusqu'ici purement
    synthétiques (synthétisés côté client dans `LineageCanvas.jsx`/`ThreeColumnView.jsx`,
    jamais de ligne `MedallionDataset`), donc invisibles dans Flows (contrairement à
    05_validated/05_quarantaine, créés via la même chaîne de "+" mais en tant que datasets
    réels). `update_dataset_structuration` matérialise désormais les deux comme de vraies
    lignes silver (`medallion_crud.upsert_dataset_internal`, idempotent par nom, rattachées au
    canvas silver par défaut du projet) à chaque sauvegarde de contrat — détection par
    convention de nom (`payload_structure.structuration_model_names`), sans nouvelle colonne.
    `dbt_project.generate_project_files` et `dag_render.render_dag_flows` excluent ces deux
    lignes de leur traitement générique (leur contenu réel reste toujours celui du contrat,
    régénéré à chaque build) pour éviter un double rendu/double sélection dbt. Un contrat déjà
    sauvegardé avant ce correctif n'a ces lignes qu'après une resauvegarde ou un backfill ponctuel
    (`backend/backfill_structuration_datasets.py`, jetable — pas une migration Alembic, lancé
    manuellement une fois ; les 16 contrats existants en dev ont été backfillés le 08/12).

## 4. Décisions techniques observées dans le code

- Bronze = **la même table que l'import, mirrorée à l'import** (pas une vue), instantanée sans attendre Airflow ; 01_unpacked / 02_typed sont matérialisés dans **silver** (jamais bronze — §7 UX), comme de vraies lignes `MedallionDataset` depuis le 08/12 (voir §3.17), 03→05 aussi dans silver.
- Les versions dbt du control plane sont **épinglées** à celles de l'image Airflow (`Dockerfile.j2`) pour que parse/compile local = ce qui se déploie.
- `dq_flag_registry` = registre **admin plateforme-wide** (réintégré le 22/09 après un passage par projet).
- 04_annotated / 05_validated / 05_quarantine sont traités comme des **datasets silver personnalisés** ; le 03_standardized no-code a été supprimé au profit du custom (« + »).
- Migrations : toujours limiter une révision à son propre périmètre (l'autogenerate détecte un drift ancien non lié qu'il ne faut pas appliquer — cf. `ae104399803a`).
- Module 21 étape 4 (04/12) — le dispatch `orchestration_mode` (`legacy`/`flows`) se fait TOUJOURS
  hors de `render_dag()` (nouveau `render_dag_for_project()`, aux 3 call sites) : `render_dag()`
  elle-même reste intouchée, à l'octet, car `test_dag_byte_identical.py` construit son `project`
  de test sans ce champ. `orchestration_mode` bascule automatiquement et de façon permanente
  `legacy` → `flows` au premier changement structurel (`flow_crud.flag_structural_change`,
  posé aussi `has_pending_changes=True`) ; pas de bascule arrière. Le schéma dbt par couche
  (`project_layers.target_schema`) est injecté par MODÈLE (`config(schema=...)`, la macro
  `generate_schema_name` déjà déployée le respecte tel quel) plutôt qu'en remplaçant le
  `+schema` de dossier de `dbt_project.yml` — un dataset sans `layer_id` (créé hors de
  `flow_crud.*`) retombe sur la première `ProjectLayer` de son rôle.
- Module 21 étape 5 (04/12) — `services/flow_params.py::resolve_project_params` résout UN SEUL
  dict à plat pour tout le projet (part du Master Flow projet, descend récursivement couche puis
  canvas via `FlowNode.param_bindings`, `${parent.X}`/littéral/défaut) — pas une résolution par
  canvas, puisque `dag_run.conf` est un blob JSON unique partagé par toutes les tâches Airflow
  d'un même run. N'a d'effet (clé `conf["params"]`, donc `--vars` dbt) que pour un projet déjà
  `orchestration_mode='flows'` — gardé par chaque route appelante (`_resolve_flow_params_for_trigger`),
  jamais par `_trigger_scoped_run`/`pipeline_trigger.trigger_run` eux-mêmes, pour qu'un projet
  `legacy` ne voie jamais cette clé. `params_effective` est stocké dans `MedallionRun.node_plan`
  (pas de migration) et exposé via une `@property` Python (`RunOut.params_effective`).
  `validate_param_bindings` (même fichier) bloque le déploiement (422) si une liaison référence
  un paramètre ancêtre inconnu ou si un paramètre requis n'a ni défaut ni liaison.
- Module 21 étape 6 (04/12) — un nœud PROJECT d'un flux de domaine déclenche un run **complet et
  non borné** du projet référencé via `pipeline_trigger.trigger_run` (exactement « Exécuter
  maintenant »), sans aucune dépendance sur sa propre structure Flow/FlowNode — un projet jamais
  scaffoldé (créé avant la migration de l'étape 1, ou créé depuis sans scaffold automatique,
  écart déjà noté) reste déclenchable depuis un domaine. `services/domain_orchestrator.py` suit
  le même patron que `services/file_watch.py::poll_due_watches` : un seul passage par tick
  (asyncio + verrou consultatif Postgres, clé `domain_orchestrator_lock_key=727003`, 15s), qui
  relit TOUJOURS `flow_runs`/`flow_node_runs` depuis la base — aucun état en mémoire entre deux
  ticks, donc un redémarrage du backend pendant un run de domaine ne perd jamais sa progression.
  Scindé en fonctions pures (`compute_advance`/`aggregate_run_state`, testées sans DB/Airflow) et
  fonctions IO (`start_domain_run`/`tick`/`_advance_run`) ; la cascade `upstream_failed` est
  recalculée en boucle au sein d'un même tick jusqu'à stabilisation (un domaine à plusieurs
  niveaux de profondeur n'attend pas un tick par niveau pour propager un échec). Anti-concurrence
  à deux niveaux : `max_concurrent_runs` par domaine (un seul run de domaine actif par défaut),
  et un nœud dont le projet référencé a déjà un `MedallionRun` `queued`/`running` ailleurs (autre
  déclencheur, ou tick précédent) reste `pending` plutôt que de déclencher un second run
  concurrent. `FlowNodeRun.resolved_version_id` est figé depuis `binding.active_version_id` au
  moment du déclenchement (champ d'audit — l'exécution réelle reste toujours celle du binding
  actuellement déployé, il n'existe pas de mécanisme « build-and-trigger-a-specific-version »).
  `flow_graph.validate_domain_node_scope` (écrite à l'étape 1, jamais câblée jusqu'ici) est
  invoquée par `flow_crud.add_node` pour tout nœud `kind=PROJECT` — un flux de domaine ne peut
  référencer qu'un projet déjà rattaché à CE domaine (`MedallionProject.domain_id`), fermant la
  classe de cycle « domaine → projet → domaine ». Frontend : `FlowCanvas.jsx` est réutilisé TEL
  QUEL (affichage seulement) pour le canvas de domaine — les mutations de nœuds/arêtes passent
  par les contrôles de `DomainDetail.jsx` (listes + petits formulaires), pas par le glisser-
  déposer interactif, qu'aucun canvas (projet ou domaine) n'implémente encore dans ce dépôt.
  Démo bout-en-bout (3 projets + Airflow réel) et vue runs en arbre/Gantt restent une vérification
  manuelle / l'étape 8 — non automatisées ici (voir `tests/test_domain_orchestrator.py`, qui
  couvre les fonctions pures et `start_domain_run` sans déclencher de vrai run Airflow).
- Module 21 étape 7 (04/12) — trois déclencheurs ajoutés par-dessus l'existant, sans toucher au
  comportement par défaut d'aucun : cron domaine/Master Flow projet (évalué PAR l'orchestrateur,
  pas par Airflow — `domain_orchestrator.tick()` appelle désormais aussi
  `check_domain_schedules`/`scheduler.tick_project_master_flows` dans le même passage verrouillé
  toutes les 15s ; un projet rattaché à un domaine ne se pilote plus par son propre cron, pour
  éviter un double déclenchement) ; une Watch dont la cible de relance (`FileWatch.
  relaunch_target_kind`, défaut `project` = comportement 100% inchangé) peut désormais viser un
  flux (Master Flow borné, `pipeline_trigger.trigger_scoped_run`) ou un domaine (`start_domain_run`,
  refusé sans case explicite si le domaine est en prod) ; notification de FIN de run en plus de
  celle de lancement déjà existante (`watch_notify.notify_watch_run_finished`) — câblée dans la
  transition terminale déjà « un seul coup » de `domain_orchestrator._advance_run` pour une cible
  domaine (aucun nouveau poller, l'orchestrateur tourne déjà en continu), et via un nouveau
  `file_watch.check_pending_relaunch_notifications` (un passage par `poll_due_watches`, gardé par
  `FileWatchEvent.pipeline_finished_notified`) pour une cible projet/flux. Garde anti-boucle
  (`validate_relaunch_target`) appliquée UNIQUEMENT aux cibles flux/domaine, à la création/édition
  de la Watch (jamais au déclenchement) : refuse un répertoire minio surveillé qui recouvre le
  préfixe cible d'une couche bronze du projet/domaine visé ; no-op pour `transport=local` et pour
  tout projet sans `ProjectLayer` (100% des projets `legacy`). `cron.py` (nouveau) est une pure
  extraction du moteur déjà utilisé par la SLA de `file_watch.py`, augmentée des presets
  `@hourly`/`@daily`/`@weekly` (acceptés par `schedule.validate_schedule` mais pas compris par
  l'ancien moteur littéral — sans ce correctif un cron de domaine/Master Flow réglé sur un preset
  ne se serait jamais déclenché). `pipeline_trigger.trigger_scoped_run` est extrait de
  `medallion.py::_trigger_scoped_run` (aucun service de ce dépôt n'importe `app.api.routes.*` —
  même précédent que `trigger_run`) ; la route devient un mince wrapper qui traduit
  `PipelineTriggerError` en `HTTPException`, comportement HTTP inchangé à ses 5 points d'appel.
  `ProjectOut` gagne `domain_id` (jusque-là absent du schéma bien que la colonne existe depuis
  l'étape 1) — nécessaire pour que le frontend sache masquer l'éditeur de planification du Master
  Flow sur un projet piloté par son domaine.
- Module 21 étape 8 (05/12) — reprise au nœud en échec (`domain_orchestrator.resume_eligibility`/
  `resume_domain_run`) : clone l'état terminal d'un `FlowRun` en échec dans un nouveau `FlowRun`
  lié par `root_run_id`/`parent_run_id` (posés dès l'étape 1, jamais exploités jusqu'ici) — les
  nœuds déjà `success` sont copiés tels quels (jamais redéclenchés), `failed`/`upstream_failed`
  redeviennent `pending` (`attempt+1` pour un nœud réellement rejoué, `attempt` inchangé pour un
  nœud jamais tenté). Aucune nouvelle logique d'avancement : le tick existant
  (`advance_active_runs`/`_advance_run`, toutes les 15s) détecte seul les nœuds nouvellement
  éligibles au passage suivant. Garde **tout ou rien** sur la dérive de version
  (`FlowNodeRun.resolved_version_id` ≠ `binding.active_version_id` actuel du projet pour un nœud
  déjà `success`) : bloque toute la reprise plutôt que de rejouer un seul nœud, pour ne jamais
  mélanger dans un même arbre un nœud « réussi » qui ne correspond plus à ce qui est réellement
  déployé aujourd'hui (`resolved_version_id` est un champ d'audit, posé précisément pour ça à
  l'étape 6). Colonne `MedallionRun.logs_url` (existait depuis avant Module 21, jamais renseignée
  par aucun service — vérifié par grep) comblée via `pipeline_trigger._dag_run_url` à chaque
  déclenchement (`trigger_run`/`trigger_scoped_run`) : pointe vers la page du DAG dans Airflow
  (`{base_url}/dags/{dag_id}`), pas un lien profond vers un run précis — le format d'URL profond
  n'a pas pu être vérifié de façon fiable sans accès à une instance Airflow 3 réelle. Zéro
  migration : toutes les colonnes lues/écrites (`root_run_id`, `parent_run_id`, `attempt`,
  `resolved_version_id`, `logs_url`) existaient déjà.
  **Écart découvert (préexistant, pas corrigé ici)** : `run_scope.compute_full_scope`/
  `compute_run_scope` construisent `node_task_map` avec les noms de tâches **legacy**
  (`dbt_run_silver`/`dbt_run_gold`/`ingest_bronze_<nom>`), alors que `dag_flows.py.j2` (étape 4,
  `orchestration_mode='flows'`) nomme ses tâches différemment (`run_dbt` imbriqué dans un
  TaskGroup par couche puis par canvas) — `GET /runs/{id}/node-status` (Bouton RUN du canvas) ne
  résout donc déjà pas correctement les nœuds silver/gold d'un projet en mode flux, antérieur à
  cette étape, jamais documenté jusqu'ici. Conséquence pour cette étape : l'arbre « couche →
  canvas → tâche » et le Gantt au niveau tâche Airflow ne sont PAS reconstruits dans notre UI
  (hors de portée volontairement) — `logs_url` renvoie vers la propre vue détaillée d'Airflow
  (tâches, durées, logs, « Clear » qui relance nativement une tâche et son aval) à la place.
  La supervision de cette étape se limite donc à ce qu'Airflow ne peut pas montrer : l'arbre
  inter-projets (domaine → projet, dans `DomainDetail.jsx`) et la reprise elle-même.
  **Corrigé le 05/12 par le correctif pré-recette, points 4-5** (voir plus haut) : `node_task_map`
  préfixe désormais correctement ses task_ids pour un projet en mode flux, et l'arbre couche→canvas
  (jusqu'au dataset, pas jusqu'à la tâche Airflow brute) est bien reconstruit dans `RunsTab.jsx`/
  `DomainDetail.jsx` via `RunDetailTree.jsx`.
- Module 21 étape 9 (05/12) — trois adaptations assumées (documentées dans le plan plutôt que
  contournées par une refonte) : (1) politique de sauvegarde posée **par import** uniquement
  (4 colonnes sur `FileImport`), pas par couche bronze — `FileImport` n'a pas de `project_id` ;
  (2) `backup_connection_id` est une FK directe `data_sources.id` (même idiome que
  `archive_source_id`/`target_source_id` déjà sur ce modèle), pas un alias `ProjectConnection`
  (scopé par projet, sans rapport avec ce modèle) ; (3) `keep`/`move`/`delete` posé sur
  `FileWatch.post_process` (nouvelle valeur d'enum `delete`, jamais exposée par aucune UI avant
  cette étape) plutôt que sur `FileImport` — seul un import relancé par un watch a une « source »
  qui persiste après coup. Nouvelle table `file_import_backups` (vérification SHA-256 avant de
  compter une sauvegarde comme conservée ; purge jamais si la vérification échoue ; la plus
  récente des `backup_retention` lignes n'est jamais purgeable par construction). `duplicate_import`
  réutilise la même archive (lecture seule), jamais les champs de sauvegarde (remis à défaut).
  Blocage 409 de suppression si le dataset bronze correspondant est référencé par un `FlowNode`
  (propriétaire ou fantôme). `SchemaValidationModal` gagne `editOnly` : « Modifier » n'est plus
  limité aux imports `awaiting_validation`, mais n'y déclenche jamais de run.
- Module 21 étape 10 (05/12) — `flows_snapshot` (JSONB nullable sur `MedallionVersion`) capture
  couches/flux/nœuds/arêtes/paramètres par **nom stable**, même esprit que `datasets_snapshot`/
  `_serialize_datasets` déjà existants : `version_snapshot._serialize_layers_and_flows` à la
  capture, `version_restore._reconcile_flows` à la restauration (match par nom → id conservé →
  historique `FlowRun` préservé ; absent du snapshot → supprimé ; manquant → recréé). Nullable
  pour compat ascendante : une version antérieure à cette étape saute simplement cette
  reconciliation (`if target_version.flows_snapshot is not None`), zéro backfill. Bundle de
  portabilité étendu avec 6 listes optionnelles (`connections`/`layers`/`flows`/`flow_nodes`/
  `flow_edges`/`flow_params`, défaut `[]` — un bundle antérieur reste valide) : export projet
  entier inclut tout ; export sous-ensemble (« copier un canvas », `dataset_ids` donné) inclut
  seulement les flux référençant au moins un dataset du sous-ensemble + les couches/connexions
  que CES flux référencent — un nœud dont le dataset est hors sélection est omis (comme pour
  `upstream_local_ids` côté datasets), toute arête qui le touche aussi. `connection_mapping`
  (alias → `data_source_id` sur CE déploiement) implémente la « reconnexion guidée des alias » du
  DoD, exposée dans `ImportProjectWizard`/`CopyFlowToExistingProjectModal` ; un alias déjà déclaré
  sous le même nom côté destination est réutilisé sans redemander. `_check_name_collisions`
  étendu couches/`Flow` scope=child (même 409 structuré que les datasets, mais renommage en place
  côté client — `BundleConflictResolver.jsx` généralisé — aucun SQL où réécrire la référence,
  contrairement à un dataset). « Copier un canvas enfant vers une autre couche » (hors DoD
  explicite de la spec, tombé pour peu de coût une fois le reste construit) : `target_layer_id`
  optionnel sur `copy_flow_into_project`/`POST /{pid}/import-flow` (désormais `FlowImportCommit`,
  plus le bundle nu) force l'attache des flux du bundle à une couche déjà existante côté
  destination plutôt qu'à celle déclarée par leur propre `layer_name` — `project` peut être le
  projet source lui-même (copie intra-projet, vers une autre couche) ; UI : `CopyCanvasModal.jsx`
  (menu contextuel « Copier vers… » de `FlowWorkspace.jsx`, sur un canvas enfant).
- Module 21 — **correctif pré-recette** (05/12), cinq points avant recette + une passe de fin de
  correctif, aucun commit avant celui-ci (toute cette section porte sur du code non committé
  jusqu'à maintenant) :
  - **Point 1** — tout nouveau projet reçoit désormais, dans la même transaction que sa création,
    la structure Module 21 complète (`services/flow_bootstrap.bootstrap_project`, appelée depuis
    `routes/medallion.py::create_project`) : connexions `WAREHOUSE`/`OBJECT_STORE`, 3
    `ProjectLayer` Bronze/Silver/Gold, un canvas enfant + un Master Flow par couche, un Master
    Flow projet Bronze→Silver→Gold — construite en `db.add()` directs (jamais via
    `services.flow_crud`, qui basculerait `orchestration_mode` à `flows` sur un projet qui vient
    de naître), même structure que le backfill de la migration `a7c4e9b21d35`. `orchestration_mode`
    reste `legacy` : rien d'observable ne change pour un projet qui n'édite jamais sa structure de
    flux. `medallion_crud._attach_dataset_to_canvas` (nouvelle fonction canonique) rattache tout
    dataset créé par une route existante à son canvas actif ou au canvas par défaut de sa couche
    (`flow_bootstrap.default_canvas_for_role` — couche la mieux classée par `position`, plus
    ancien canvas enfant, créé à la volée si la couche n'en a aucun) ; appelée par
    `create_dataset_internal` ET, depuis la passe de fin de correctif ci-dessous,
    `workspace_sync.sync()`. Vérifié par `backend/tests/test_flow_bootstrap.py` (appelle le vrai
    `create_project`).
  - **Point 2** — écran « Connexions et couches » (`frontend/.../ConnectionsLayersTab.jsx`, nouveau
    fichier) : le backend (CRUD connexions/couches, test de connexion, mapping prod, S3 réservé au
    rôle bronze) existait déjà entièrement depuis l'étape 2 — ce point n'ajoute que l'écran
    (déclarer/tester/supprimer/**modifier** une connexion, créer/renommer/réordonner/retargeter/
    supprimer une couche).
  - **Point 3** — `FlowCanvas.jsx` devient un graphe réellement éditable (jusque-là affichage +
    navigation seulement) : créer une arête par glisser-déposer entre ports (`Handle` visible
    seulement sur un canvas interactif, `data.connectable`), supprimer une arête ou un nœud,
    détacher un nœud FLOW, déplacer un nœud DATASET propriétaire vers un autre canvas enfant de
    même rôle de couche (`MoveNodeToCanvasModal.jsx` → `flow_crud.move_dataset_to_canvas`,
    backend déjà existant), valider le flux (`FlowValidateModal.jsx`, messages déjà en français
    complet côté `flow_crud.validate_flow`). Toute mutation recharge le graphe actif au complet
    (`FlowWorkspace.jsx::reloadActiveGraph`) — pas de diff incrémental côté client.
  - **Point 4** — correction d'un écart déjà documenté ci-dessus (note de l'étape 8) : pour un
    projet `orchestration_mode='flows'`, le task_id Airflow réel d'un dataset est désormais imbriqué
    dans deux `TaskGroup` (`"{layer_safe}.{canvas_safe}.{nom}"`, cf. `dag_flows.py.j2`), alors que
    `run_scope.compute_full_scope`/`compute_run_scope` construisaient encore des noms plats
    (`dbt_run_silver`/`ingest_bronze_x`). Nouveau `dag_render.flow_task_group_prefix_map` (partagé
    avec le point 5 via `_resolve_canvas_groups`, pour qu'un éventuel futur changement de
    résolution couche/canvas ne puisse pas faire diverger les deux) donne ce préfixe par
    `dataset_id` ; `run_scope.py` le reçoit comme `task_prefixes` (`{}` pour tout projet legacy —
    comportement 100% inchangé) et l'applique aux task_ids silver/gold (un seul `run_dbt` par
    canvas, plus `dbt_run_silver`/`dbt_run_gold` qui n'existe que dans un DAG legacy). Vérifié par
    `backend/tests/test_run_scope_flows_prefix.py` (graphe réel, task_ids attendus retrouvés
    nichés dans les bons blocs `TaskGroup` du DAG rendu) et par un nouveau passage de
    `test_dag_byte_identical.py` (zéro régression sur un projet legacy).
  - **Point 5** — état en direct des nœuds dans un canvas ouvert, et arbre/Gantt des runs jusqu'au
    niveau couche/canvas. Canvas : `FlowCanvas.jsx`/`FlowNodeWidget.jsx` affichent un
    `RunStatusDot` par nœud (même convention visuelle que `RunButton.jsx` : spinner orange en
    cours, vert succès, rouge échec + message en `title`) ; `FlowWorkspace.jsx` poll
    `.../node-status` par `flowId` du seul onglet VISIBLE (pas d'onglets en arrière-plan), avec une
    « découverte » best-effort au premier affichage d'un onglet (retrouve le run project-wide le
    plus récent non terminal si aucun run n'a été déclenché depuis cette session). Arbre/Gantt :
    nouveau `dag_render.flow_node_grouping_map` (même résolution couche/canvas que le point 4,
    `{}` pour legacy) exposé par `GET .../node-status` (`RunNodeStatusEntry` gagne `started_at`/
    `finished_at`/`layer_id`/`layer_name`/`canvas_id`/`canvas_name`, tous optionnels — compat
    ascendante totale) ; composant partagé `frontend/.../RunDetailTree.jsx` (polling, agrégation de
    statut par groupe, barre de Gantt inline sans librairie) réutilisé par `RunsTab.jsx` (un
    `MedallionRun` de projet, ligne dépliable) et `DomainDetail.jsx` (le `MedallionRun` réel d'un
    sous-projet piloté par un run de domaine, via `FlowNodeRun.medallion_run_id`, chargé à la
    demande au premier dépli pour ne jamais fetcher les datasets de tous les projets d'un domaine
    d'un coup). Referme la limitation documentée à l'étape 8 (« l'arbre couche→canvas et le Gantt
    au niveau tâche ne sont PAS reconstruits ») — voir §5 pour la mise à jour de cette note.
  - **Fin de correctif** — quatre tâches supplémentaires avant recette : (1) tous les fichiers
    passés par erreur en CRLF repassés en LF + `.gitattributes` (`* text=auto eol=lf`) à la racine,
    pour que `git diff --stat` ne montre plus jamais que de vrais changements ; (2) un dataset créé
    depuis l'onglet Code (fichier `.sql` ajouté sans passer par le formulaire visuel) prenait
    `layer_id`/`flow_id` NULL et n'avait aucun `FlowNode` — invisible dans tout canvas, même celui
    par défaut de sa couche ; `workspace_sync.sync()` appelle désormais aussi
    `_attach_dataset_to_canvas` pour chaque nouveau dataset découvert (jamais pour un dataset déjà
    existant, afin de ne jamais contredire un retrait explicite de canvas par l'utilisateur) —
    vérifié par `backend/tests/test_workspace_sync_canvas_attach.py` ; (3) le point 5 ci-dessus
    (développé en deux temps, d'abord le statut en direct dans le canvas suite à un retour direct
    de l'utilisateur, puis l'arbre/Gantt) ; (4) modification d'une connexion déclarée
    (`ConnectionsLayersTab.jsx` — le `PATCH /{pid}/connections/{cid}` et `medallionApi.
    updateConnection` existaient déjà depuis l'étape 2, seule l'UI manquait) : le `<select>` de
    source de remplacement n'offre que des sources dont le type dérive le même `kind` que la
    connexion actuelle, puisque `ProjectConnectionUpdate` ne touche jamais `kind` lui-même — un
    changement de source qui changerait aussi le `kind` réel (ex. warehouse → S3) n'est donc pas
    permis par cet écran (compromis délibéré, voir §5).
  - Démo bout-en-bout sur un vrai Airflow (projet en mode flux + domaine à 3 projets avec échec
    forcé et reprise) **pas encore effectuée** au moment de cette mise à jour — condition posée
    par l'utilisateur avant toute publication d'image Docker pour ce correctif.
- Module 21 — **extension sous-dossiers de l'explorateur de flux** (07/12, non committée) : les
  canvas enfants d'une couche peuvent être rangés dans des dossiers imbriqués (`flow_folders`,
  `Flow.folder_id`), purement visuels — même principe que les dossiers M15 sur la liste des
  projets, **aucune lecture par `dag_render`/`run_scope`/les task_ids/M17/les versions au-delà de
  pures additions** (`run_scope.compute_folder_scope` est une nouvelle fonction, aucune fonction
  existante modifiée) : `test_dag_byte_identical.py` (35/35) et `test_flows_compilation.py`
  rejoués tels quels après chaque étape, zéro régression. Un Master Flow de couche reste toujours
  à la racine. Suppression d'un dossier = son contenu remonte au parent (jamais de cascade SQL,
  jamais de flux supprimé). Capturé dans `flows_snapshot` (M8) et le bundle d'export (étape 10) en
  même esprit que le reste — par **chemin de noms stable**, jamais par id réel, avec
  find-or-create à la reconciliation/import (un dossier homonyme déjà présent côté cible est
  réutilisé). Bonus hors spec stricte : "Exécuter les canvas du dossier" (run borné, union des
  `RunScope` via `run_scope.merge_scopes`, même pipeline que "Exécuter ce flux"). UI : arbre
  récursif dans `Explorer.jsx`, glisser-déposer par un type MIME dédié qui n'interfère jamais avec
  le glisser-déposer FLOW existant, Ctrl+K affiche le chemin de dossiers complet d'un canvas.
- Module 21 — **auto-génération des arêtes de canvas depuis la lignée réelle** (08/12) : la vue
  Flows affichait les datasets d'une couche comme des nœuds isolés (jamais d'arête posée
  automatiquement entre datasets, seules les 2 arêtes de couche du Master Flow projet l'étaient).
  Nouvelle fonction `flow_crud.sync_lineage_edges_for_flow` : lit `MedallionDataset.
  upstream_dataset_ids` (la même source que « Lignée complète ») et pose les `FlowEdge`
  manquantes par `db.add()` direct — **jamais via `flow_crud.add_edge`**, donc jamais
  `flag_structural_change` : un projet `legacy` reste `legacy` (le rendu DAG legacy ne lit de
  toute façon jamais `FlowEdge`). Additive seulement (aucune arête supprimée), bornée au canvas
  (un amont dans un AUTRE canvas est ignoré, nœuds fantômes exclus), idempotente. Deux
  déclencheurs : automatique dans `medallion_crud._attach_dataset_to_canvas` à chaque attache de
  dataset, et bouton manuel « Synchroniser les arêtes » (`POST /{pid}/sync-lineage-edges`,
  `FlowWorkspace.jsx`) pour corriger l'existant (ex. canvas posés par le backfill de la migration
  bootstrap, qui n'avait créé que des nœuds). `tests/test_flow_lineage_edges.py`.
- Module 21 — **popup dataset au clic dans Flows** (07/12) : cliquer un nœud DATASET dans le
  canvas Flows ouvre désormais le même `DatasetPanel` que dans « Lignée complète » (le plumbing
  `data.onClick` existait déjà dans `FlowNodeWidget`/`DatasetNode` mais n'était jusqu'ici jamais
  alimenté par aucun appelant). Nouveau prop `onOpenDataset`, enfilé
  `ProjectDetail.jsx` → `FlowWorkspace.jsx` → `FlowCanvas.jsx`.
- Module 21 — **groupes de couches** (08/12) : un projet peut avoir plus de 3 `project_layers`
  (libellé libre + rôle bronze/silver/gold imposé — ex. `BM_bronze`/`BM_silver`/`BM_gold` et
  `XY_bronze`/`XY_silver`/`XY_gold` dans un même projet multi-domaine) ; nouveau modèle
  `LayerGroup` (`project_id`, `name`, `position` des en-têtes entre eux) + `ProjectLayer.
  group_id` nullable, permettant de regrouper visuellement plusieurs couches sous un même
  bandeau repliable sans toucher à leur rôle individuel. **Pure étiquette visuelle superposée à
  l'ordre existant** : `ProjectLayer.position` n'est jamais réécrit (contrairement aux
  sous-dossiers de canvas, cette colonne est réellement lue par `dag_render`/`dbt_project`/
  `flow_bootstrap`), le rendu bucketise à la volée (parcourt les couches dans leur `position`,
  regroupe les membres d'un même groupe sous son en-tête à la position du premier membre
  rencontré). Les 5 nouvelles routes (`GET/POST /{pid}/layer-groups`, `PATCH`/`DELETE
  /{pid}/layer-groups/{gid}`, `PATCH /{pid}/layers/{layer_id}/group`) n'appellent jamais
  `flag_structural_change` : un projet `legacy` qui groupe ses couches reste `legacy`.
  Suppression d'un groupe = couches membres remises à `group_id=NULL`, jamais supprimées.
  Capturé dans `flows_snapshot` (M8) et le bundle d'export (étape 10) par **nom stable**, même
  esprit que les sous-dossiers. UI dans les deux écrans demandés : bandeau repliable dans
  « Connexions & Couches » (`ConnectionsLayersTab.jsx`, sélecteur de groupe par couche + bouton
  "+ Nouveau groupe") et nœud `"layerGroup"` dans l'arbre de l'explorateur Flows
  (`Explorer.jsx`/`ExplorerTreeNode.jsx`), glisser-déposer d'une couche sur un groupe inclus.
  `tests/test_layer_groups.py`.
- Module 21 — **correctif : rattacher un nouveau warehouse ne changeait rien côté Airflow/dbt**
  (08/12) : « Connexions & Couches » permet de déclarer une nouvelle connexion `kind=warehouse`
  et d'y rattacher une couche (`ProjectLayer.target_connection_id`), mais ce champ ne pilote que
  le schéma cible dans la base déjà active — `dag_render`/`dbt_project`/`medallion_deploy.
  build_project` résolvent tous le warehouse **physique** via `project.warehouse_source_id`
  (délégué à `ProjectEnvironmentBinding.home_binding`), un champ fixé une seule fois à la
  création du projet et jusqu'ici sans aucun writer après coup côté dev (seul son équivalent
  PROD, `promotion.upsert_prod_binding`, en avait un). `ProjectUpdate` (schémas Médaillon) gagne
  `warehouse_source_id: int | None`, validé et appliqué par la route générique `PUT
  /{pid}` déjà existante (`medallion.py::update_project`), qui bascule déjà `has_pending_changes`
  pour un projet déployé/en pause — un changement de warehouse redéploie donc normalement comme
  n'importe quelle autre édition. UI : badge « Warehouse actif » / bouton « Définir comme
  warehouse » sur chaque connexion `warehouse` de `ConnectionsLayersTab.jsx`.
  `tests/test_project_warehouse_update.py`. Écart symétrique non corrigé : `object_store_
  source_id` a le même défaut (jamais réécrit après création) — pas demandé, laissé tel quel.
- Module 21 — **correctif réseau : une source co-localisée mais `origin=external` timeoutait
  depuis Airflow** (08/12, diagnostiqué en direct par SSH sur `erasmus_golden_record_v2`,
  projet 42) : `medallion_deploy._resolve_endpoint` ne réécrivait l'hôte en alias Docker interne
  (`postgres-standalone`/`minio`) que pour la source `origin=platform` de la stack — jamais pour
  une AUTRE source (ex. « erasmusDB », `origin=external`) qui se trouve pourtant être
  **physiquement le même serveur/port**. Confirmé par test direct sur les 5 conteneurs de la
  stack 3 (worker/scheduler/triggerer/apiserver/dag-processor) : aucun n'atteint l'IP LAN brute
  du serveur (hairpin NAT Docker — un conteneur ne peut pas se reconnecter à l'IP externe de sa
  propre machine hôte), tous atteignent `postgres-standalone:5432` sans problème ; le backend,
  lui, est sur un réseau Docker totalement différent et atteint l'IP brute directement (d'où
  « Tester la connexion » qui réussit alors que la tâche Airflow timeout). `_resolve_endpoint`
  reconnaît désormais toute source dont le `(host, port)` coïncide avec celui du Postgres/MinIO
  platform de la stack cible, pas seulement la source platform elle-même — nécessite `db` en
  paramètre (répercuté sur les 4 appelants : `_upsert_connection`/`build_project`
  (`medallion_deploy.py`), `promotion.promote`, `version_restore.restore`). Le comportement du
  backend (toujours l'IP brute pour ses propres tests/introspection) est inchangé.
  `tests/test_resolve_endpoint_colocated_source.py`. **Un déploiement de ce correctif seul ne
  suffit pas** : le projet concerné doit être redéployé/rebuild une fois l'image en place pour
  que la connexion Airflow `dp_project_{id}_warehouse` soit repoussée avec le bon hôte.

## 5. Écarts / dettes repérées

- `README.md` est encore le template Azure DevOps (TODO).
- Fichiers sensibles présents dans le dossier : `backend/.env`, `backend/token.txt`, `.secret_tmp` — vérifier qu'ils sont bien ignorés par Git.
- Titre interne de `module-19-editeur-code-projet.md` à corriger (« Module 18 » → « Module 19 »).
- `references/dags` et `references/plugins` vides ; `references/openapi.json` à régénérer si on veut un snapshot API à jour.
- ~~Pas de `CLAUDE.md` à la racine~~ — résolu le 04/12 (Module 21 étape 0) : voir `CLAUDE.md`.
- `dag_render`'s deux appelants (`medallion.py:1267`, `medallion_workspace.py:123`) fetchent les
  datasets du projet sans `ORDER BY` explicite — l'ordre des blocs `ingest_bronze_*`/modèles dans
  le DAG rendu n'a donc jamais été strictement garanti par le SQL (constaté en construisant
  `backend/tests/test_dag_byte_identical.py` : le backfill de la migration `a7c4e9b21d35`, par
  ses `UPDATE` en masse sur `medallion_datasets`, change l'ordre de scan naturel de Postgres
  pour une partie des projets, révélant ce point — zéro régression de contenu, diff confirmé
  comme un pur réordonnancement). Pas corrigé ici (hors périmètre de l'étape 1 du Module 21) ;
  un futur `.order_by(MedallionDataset.id)` sur ces deux requêtes le fermerait définitivement.
- ~~`run_scope.compute_full_scope`/`compute_run_scope` (statut par nœud, Bouton RUN du canvas)
  construisent `node_task_map` avec les noms de tâches legacy, ne correspondant pas aux task_ids
  réels d'un DAG `orchestration_mode='flows'`~~ — résolu le 05/12 (correctif pré-recette, point 4) :
  voir §4, `dag_render.flow_task_group_prefix_map` + `run_scope.task_prefixes`.
- Correctif pré-recette, point 4 (Task 4 "modification d'une connexion") — `ConnectionsLayersTab`
  ne permet de remplacer la source d'une connexion que par une autre source de même `kind` dérivé
  (`ProjectConnectionUpdate` n'a pas de champ `kind`, donc rien ne le recalculerait si la source
  changeait de famille) ; changer le `kind` réel d'une connexion déjà utilisée par une couche
  nécessite aujourd'hui de la supprimer et d'en déclarer une nouvelle. Pas corrigé (compromis
  délibéré plutôt qu'un changement de schéma hors du périmètre demandé).
- Module 21 étape 10 — restaurer une version (`version_restore._reconcile_flows`) ou importer un
  bundle de portabilité dont la structure de flux a changé depuis (couche/canvas renommé ou
  supprimé puis recréé) **supprime et recrée** les lignes `FlowNode`/`FlowEdge`/`FlowParam` non
  retrouvées par nom à l'intérieur de chaque flux retrouvé/créé (remplacement intégral, plus
  simple et plus fiable qu'un diff nœud-à-nœud). Par cascade (`FlowNodeRun.node_id` est
  `ondelete=CASCADE`), l'historique de run **au niveau nœud** d'un canvas remplacé est perdu —
  jamais l'historique au niveau `FlowRun` lui-même, puisque `Flow.id` est conservé quand le flux
  est retrouvé par nom. Même compromis que celui déjà accepté pour les datasets par
  `_reconcile_datasets` (étape antérieure au Module 21) — pas un risque nouveau introduit ici,
  pas corrigé (corriger demanderait un historique de run détaché de l'identité du nœud, hors
  périmètre de cette étape).
