# Module 21 — Flux modulaires, canvas imbriqués et orchestration inter-projets

> Data Plateforme by Delomid IT — spec au format Claude Code (house format).
> Sources : note d'analyse « Analyse orchestration des flux » (appel du 04/12/2026), demande de Moatez du 04/12/2026, lecture du dépôt `dataplatformev2` au commit `253c160` (03/12/2026).
> Numérotation : **21**. Le code utilise déjà « Module 20 » dans ses docstrings pour le sélecteur d'environnement dev/prod (alors que les specs le rangent dans M17), donc 20 est pris.

---

## 0. Vision

Aujourd'hui, un projet médaillon = **un seul canvas** (lignée dagre de tous les datasets) = **un seul DAG Airflow par binding**, avec des couches figées (`bronze` / `silver` / `gold`). Sur un domaine comme ORS (Oracle → CSV → S3 → bronze → silver → gold), ce canvas unique devient illisible, et il n'existe aucun moyen de dire « Golden Record démarre quand ORS, PMGM et AF ont réussi ».

Le module introduit, façon DataStage/Talend :

```
DOMAINE  (ex. "Erasmus")                       ← nouveau : regroupe des projets + porte le flux de domaine
 ├─ Flux de domaine (canvas)                   ← orchestration inter-projets
 │    [ORS ▸ Master] ─┐
 │    [PMGM ▸ Master] ├──▶ [GOLDEN_RECORD ▸ Master]
 │    [AF ▸ Master]  ─┘
 ├─ PROJET ORS  (= 1 médaillon, existant)
 │    ├─ Connexions déclarées : ORS_ORACLE (Oracle), LAKE (S3/MinIO), DWH (PostgreSQL)
 │    ├─ Master Flow projet (canvas) : [ORS Raw] → [ORS Silver] → [ORS Gold]
 │    ├─ Couche « ORS Raw »   (dossier · rôle bronze · cible S3 LAKE/ors/raw/)
 │    │    ├─ Master Flow de couche (canvas) : [extract_oracle] → [import_csv] → [load_bronze]
 │    │    └─ Canvas enfants : extract_oracle, import_csv, load_bronze …
 │    ├─ Couche « ORS Silver » (rôle silver · cible Postgres DWH.ors_silver)
 │    └─ Couche « ORS Gold »   (rôle gold · cible Postgres DWH.ors_gold)
 ├─ PROJET PMGM …
 ├─ PROJET AF …
 └─ PROJET GOLDEN_RECORD …
```

Le développeur navigue entre ces canvas comme entre des onglets d'IDE : explorateur à gauche, onglets ouverts, fil d'Ariane, double-clic pour descendre dans un flux, retour arrière pour remonter.

## 1. Partis pris (décisions d'architecture)

