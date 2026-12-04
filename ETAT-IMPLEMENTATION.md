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
| 21 Flux modulaires, canvas imbriqués et orchestration inter-projets | ✅ (`module-21-flux-modulaires-orchestration.md`) | ⏳ étapes 0→6 faites (04/12) ; étapes 7→10 à venir | `models/flow.py`, migration `a7c4e9b21d35`, `services/flow_graph.py`, `services/flow_crud.py`, `services/flow_params.py` (résolution/validation des paramètres de flux), `services/domain_orchestrator.py` (avancement des runs de domaine), `services/run_scope.py` (`compute_flow_scope`), `services/dag_render.py` (`render_dag_for_project`/`render_dag_flows`), `templates/medallion/dag_flows.py.j2`, `api/routes/medallion_domains.py`, `pages/medallion/flowWorkspace/FlowWorkspace.jsx`, `pages/medallion/flowWorkspace/FlowParamsModal.jsx`, `pages/medallion/flowWorkspace/FlowNodeBindingsModal.jsx`, `pages/medallion/DomainsList.jsx`, `pages/medallion/DomainDetail.jsx`, `tests/test_flow_graph.py`, `tests/test_dag_byte_identical.py`, `tests/test_medallion_flows_api.py`, `tests/test_flows_compilation.py`, `tests/test_flow_params.py`, `tests/test_domain_orchestrator.py`, `tests/test_medallion_domains_api.py` |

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
