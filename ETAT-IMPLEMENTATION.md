# État d'implémentation — Data Plateforme by Delomid IT (dépôt `dataplatformev2`)

> Établie le 2026-11-14, mise à jour le 2026-12-04 (Module 21 étape 0) à partir du code et de
> l'historique Git (191 commits, 2026-09-16 → 2026-12-03).
> Dernières images publiées : **backend 1.15.62 / frontend 1.15.67** (Docker Hub).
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
| 21 Flux modulaires, canvas imbriqués et orchestration inter-projets | ✅ (`module-21-flux-modulaires-orchestration.md`) | ⏳ étapes 0+1 faites (04/12) ; étapes 2→10 à venir | `models/flow.py`, migration `a7c4e9b21d35`, `services/flow_graph.py`, `services/flow_crud.py`, `tests/test_flow_graph.py`, `tests/test_dag_byte_identical.py` |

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

## 4. Décisions techniques observées dans le code

- Bronze = **la même table que l'import, mirrorée à l'import** (pas une vue), instantanée sans attendre Airflow ; 01_unpacked / 02_typed sont matérialisés dans **bronze**, 03→05 dans silver.
- Les versions dbt du control plane sont **épinglées** à celles de l'image Airflow (`Dockerfile.j2`) pour que parse/compile local = ce qui se déploie.
- `dq_flag_registry` = registre **admin plateforme-wide** (réintégré le 22/09 après un passage par projet).
- 04_annotated / 05_validated / 05_quarantine sont traités comme des **datasets silver personnalisés** ; le 03_standardized no-code a été supprimé au profit du custom (« + »).
- Migrations : toujours limiter une révision à son propre périmètre (l'autogenerate détecte un drift ancien non lié qu'il ne faut pas appliquer — cf. `ae104399803a`).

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