1. **Un seul moteur de graphe, quatre portées.** Une table `flows` porte un `scope` ∈ {`domain`, `project_master`, `layer_master`, `child`}. Un nœud est soit un **dataset** (tâche atomique, existante), soit une **référence de flux** (`FLOW`), soit, au niveau domaine, une **référence au Master Flow d'un projet**. Un « Master Flow » est un flux ordinaire qui contient des flux, sans moteur dédié (comme le propose la note d'analyse).
2. **On sépare l'organisation et l'exécution** (principe M15 conservé). Les dossiers M15 restent purement visuels. Le **domaine** est un objet exécutable distinct, parce qu'il porte une orchestration. Une couche est à la fois un dossier dans l'arbre et le propriétaire d'un Master Flow de couche.
3. **Couches personnalisées = libellé libre + rôle technique imposé.** « ORS Raw », « ORS Bronze », « Staging » sont des libellés. Chaque couche porte un `role` ∈ {`bronze`, `silver`, `gold`} qui reste la seule chose que voient les compilateurs existants (`gold_builder`, `payload_structure`, M16, M17, `sql_validator`…). L'enum `MedallionLayer` n'est pas touché, d'où zéro régression sur les 19 modules.
4. **Intra-projet : un seul DAG par projet et par binding.** Chaque canvas enfant devient un **TaskGroup Airflow**, et les arêtes entre flux deviennent des dépendances entre TaskGroups. On rejette un DAG par canvas enfant : DAG multipliés, attentes inter-DAG fragiles, et ça casse `run_scope`, M8 (snapshot `dag_snapshot`) et M17.
5. **Exécuter un sous-flux = run borné, sans nouveau mécanisme.** « Exécuter ORS Raw seul » ou « exécuter le canvas `load_bronze` » réutilise `run_scope` + `dag_run.conf` (déjà utilisés par le bouton RUN par nœud et `/run-selection`). Le flux ne fait que calculer la sélection de datasets.
6. **Inter-projets : orchestrateur dans le control plane, pas dans Airflow.** Les projets d'un domaine peuvent tourner sur des **instances Airflow différentes** (M7) et des bindings différents (M17). Un DAG maître Airflow avec `TriggerDagRunOperator(wait_for_completion=True)` ne marche que sur une seule instance. Une boucle asyncio dans le control plane (même patron que le File Watcher : verrou consultatif Postgres, sans état en mémoire) déclenche chaque projet via `pipeline_trigger.trigger_run` (extrait le 03/12, réutilisable hors route), suit l'avancement avec `run_status.refresh_run_state`, et ne démarre les dépendants qu'une fois **la fin effective** constatée, pas au simple déclenchement. L'orchestrateur est déterministe ; aucun LLM n'intervient.
7. **Révision résolue, pas « la dernière ».** Un nœud de domaine exécute la version **déployée** du projet sur le binding de l'environnement choisi (`binding.active_version_id`, M8/M17). L'id de version est figé dans `flow_node_runs` au démarrage. Modifier un projet en brouillon ne change donc jamais un flux de domaine en cours.
8. **Un dataset appartient à un seul canvas enfant (v1).** Un autre canvas peut afficher ce dataset comme **nœud fantôme** (lecture seule, lien de navigation) pour garder la lignée lisible, sans dupliquer de tâche.
9. **Migration transparente.** Chaque projet existant reçoit automatiquement trois couches (Bronze/Silver/Gold), un canvas enfant par couche qui contient ses datasets, et les Master Flows par défaut. Le champ `orchestration_mode = 'legacy'` garde le template `dag.py.j2` actuel **à l'octet près** tant que l'ingénieur n'a pas modifié la structure des flux.
10. **IA hors périmètre.** Aucune génération IA de flux en v1. M13 (agent) pourra plus tard proposer un découpage en canvas, toujours en opt-in et avec validation humaine.

## 2. Ce qui existe déjà et qu'on réutilise

| Besoin | Existant dans le dépôt | Écart |
|---|---|---|
| Projet = médaillon, propriété, dossiers | `medallion_projects`, `owner_id` (M9), `medallion_folders` (M15, plats, visuels) | Ajouter `domain_id` et `orchestration_mode` |
| Connexions Oracle / S3 / Postgres | `data_sources` (types `oracle`, `minio`, `postgresql`, `mysql`), `binding_source_mapping` (M17) | Pas de catalogue de connexions **déclarées par projet** avec alias |
| Cible par couche | Bronze → warehouse + `bronze_bucket` du binding, schémas fixes | Cible libre par couche (préfixe S3 ou schéma Postgres) |
| Canvas | `LineageCanvas.jsx` (505 lignes, `@xyflow/react` + dagre), `ProjectDetail.jsx` (1039 lignes) | Un seul canvas par projet, ni onglets ni drill-down |
| Run borné | `run_scope.py` (`compute_run_scope`, `selection_closure`, `merge_scopes`), `/run-selection`, `node_plan` | Rien à créer : il suffit de le piloter depuis un flux |
| Déclenchement hors route | `services/pipeline_trigger.py` (03/12) | Base directe de l'orchestrateur de domaine |
| Suivi de run | `medallion_runs`, `run_status.refresh_run_state` | Pas de run parent/enfant |
| Watch → chaîne complète | Commit `356127d` (03/12) : relance auto du pipeline (dev uniquement) + e-mail projet | Cible = projet entier seulement, pas un flux choisi |
| Copie de flow | Commits `cbc8dcb` / `5de2c09` / `81d479d` (03/12) : `selection_closure`, `project_portability` sous-ensemble, résolution de conflits de noms | ⚠ Dans ce code, « flow » désigne une **composante de lignée**. On le réutilise pour « Copier un canvas enfant », et l'UI renomme l'action existante en « Copier une sélection » |
| Imports : modifier / supprimer | `PUT` et `DELETE /imports/{id}` existent côté backend | Pas de **copie**, pas de menu contextuel dans `ImportsList.jsx` |
| Sauvegarde / rétention des sources | Réimport avec historique (`file_import_reimport_events`, `source_location`) | Pas de répertoire de sauvegarde configurable ni de rétention N |
| Versionnement | M8 (`medallion_versions` : `datasets_snapshot`, `dag_snapshot`) | Ajouter `flows_snapshot` |
| Export/import projet | Bundle JSON (22/10) | Ajouter couches, flux et connexions déclarées |

## 3. Modèle de données

```text
medallion_domains
  id, name, description, owner_id → users, created_at
  default_environment (dev|prod), schedule (cron, nullable), max_concurrent_runs (défaut 1)

medallion_projects  (+)
  domain_id → medallion_domains (nullable, SET NULL)
  orchestration_mode  enum('legacy','flows')  défaut 'legacy'

project_connections                 -- « metadata des datasources » déclarées par projet
  id, project_id, alias (ex. ORS_ORACLE, LAKE, DWH), kind (oracle|object_store|warehouse|mysql)
  data_source_id → data_sources       -- valeur home/dev
  -- prod : résolu via binding_source_mapping (M17), clé = alias
  UNIQUE(project_id, alias)

project_layers
  id, project_id, name (libellé libre), role enum(bronze|silver|gold), position (ordre)
  target_connection_id → project_connections
  target_schema   (Postgres, ex. ors_silver)   | target_prefix (S3, ex. ors/raw/)
  UNIQUE(project_id, name)

flows
  id, project_id (null si scope=domain), domain_id (null sauf scope=domain)
  layer_id (null sauf scope ∈ {layer_master, child})
  scope enum(domain|project_master|layer_master|child)
  name, description, position_json (viewport), created_at, updated_at
  -- un seul project_master par projet, un seul layer_master par couche (index partiels)

flow_nodes
  id, flow_id
  kind enum(DATASET|FLOW|PROJECT)
  dataset_id → medallion_datasets   (kind=DATASET ; nœud « propriétaire » ou fantôme)
  is_ghost bool                      (DATASET référencé depuis un autre canvas)
  ref_flow_id → flows                (kind=FLOW)
  ref_project_id → medallion_projects (kind=PROJECT, scope domain : exécute son Master Flow)
  param_bindings JSONB               ({"RUN_DATE": "${parent.RUN_DATE}", ...})
  x, y

flow_edges
  id, flow_id, from_node_id, to_node_id, condition enum(on_success) -- on_failure/always : hors v1
  UNIQUE(flow_id, from_node_id, to_node_id)

flow_params                          -- contrat de paramètres d'un flux
  id, flow_id, name, type (string|date|int|bool|enum), default, required, enum_values, is_secret_ref

medallion_datasets  (+)
  layer_id → project_layers           (rôle de la couche = layer existant, gardé cohérent)
  flow_id  → flows (scope=child)      (canvas propriétaire)

flow_runs
  id, flow_id, root_run_id → flow_runs, parent_run_id → flow_runs
  environment, trigger (manual|schedule|watch|parent), triggered_by
  params_effective JSONB (sans secrets), state (queued|running|success|failed|cancelled)
  started_at, finished_at

flow_node_runs
  id, flow_run_id, node_id, state (pending|running|success|failed|skipped|upstream_failed)
  medallion_run_id → medallion_runs   (nœud PROJECT ou exécution bornée)
  resolved_version_id → medallion_versions
  attempt, error, started_at, finished_at
```

Règles de validation, toutes déterministes et appliquées à l'enregistrement **et** au déploiement :
- Pas de cycle dans `flow_edges` ; pas de référence récursive dans la fermeture `FLOW → FLOW → …` ni `domaine → projet → domaine`.
- Portées autorisées : `child` ne contient que des `DATASET` ; `layer_master` ne contient que des `FLOW(child)` de sa couche ; `project_master` ne contient que des `FLOW(layer_master|child)` de son projet ; `domain` ne contient que des `PROJECT` du domaine.
- Le rôle d'une couche impose les types de dataset : `bronze` = imports et ingestion, `silver`/`gold` = dbt et Python ML.
- Cible S3 autorisée **uniquement** pour une couche de rôle `bronze` (dbt-postgres n'écrit pas dans S3).
- Un nœud `PROJECT` exige que le projet ait un binding **déployé** dans l'environnement du run.
- Supprimer un flux référencé ailleurs est bloqué (409 avec la liste des parents). « Retirer du flux » supprime le nœud, jamais la définition.

## 4. Conventions transverses

- Préfixe `dp_` pour tout objet physique géré (schémas de couche : `dp_<projet>_<couche>` proposé par défaut, modifiable).
- RBAC : un domaine suit le patron `owner_id` (M9). Un domaine ne peut référencer que des projets du même propriétaire en v1 (cf. §N-6).
- Toute écriture de flux passe `has_pending_changes = true` sur le(s) projet(s) concerné(s), ce qui déclenche le redéploiement DAG (mécanisme existant).
- i18n fr/en/nl pour tous les libellés. Migrations Alembic limitées à leur propre périmètre (pas d'autogenerate brut).
- Secrets : un paramètre `is_secret_ref` ne contient qu'une référence (`conn:ORS_ORACLE`), jamais une valeur. Ni `params_effective` ni les logs ne contiennent de secrets.

## 5. Étapes de construction

> Exécution strictement séquentielle, avec une démo à chaque « Définition du terminé ». Les étapes 4 et 5 peuvent avancer en parallèle une fois l'étape 3 validée.

### Étape 0 — Préparation du dépôt (½ j)
- Ajouter `CLAUDE.md` à la racine : pointeurs vers `ETAT-IMPLEMENTATION.md`, les specs et les conventions de migration.
- Mettre `ETAT-IMPLEMENTATION.md` à jour avec les 6 commits des 01–03/12 (relance Watch, e-mail projet, copie de flow, résolution de conflits) et le **versionner** : il est aujourd'hui *untracked*, comme les fichiers `module-*.md`.
- Trancher la numérotation (M20 = sélecteur d'environnement dans le code, donc ce module = M21).

**Définition du terminé :** `git status` propre sur la documentation ; Claude Code retrouve l'état du projet à partir de `CLAUDE.md`.

### Étape 1 — Modèle de données et migration rétrocompatible (P0)
- Migration Alembic : tables §3 et colonnes ajoutées.
- Backfill : pour chaque projet, création des connexions déclarées à partir du binding home (alias `WAREHOUSE`, `OBJECT_STORE`, plus une connexion par `source_id` distinct des datasets bronze), de 3 couches (`Bronze`/`Silver`/`Gold`, rôle identique, cible = existant), d'un canvas enfant par couche, d'un Master Flow par couche et d'un Master Flow projet (`Bronze → Silver → Gold`). `orchestration_mode='legacy'`.
- Services : `flow_graph.py` (validation des cycles et des portées, fermeture des références), `flow_crud.py`.

**Définition du terminé :** sur une copie de la base de prod, la migration passe ; chaque projet a ses 3 couches et 5 flux ; **le DAG rendu par `dag_render` est identique à l'octet près avant et après** (test automatisé sur tous les projets) ; tests unitaires : auto-référence, cycle indirect A→B→C→A, portée invalide, suppression d'un flux référencé.

### Étape 2 — API flux, couches, connexions (P0)
- Routes `medallion_flows.py` : CRUD flux / nœuds / arêtes / paramètres, `POST /flows/{id}/validate`, `POST /flows/{id}/duplicate`, `DELETE` avec garde-fou, `POST /nodes/{id}/detach` (« Retirer du flux »).
- Routes couches : CRUD, réordonnancement, changement de cible (bloqué si des tables physiques existent, sauf confirmation explicite).
- Routes connexions projet : CRUD des alias, test de connexion (réutilise `services/connections.py`), mapping prod via `binding_source_mapping`.
- Déplacer un dataset d'un canvas enfant à un autre (même rôle de couche obligatoire).

**Définition du terminé :** collection Postman/pytest qui crée le projet ORS avec 3 connexions (Oracle, S3, Postgres), 3 couches nommées librement (`ORS Raw` en S3, `ORS Silver` et `ORS Gold` en Postgres), 2 canvas enfants dans `ORS Raw` ; toutes les erreurs de validation renvoient un 422 structuré (code, nœud fautif, message fr).

### Étape 3 — Navigation multi-canvas fluide (P0, cœur UX)
Nouveau shell `FlowWorkspace.jsx` qui remplace l'onglet canvas de `ProjectDetail` (l'ancien `LineageCanvas` reste disponible en vue « Lignée complète »).
- **Explorateur** (panneau gauche repliable) : Domaine › Projet › Connexions / Master Flow / Couches (dossiers) › Master Flow de couche + canvas enfants. Menu contextuel : Nouveau canvas, Renommer, Dupliquer, Supprimer, Ouvrir dans un nouvel onglet.
- **Onglets de canvas** façon IDE : plusieurs canvas ouverts en même temps, viewport (zoom/pan) mémorisé par onglet, réordonnables, fermeture au clic molette, onglets restaurés à la réouverture du projet (localStorage dans un try/catch).
- **Fil d'Ariane** cliquable : `Erasmus › ORS › ORS Raw › Master Flow › load_bronze`.
- **Drill-down** : double-clic sur un nœud `FLOW` pour l'ouvrir (même onglet ; Ctrl+double-clic = nouvel onglet). `Alt+←` / `Backspace` pour remonter, avec un historique de navigation avant/arrière.
- **Nœud de flux replié** : nom, rôle de la couche (pastille couleur), nombre de tâches, statut du dernier run, mini-aperçu de la forme du graphe.
- **Palette rapide** `Ctrl+K` : aller à n'importe quel flux ou dataset du domaine (recherche floue).
- **Routes profondes** : `/medallion/:pid/flows/:flowId?node=:nodeId`, pour partager un lien vers un canvas précis.
- Performance : chargement paresseux du graphe de chaque canvas (`GET /flows/{id}/graph`), cache par onglet, layout dagre recalculé uniquement au premier affichage ou sur demande (« Réorganiser »).
- Glisser-déposer depuis l'explorateur vers un Master Flow pour ajouter un nœud `FLOW`.

**Définition du terminé :** démo vidéo. Ouvrir ORS, ouvrir `ORS Raw › Master Flow`, double-cliquer sur `load_bronze`, revenir avec `Alt+←`, ouvrir `ORS Silver` dans un 2e onglet, basculer entre les onglets sans rechargement visible (< 150 ms, données en cache), `Ctrl+K` puis « patients » ouvre le bon canvas centré sur le nœud, et un lien profond copié rouvre le même état.

### Étape 4 — Compilation intra-projet en TaskGroups (P0)
- `dag_render.py` : si `orchestration_mode='flows'`, nouveau template `dag_flows.py.j2`. Un `TaskGroup` par canvas enfant (imbriqué dans un TaskGroup par couche). Les tâches d'ingestion restent `ingest_bronze` ; les tâches dbt deviennent un `run_dbt` **par canvas enfant** avec `--select` explicite des modèles du canvas (plus de sélecteur par couche) ; `dbt_deps`/`dbt_seed` restent en tête ; les arêtes du Master Flow projet et des Master Flows de couche deviennent des dépendances entre TaskGroups ; trigger rules conservées (`NONE_FAILED` pour les sauts de runs bornés, mais un **échec** amont bloque l'aval).
- Le passage `legacy → flows` est automatique au premier changement structurel (déplacement, ajout de canvas, arête modifiée) et visible dans l'UI (« Orchestration par flux active »).
- `run_scope` : nouvelle entrée `compute_flow_scope(flow_id)` qui part de la fermeture des datasets du flux (et de ses sous-flux) et retombe sur `merge_scopes` ; bouton **Exécuter ce flux** sur chaque canvas et chaque nœud `FLOW`.
- Cible de couche : la configuration dbt (`schema`) de chaque modèle est générée depuis `project_layers.target_schema` ; l'ingestion bronze écrit dans `target_prefix` quand la cible est S3.

**Définition du terminé :** projet ORS avec `ORS Raw → ORS Silver → ORS Gold` ; dans Airflow, 3 TaskGroups de couche avec leurs sous-groupes ; un échec forcé dans `ORS Raw` passe `ORS Silver` et `ORS Gold` à `upstream_failed` ; « Exécuter ce flux » sur `ORS Silver` n'exécute que silver (`node_plan` vérifié) ; un projet resté en `legacy` produit toujours le même DAG qu'avant.

### Étape 5 — Paramètres de flux (P0)
- Déclaration typée (§3 `flow_params`) au niveau projet (Master Flow) et canvas. Mapping parent → enfant dans `param_bindings` (`${parent.X}`, littéral, `${node.<id>.output.Y}` en P1).
- Transmission via `dag_run.conf["params"]` (intra-projet) ou dans la conf de déclenchement du projet (domaine) ; lecture dans `ingest_bronze` / `run_dbt` (`--vars`) / Python ML.
- Paramètres système fournis d'office : `RUN_DATE`, `ENVIRONMENT`, `TRIGGER`, `ROOT_RUN_ID`.
- Validation au déploiement et au lancement : paramètre requis absent ou type incompatible → blocage avec message.

**Définition du terminé :** `LOAD_MODE=DELTA` et `RUN_DATE=2026-12-04` passés du Master Flow ORS jusqu'au canvas `load_bronze`, visibles dans `params_effective` et dans les logs dbt (`--vars`) ; un `RUN_DATE` manquant bloque le lancement.

### Étape 6 — Domaine et orchestrateur inter-projets (P0 pour l'objectif « Golden Record »)
- CRUD domaines, rattachement des projets, canvas de domaine (même `FlowWorkspace`, nœuds `PROJECT` affichant environnement, version déployée et dernier statut).
- `services/domain_orchestrator.py` : boucle asyncio dans le control plane, verrou consultatif Postgres (une instance active), tick toutes les 15 s, **sans état en mémoire** (tout est relu depuis `flow_runs`/`flow_node_runs`, ce qui permet la reprise après redémarrage du backend).
  - Démarrage : création de `flow_run` + `flow_node_runs(pending)`, résolution et figeage de `resolved_version_id` par projet.
  - Tick : pour chaque nœud `pending` dont tous les prédécesseurs sont `success`, appel à `pipeline_trigger.trigger_run(binding de l'environnement, conf={params, root_run_id})`, puis passage à `running`. Pour chaque `running`, appel à `refresh_run_state`. Fin du DAG = fin du nœud.
  - Échec : le nœud passe `failed`, ses descendants passent `upstream_failed`, et le run de domaine passe `failed` dès que plus rien ne peut avancer (les branches indépendantes déjà lancées vont jusqu'au bout).
  - Les nœuds sans dépendance mutuelle partent **en parallèle** (ORS ∥ PMGM ∥ AF).
  - Anti-concurrence : refus d'un 2e run du même domaine si `max_concurrent_runs` est atteint ; un projet déjà en cours d'exécution hors domaine met le nœud en attente, avec un statut visible.
- Le projet consommateur (Golden Record) lit les sorties des projets amont via une **connexion déclarée** (alias `DWH`, schéma `dp_ors_gold`…) et des `sources` dbt. La lignée inter-projets est affichée en pointillés dans le canvas de domaine (dérivée des sources déclarées) ; elle est informative et ne remplace pas les arêtes d'orchestration.

**Définition du terminé :** domaine « Erasmus » avec ORS ∥ PMGM ∥ AF → GOLDEN_RECORD sur l'environnement dev. Les trois DAG démarrent en même temps (horodatages), GR démarre après la fin effective du plus lent. Avec un échec forcé d'AF, GR passe `upstream_failed`, le domaine passe `failed` et ORS/PMGM terminent normalement. Un redémarrage du backend pendant le run n'altère pas le résultat.

### Étape 7 — Déclencheurs : planification, Watch, notifications (P1)
- Cron sur le domaine (et sur un Master Flow projet hors domaine), évalué par l'orchestrateur ; réutilise `schedule.validate_schedule`.
- **Watch → flux cible** : la relance automatique (commit `356127d`) accepte désormais une cible au choix : projet (existant), flux du projet (run borné) ou domaine. La règle « dev uniquement » reste par défaut, et prod demande une case explicite (§N-9). Garde anti-boucle : refuser une Watch dont le répertoire surveillé est la cible d'écriture d'une couche du flux déclenché.
- Libellé « Répertoire / préfixe S3 » avec exemple (`ors/incoming/`), motif `ORS_*.csv`, déduplication SHA-256 déjà en place.
- Notifications : réutilisation de `watch_alert_email` et des canaux M5 pour la détection, le lancement, le succès et l'échec d'un run de flux.

**Définition du terminé :** le dépôt d'un `ORS_20261204.csv` lance une seule fois `Erasmus` (ou `ORS › Master`) ; re-déposer le même fichier ne relance rien ; e-mail reçu au lancement et à la fin.

### Étape 8 — Supervision et reprise (P1)
- Vue **Runs** du domaine et du projet : arbre parent → enfants (domaine → projet → couche → canvas → tâche), Gantt chronologique, liens vers les logs Airflow (`logs_url`).
- Statut en direct sur les nœuds des canvas ouverts (polling 5 s sur les onglets visibles uniquement).
- **Reprendre au nœud en échec** : nouveau `flow_run` lié (`root_run_id` identique), les nœuds `success` du run précédent sont repris tels quels si leur `resolved_version_id` n'a pas changé ; sinon l'UI exige un run complet. Les chargements bronze `append` ne sont jamais rejoués sans confirmation (pas d'ingestion en double).

**Définition du terminé :** après l'échec d'AF à l'étape 6, « Reprendre » relance AF puis GR sans relancer ORS ni PMGM ; l'arbre montre les deux tentatives.

### Étape 9 — Imports : menu contextuel, sauvegarde, rétention (P0 pour le menu, P1 pour la sauvegarde)
- `ImportsList.jsx` et nœuds d'import du canvas : menu contextuel **Modifier** (route `PUT` existante, sans recréation), **Dupliquer** (nouveau `POST /imports/{id}/duplicate`, nom suffixé, table cible à renommer), **Supprimer** (route `DELETE` existante, bloquée si un flux référence le dataset).
- Politique de sauvegarde par import ou couche bronze : `backup_enabled`, `backup_connection_alias` + `backup_prefix`, `backup_retention` (N versions **réussies par dataset**), devenir de la source (`keep` par défaut, `move`/`delete` uniquement après copie vérifiée et import réussi).
- Purge : jamais si l'extraction ou la vérification de l'archive échoue ; le dernier instantané validé est protégé (référence delta future).

**Définition du terminé :** modifier un import sans le recréer ; dupliquer, puis supprimer la copie ; avec `retention=5`, le 6e import réussi purge la plus ancienne archive du même dataset et aucune autre.

### Étape 10 — Portabilité, versionnement, copie (P1)
- M8 : `flows_snapshot` (couches, flux, nœuds, arêtes, paramètres) dans `medallion_versions` ; la restauration remet aussi la structure de flux.
- Export/import de projet (bundle JSON) : connexions déclarées (alias seulement, la cible se résout au réimport), couches, flux.
- « Copier un canvas enfant » vers un autre projet ou une autre couche : réutilise `project_portability` en mode sous-ensemble et `BundleConflictResolver` (03/12).
- Export du domaine (bundle multi-projets) : hors v1 (§7).

**Définition du terminé :** restaurer une version d'ORS remet la structure Raw/Silver/Gold d'avant ; exporter ORS puis l'importer dans une instance vierge recrée couches et canvas, avec reconnexion guidée des alias.

## 6. Correspondance avec les critères de la note d'analyse

| Critère (note du 04/12) | Étape |
|---|---|
| P0 Composition (Bronze/Silver/Gold indépendants, référencés dans le maître, ouverture séparée) | 1, 2, 3 |
| P0 Séquencement + propagation d'échec | 4 (intra), 6 (inter) |
| P0 Validation (auto-référence, cycles, dépendances invalides) | 1, 2 |
| P0 Paramètres maître → enfant | 5 |
| P0 Interface imports (modifier, copier, supprimer) | 9 |
| P1 Watch → flux déployé, une seule fois | 7 |
| P1 Sauvegarde et rétention N par dataset | 9 |
| P1 Exploitation, historique parent/enfant, reprise sans doublon | 8 |
| P1 Non-régression | 1 (DAG identique à l'octet) + 4 (mode `legacy`) |
| Demande Moatez : couches nommées librement, cible S3/Postgres, connexions déclarées | 1, 2, 4 |
| Demande Moatez : ORS ∥ PMGM ∥ AF → Golden Record | 6 |
| Demande Moatez : navigation très fluide entre canvas modulaires | 3 |

## 7. Hors périmètre v1
- Arêtes conditionnelles `on_failure` / `always`, boucles, branchements dynamiques.
- Détection delta N-1 (clés primaires, insert/update/delete) : la note la classe en extension ultérieure. Seul le **dernier instantané protégé** est posé à l'étape 9.
- Un dataset partagé par plusieurs canvas en tant que tâche exécutable (seulement en nœud fantôme en v1).
- Domaine multi-propriétaires et partage inter-équipes.
- DAG maître Airflow natif (option envisageable si tous les projets d'un domaine sont sur la même instance).
- Génération IA de découpage en flux (futur opt-in M13).
- Export de domaine multi-projets.

## N. Décisions à valider par Moatez avant de coder

1. **« Dépendances intraprojet »** : je comprends deux niveaux. Entre couches **dans** un projet (Raw → Silver → Gold, étape 4) et entre projets **dans un domaine** (ORS ∥ PMGM ∥ AF → Golden Record, étape 6). C'est bien ça ?
2. **Domaine = nouvel objet exécutable** (`medallion_domains`) plutôt que réutiliser les dossiers M15, pour garder le principe « un dossier ne change jamais le comportement ». Un projet n'appartient qu'à **un** domaine ?
3. **Rôle technique obligatoire** (bronze/silver/gold) derrière chaque couche nommée librement. Peut-on avoir **plusieurs couches du même rôle** (ex. `ORS Raw` + `ORS Bronze` toutes deux rôle bronze) ? Proposition : oui.
4. **Cible S3 réservée aux couches de rôle bronze** (dépôt de fichiers bruts) ; silver/gold toujours en Postgres. OK ?
5. **Un DAG par projet** avec TaskGroups (et non un DAG par canvas enfant). OK ?
6. **Orchestrateur inter-projets dans le control plane** (et non un DAG maître Airflow), parce que les projets peuvent être sur des instances Airflow différentes. OK ?
7. **Version figée** = version déployée sur le binding de l'environnement au démarrage du run de domaine. OK ?
8. **Golden Record lit les gold d'ORS/PMGM/AF par connexion déclarée + `source` dbt**, sans référence physique automatique entre projets en v1. OK ?
9. **Watch → domaine en prod** : autorisé avec une case explicite, ou maintenu dev uniquement comme la relance du 03/12 ?
10. **Passage automatique `legacy → flows`** au premier changement structurel, ou bascule manuelle par projet ?
11. **Inventaire ORS réel** (tables, clés primaires, modes de chargement, script d'extraction sur la machine LAMP, chemins S3) : à fournir pour la démo de bout en bout, la note d'analyse le donne seulement à titre illustratif.
