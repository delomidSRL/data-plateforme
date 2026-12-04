# Module 18 — Éditeur de code projet (code-first) — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT », du Module 3 (Médaillon), du Module 8 (Versionnement), du Module 9 (Propriété), des Modules 13/14 (génération & validateur SQL), du Module 16 et de son extension dbt (renderer de tests) et du Module 17 (environnements & bindings). Construis **strictement dans l'ordre des cinq étapes** (§9), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». **Réutilise l'existant, ne recrée rien.** Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** : un projet que personne n'édite en code se builde, s'exécute, se versionne, se restaure et se promeut **exactement** comme avant.

---

## 0. Vision & ordre de dépendance

Le scénario métier : un data engineer a construit son projet médaillon sur le canvas (ou via l'agent M13). Il veut maintenant **voir et manipuler directement le code** du projet — comme la vue « Repository » de Talend, mais sans les limites de Talend : parcourir l'arborescence dbt du projet, ouvrir un modèle silver ou gold, le **réécrire librement**, ajouter une macro, écrire un test singulier, **compiler**, voir ses erreurs à la bonne ligne, **tester en dev**, puis publier. Aujourd'hui, seul le `sql` d'un dataset silver est éditable (textarea du panneau latéral) ; le reste du projet dbt est **généré au build puis jeté** (M8 l'historise, mais personne ne peut le modifier).

**Parti pris central : le code devient la source de vérité du projet dbt.** L'arborescence dbt du projet est désormais **persistée** dans le control plane (un « espace de travail ») et c'est **elle** qui est déployée au build. Les générateurs existants (`services/dbt_project.py`, `gold_builder.py`, `dbt_test_renderer.py`, agent M13) ne sont plus propriétaires des fichiers : ils deviennent des **outils qui écrivent du code** dans cet espace de travail, au même titre que l'humain. Le canvas devient une **projection** du code. C'est l'approche de dbt Cloud IDE / Dataform, appliquée à notre produit — et c'est une évolution assumée du principe *declarative-first* : le déclaratif reste le **chemin rapide et guidé**, le code est le **chemin libre**, et **tous les fichiers sont éditables**, y compris les modèles générés.

**Parti pris de non-écrasement : la plateforme ne réécrit jamais silencieusement un fichier modifié par un humain.** Chaque fichier conserve sa **base** : la dernière version produite par un générateur. Quand un générateur repasse (modification canvas, agent, contrat qualité, gold en vocabulaire fermé) :
- fichier **intact** (contenu = base) → mis à jour directement, comme aujourd'hui ;
- fichier **modifié** → **fusion à trois voies** (base / version humaine / nouvelle génération) ; sans conflit, la fusion est **proposée en diff** ; en conflit, un **éditeur de fusion** s'ouvre et l'humain tranche.

C'est l'invariant du module, non négociable, et c'est aussi ce qui le rend compatible par construction avec la future intégration Git (dépôt par projet) : le mécanisme est celui d'un `merge`.

**Parti pris de projection : le canvas reflète le code, pas l'inverse.** Après chaque enregistrement réussi, le projet est parsé (`dbt parse` → `manifest.json`) et les `MedallionDataset` sont **resynchronisés** : SQL, matérialisation, lignée (par `ref()` / `source()`), création/suppression de datasets. Un modèle reste **éditable visuellement** tant que son fichier est identique à la génération de sa forme déclarative ; dès qu'il diverge, il porte le badge **« Modifié en code »**, son formulaire déclaratif passe en lecture seule, **sa lignée et son aperçu restent intacts**. Aucune reconnaissance heuristique de SQL arbitraire en v1 (§12).

**Parti pris de sûreté : liberté sur le code, pas sur la gouvernance.** Tout est éditable, mais : aucun secret n'est jamais exposé (`profiles.yml` n'est pas dans l'espace de travail) ; aucun terminal, aucun shell ; l'exécution depuis l'éditeur ne vise **que** le binding **dev** (M17) ; le passage en prod reste la **promotion M17** ; le `sql_validator` M14 et une **garde Jinja** déterministe s'appliquent à **tout** code, quel qu'en soit l'auteur ; l'écriture est réservée au **propriétaire** (M9) et journalisée.

**Parti pris d'éditeur : Monaco embarqué, pas un IDE distant.** Monaco Editor (cœur de VS Code, licence MIT) est intégré dans le frontend React, avec une arborescence construite par la plateforme. Pas de code-server / OpenVSCode / Theia : un conteneur par session, un terminal, une exécution arbitraire sur l'infra du tenant — indéfendable en contexte santé / public sector et contournant M9.

**Prérequis** : Modules 0, 1, 2, 3, 8, 9 et 17 terminés. M14 (`sql_validator.py`) requis. M13, M16 et son extension dbt sont **compatibles** : leurs générateurs sont rebranchés sur l'espace de travail (§5). M10 (aperçu) et M11/M12 (publication, dashboards) sont lus par l'analyse d'impact (§7). Ce module étend `MedallionProject`, `MedallionDataset`, `services/dbt_project.py`, `services/deploy.py`, `services/version_snapshot.py`, l'écran `/medallion` — **à étendre, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

- **Frontend** : `monaco-editor` + `@monaco-editor/react` (MIT) — coloration SQL, YAML, Jinja (tokenizer Monarch personnalisé `sql+jinja`), markers d'erreur, `DiffEditor` pour les diffs et la fusion. Chargement **local** des workers Monaco (pas de CDN : déploiement on-premise, aucun appel sortant).
- **Backend** : aucun nouveau framework. Nouveaux services `services/workspace.py`, `services/workspace_sync.py`, `services/workspace_merge.py`, `services/jinja_guard.py`, `services/dbt_runner.py`, `services/impact.py`.
- **Fusion à trois voies** : binaire `git` (`git merge-file -p --diff3`) invoqué en sous-processus sur fichiers temporaires. Aucune librairie de merge Python. Prépare l'intégration Git future.
- **dbt dans l'image du control plane** : `dbt-core` + `dbt-postgres` à la **même version épinglée** que celle de la stack Airflow du tenant, pour `dbt parse` / `dbt compile` / exécution dev ciblée (§12, décision à confirmer). Paquets `dbt deps` servis depuis un **cache local** (aucun accès à dbt Hub au runtime).
- **Parsing SQL** : `sqlglot`, déjà présent (M14).
- **Stockage** : nouvelles tables `project_files`, `project_file_conflicts`, `project_file_audit` dans la base applicative. Texte uniquement.

---

## 2. Conventions transverses (héritées & spécifiques)

- **Aucun secret dans l'espace de travail** (non négociable) : `profiles.yml` n'y figure **jamais** ; il est rendu à la volée au déploiement et à la compilation depuis le binding (M17), dans un répertoire temporaire détruit après usage. Un fichier de l'espace de travail contenant un credential en clair est un bug bloquant.
- **Jamais d'écrasement silencieux** (non négociable) : tout générateur écrit **via `workspace_merge`**, jamais directement. Un chemin de code qui écrit un fichier modifié par un humain sans passer par la fusion est un bug bloquant.
- **Exécution dev seulement** (non négociable) : `compile` et `run-dev` résolvent **exclusivement** le binding `environment = dev` du projet. Si le projet n'a pas de binding dev, la compilation (`dbt parse`/`compile`) reste possible, l'exécution est refusée avec un message clair.
- **Garde Jinja déterministe** sur tout fichier `.sql` / `.yml` (humain ou générateur) : liste de constructions interdites en v1 (§6.3). Refus à l'enregistrement, message à la ligne.
- **Validateur M14 pour tous** : `sql_validator.py` s'applique au SQL compilé de tout modèle silver et gold, quel que soit l'auteur.
- **Concurrence optimiste** : chaque fichier porte un `version` entier ; toute écriture passe `if_version`. Conflit → 409 avec le contenu courant. Pas d'édition collaborative temps réel en v1.
- **Chemins** : relatifs à la racine du projet dbt, normalisés, sans `..`, sans lien symbolique, extensions autorisées `.sql`, `.yml`, `.yaml`, `.md`, `.csv` (seeds). Taille maximale par fichier (constante `WORKSPACE_MAX_FILE_BYTES`, défaut 512 Ko).
- **RBAC — l'API est la source de vérité** : lecture pour qui peut lire le projet (M9, admin en lecture seule compris) ; toute écriture via `get_owned_project`. Le mode lecture seule de l'UI ne suffit pas.
- **`has_pending_changes`** : tout enregistrement de fichier le passe à `true` (réutilise le mécanisme existant de redéploiement).
- **Schémas Pydantic v2** ; migration **Alembic** dédiée par étape ; `.env.example` : ajout de `DBT_PACKAGES_CACHE_DIR`, `DBT_RUNNER_TIMEOUT_S` (défaut 60), `WORKSPACE_MAX_FILE_BYTES`.
- **Erreurs** : lisibles, positionnées (fichier, ligne, colonne) quand dbt ou sqlglot les fournissent ; jamais de stack trace brute.
- **Thème** : tokens habituels (`--bg #F5F7F9`, `--surface #FFFFFF`, `--border #E6EAEF`, accent `#E57200`) ; code, chemins et diffs en **JetBrains Mono** ; thème Monaco clair aligné sur les tokens. Badges de statut avec libellé texte, jamais la couleur seule.

---

## 3. Étape 1 — Espace de travail persistant & explorateur en lecture (le socle)

### 3.1 Objectif
Arrêter de jeter le projet dbt généré : le **matérialiser** dans l'espace de travail du projet, faire en sorte que le **build déploie l'espace de travail**, et afficher une arborescence + Monaco **en lecture seule**. Rien n'est encore éditable ; le déploiement doit être **byte-identique** à aujourd'hui.

### 3.2 Modèle — `ProjectFile` (nouvelle table `project_files`)
- `id`, `project_id` (FK), `path` (unique par projet), `content` (texte), `content_hash` (SHA-256),
- `base_content` (texte, nullable) + `base_hash` : dernière version écrite par un générateur,
- `generator` (nullable) : `dbt_project | gold_builder | test_renderer | agent | none` — qui a produit la base,
- `dataset_id` (FK nullable → `MedallionDataset`) : lien fichier ↔ dataset pour les modèles,
- `version` (int, incrémenté à chaque écriture), `updated_by`, `updated_at`, `created_at`.

Dérivé (non stocké) : `is_modified = content_hash != base_hash` (un fichier sans base, créé à la main, est `origin = code`).

### 3.3 Service — `services/workspace.py`
- `materialize(project)` : appelle `dbt_project.py` **tel qu'aujourd'hui**, puis écrit chaque fichier produit (hors `profiles.yml`) avec `content = base_content`. Idempotent : un fichier inchangé n'incrémente pas `version`.
- `export_tree(project) -> {path: content}` : l'arborescence déployable.
- **Rebranchement du build** : `POST /{pid}/build` appelle `materialize` si l'espace de travail est vide (premier passage / migration), puis déploie `export_tree` + `profiles.yml` rendu depuis le binding. `version_snapshot.capture` (M8) prend `export_tree` comme `dbt_project_snapshot` — mécanique M8 inchangée.

### 3.4 Migration Alembic (backfill)
Pour chaque projet existant : `materialize` depuis la définition courante des datasets. Aucun fichier n'est `is_modified` après migration. Si le projet a une `active_version_id`, vérifier que l'espace de travail matérialisé est **identique** au `dbt_project_snapshot` actif (hors `profiles.yml`) ; tout écart est journalisé (il signalerait une génération non déterministe — à corriger, pas à masquer).

### 3.5 Endpoints (`/api/medallion/projects/{pid}/workspace`)
- `GET /tree` : arborescence (chemins, statut `generated | modified | code`, `dataset_id`, `version`).
- `GET /file?path=` : contenu + métadonnées.
- `GET /file/diff?path=&against=base|active_version` : diff unifié.

### 3.6 Frontend — onglet **« Code »** dans `/medallion`
- Panneau gauche : arborescence (`models/bronze`, `models/silver`, `models/gold`, `macros/`, `tests/`, `seeds/`, `dbt_project.yml`, `packages.yml`) ; icône par type ; badge de statut.
- Centre : Monaco en lecture seule, onglets de fichiers ouverts.
- Depuis un nœud du canvas : action **« Voir le code »** ouvre son fichier.

### 3.7 Définition du « terminé » (étape 1)
1. Après migration, tout projet existant a un espace de travail ; **aucun** fichier `modified`.
2. Un build après migration dépose un projet dbt **byte-identique** (hors `profiles.yml`) à celui qu'aurait produit le build d'avant le module.
3. L'onglet Code affiche l'arborescence et le contenu ; `profiles.yml` n'apparaît nulle part (UI ni API).
4. Un admin non propriétaire voit l'onglet en lecture ; aucun endpoint d'écriture n'existe encore.

---

## 4. Étape 2 — Édition & synchronisation code → canvas

### 4.1 Objectif
Rendre **tous** les fichiers éditables (hors fichiers gérés listés §4.5), créer / renommer / supprimer des fichiers, et resynchroniser les `MedallionDataset` depuis le code après chaque enregistrement.

### 4.2 Écriture
`PUT /file` `{path, content, if_version}` :
1. Contrôles : propriété (M9), chemin (§2), taille, `if_version` (409 sinon).
2. **`jinja_guard`** (§6.3) → 422 positionné si construction interdite.
3. Écriture, `version += 1`, `has_pending_changes = true`, ligne d'audit.
4. **`workspace_sync.sync(project)`** (§4.3). Si `dbt parse` échoue, le fichier **est** enregistré (on ne perd jamais le travail de l'utilisateur) mais le projet passe en état **« parse en erreur »** : erreurs affichées, build bloqué tant que non corrigé, canvas figé sur le dernier état synchronisé.

`POST /file` (création), `POST /file/move` (renommage), `DELETE /file` : mêmes contrôles.

### 4.3 Synchronisation — `services/workspace_sync.py`
Sur un répertoire temporaire (espace de travail + `profiles.yml` factice sans connexion), `dbt parse` → `manifest.json`, puis :
- **modèle existant** (`dataset_id` lié) : `MedallionDataset.sql` ← corps du modèle, `materialization` ← `config`, `upstream_dataset_ids` ← résolution des `ref()` / `source()` **par nom** (même clé stable que M8), `description` ← schema YAML ;
- **nouveau fichier `models/silver|gold/*.sql`** : crée un `MedallionDataset` de la couche correspondante (`origin = code`), lié au fichier ;
- **fichier de modèle supprimé** : la suppression d'un fichier lié à un dataset exige une **confirmation explicite** côté UI (avec l'analyse d'impact §7) ; le dataset est alors supprimé par la logique CRUD M3 ;
- **validation de lignée M3** conservée : une `ref()` vers une couche supérieure ou égale est une erreur de sync (même règle que le CRUD).

Bronze : l'**ingestion** (source, `load_mode`, clé incrémentale, emplacement MinIO) reste une configuration du control plane — ce n'est pas du dbt. Les `sources.yml` sont éditables (descriptions, tests de source), mais une source bronze se crée toujours par le canvas / l'import M6.

### 4.4 Éditabilité visuelle
`MedallionDataset` gagne `code_modified` (booléen dérivé de `is_modified` du fichier lié). Si `true` :
- badge **« Modifié en code »** sur le nœud du canvas ;
- formulaire déclaratif (gold en vocabulaire fermé M12/M14, paramètres de génération) **en lecture seule**, avec le lien « Ouvrir dans l'éditeur » ;
- lignée, aperçu M10, runs, qualité : **inchangés**.
Pour un silver, dont la forme déclarative **est** déjà du SQL, l'édition depuis le panneau latéral et depuis l'éditeur écrivent le **même fichier** (même `if_version`).

### 4.5 Fichiers gérés (lecture seule en v1)
- `packages.yml` : piloté par l'extension M16 (versions épinglées, cache local) — un paquet non disponible localement casserait `dbt deps` sur un tenant sans internet.
- `profiles.yml` : absent (§2).
- Le **DAG** Airflow n'est pas dans l'espace de travail : il reste rendu par `dag_render.py` (M17 y résout `dag_id` et connexions).

### 4.6 Frontend
Monaco éditable, indicateur « non enregistré », `Ctrl+S`, bandeau d'erreur de parse, menu contextuel de l'arborescence (nouveau fichier, renommer, supprimer), conflit 409 → proposition de recharger ou de comparer.

### 4.7 Définition du « terminé » (étape 2)
1. Modifier le SQL d'un gold généré dans l'éditeur → le nœud passe « Modifié en code », son formulaire est en lecture seule, sa lignée est recalculée depuis les `ref()`.
2. Créer `models/silver/stg_patients_clean.sql` avec une `ref()` vers un bronze → un nouveau nœud silver apparaît sur le canvas, relié.
3. Une `ref()` d'un silver vers un gold est rejetée en sync avec un message clair ; le fichier reste enregistré, le build est bloqué.
4. Un `{{ env_var('...') }}` est refusé à l'enregistrement, erreur positionnée à la ligne.
5. Deux onglets éditent le même fichier : le second enregistrement reçoit 409, rien n'est écrasé.
6. Un non-propriétaire reçoit 403/404 sur toute écriture, même en appelant l'API directement.

---

## 5. Étape 3 — Régénération par fusion à trois voies & résolution des conflits

### 5.1 Objectif
Rebrancher **tous** les générateurs sur l'espace de travail via `workspace_merge`, pour qu'aucune modification humaine ne soit jamais perdue.

### 5.2 Service — `services/workspace_merge.py`
`apply_generated(project, {path: new_content}, generator, trigger)` — pour chaque fichier :
- n'existe pas → création (`base = content = new`) ;
- intact (`content_hash == base_hash`) → `content = base = new` ;
- modifié et `new == base` (la génération n'a pas changé) → **rien** ;
- modifié et `new != base` → `git merge-file -p --diff3 ours base theirs` :
  - fusion propre → **proposition** : `ProjectFileConflict` en statut `proposed` avec le résultat fusionné ; rien n'est écrit tant que l'utilisateur n'a pas accepté ;
  - conflit → `ProjectFileConflict` en statut `open` avec marqueurs.
- Dans tous les cas où une proposition ou un conflit existe, la **nouvelle base** est conservée dans le conflit et ne remplace `base_content` qu'à l'acceptation / résolution.

Générateurs rebranchés : `dbt_project.py` (sur toute modification canvas / CRUD dataset), `gold_builder.py`, `dbt_test_renderer.py` (M16 ext), exécution du plan de l'agent M13, **restauration M8** (§5.4).

### 5.3 Modèle — `ProjectFileConflict` (nouvelle table `project_file_conflicts`)
`id`, `project_id`, `path`, `base_content`, `ours_content`, `theirs_content`, `merged_content` (avec ou sans marqueurs), `status` (`proposed | open | resolved | discarded`), `generator`, `trigger` (`canvas | agent | quality | gold_spec | restore`), `created_at`, `resolved_by`, `resolved_at`.

### 5.4 Restauration M8
Restaurer une version **remplace** l'espace de travail par son `dbt_project_snapshot` et réaligne les bases sur ce contenu (la restauration est un acte explicite de l'utilisateur, déjà confirmé par M8). Avant d'exécuter, l'UI de restauration liste les fichiers `modified` qui seront remplacés (avertissement, pas de fusion).

### 5.5 Endpoints
- `GET /conflicts` · `GET /conflicts/{cid}`
- `POST /conflicts/{cid}/accept` (proposition) · `POST /conflicts/{cid}/resolve` `{content}` · `POST /conflicts/{cid}/discard` (garder la version humaine, la nouvelle base est adoptée pour ne pas reproposer la même fusion).

### 5.6 Règles de blocage
Tant qu'un conflit est `open` ou `proposed` sur un projet : **build bloqué**, bandeau dans `/medallion` et dans le stepper M13 (« N fichiers à arbitrer »). Un générateur relancé sur un fichier ayant déjà un conflit ouvert **met à jour** ce conflit (nouveau `theirs`), il n'en empile pas un second.

### 5.7 Frontend
Vue **« À arbitrer »** : liste des propositions et conflits ; `DiffEditor` Monaco (proposition : diff base→fusion avec Accepter / Refuser) ; conflit : trois colonnes (ma version / génération / résultat éditable) avec navigation entre blocs.

### 5.8 Définition du « terminé » (étape 3)
1. Gold modifié en code (commentaire + filtre ajoutés), puis dimension ajoutée depuis le canvas → fusion propre proposée, contenant **les deux** changements ; rien n'est écrit avant acceptation.
2. Même ligne modifiée des deux côtés → conflit ouvert, build bloqué, résolution manuelle → build débloqué.
3. Un fichier jamais édité est régénéré directement, sans proposition (comportement actuel).
4. Activer un check M16 matérialisé dans un `schema.yml` modifié à la main → la propriété `data_tests:` est fusionnée sans perdre les tests écrits à la main.
5. Rejouer un générateur sans changement de définition ne crée **aucune** proposition.

---

## 6. Étape 4 — Compiler & exécuter en dev

### 6.1 Objectif
Donner la boucle « modifier → compiler → voir l'erreur à la ligne → tester sur dev → voir les données ».

### 6.2 Service — `services/dbt_runner.py`
- Répertoire temporaire par invocation : `export_tree` + `profiles.yml` rendu depuis le **binding dev** + paquets depuis `DBT_PACKAGES_CACHE_DIR` (jamais de réseau).
- Sous-processus `dbt` avec timeout `DBT_RUNNER_TIMEOUT_S`, `--no-use-colors`, `--log-format json` ; sortie parsée en erreurs structurées `{path, line, column, message}`.
- **Un seul run concurrent par projet** (verrou consultatif Postgres, même mécanique que le File Watcher M6) ; refus lisible si occupé.
- Répertoire détruit après usage, succès ou échec.

`compile(project, select)` → `dbt compile --select <select>` : renvoie le SQL compilé par modèle + erreurs. Puis `sql_validator` M14 sur le SQL compilé des modèles silver et gold sélectionnés (§12 : politique de blocage).
`run_dev(project, select)` → `dbt build --select <select>` sur le binding dev uniquement : renvoie états par nœud, résultats de tests, durée.

### 6.3 Garde Jinja — `services/jinja_guard.py`
Analyse statique (AST Jinja2 + motifs) à l'enregistrement **et** avant compilation. Interdits en v1 : `env_var`, `run_query`, `adapter.execute`, `statement` bloc, `modules.*`, `log` sur des variables de contexte, `pre_hook` / `post_hook` / `on-run-start` / `on-run-end` contenant autre chose que des `GRANT` déclarés, fichiers `models/**/*.py` (modèles Python dbt). Liste versionnée en code, pas en base.

### 6.4 Endpoints
- `POST /compile` `{select?}` (défaut : fichiers modifiés depuis le dernier build).
- `POST /run-dev` `{select}` (obligatoire, pas de run complet depuis l'éditeur en v1).
- Lecture seule pour les non-propriétaires : `compile` autorisé (aucun effet de bord), `run-dev` réservé au propriétaire.

### 6.5 Frontend
Barre d'actions de l'éditeur : **Compiler** · **Exécuter en dev** · **Aperçu**. Erreurs en markers Monaco + panneau « Problèmes » cliquable. Onglet **« SQL compilé »** côte à côte avec le Jinja. Après `run-dev` réussi : aperçu M10 du modèle sur le warehouse dev dans le même écran. Badge d'environnement **dev** visible en permanence sur la barre d'exécution.

### 6.6 Définition du « terminé » (étape 4)
1. Une faute de syntaxe SQL dans un silver apparaît en marker à la bonne ligne après « Compiler ».
2. Le SQL compilé (Jinja résolu) s'affiche à côté du fichier.
3. « Exécuter en dev » sur un gold modifié le matérialise sur le warehouse **dev** et affiche l'aperçu ; aucune requête n'atteint le warehouse prod (vérifié par les logs de connexion).
4. Un projet sans binding dev : compile OK, run-dev refusé avec message clair.
5. Aucun appel réseau sortant pendant compile / run (paquets servis depuis le cache).
6. Deux « Exécuter en dev » simultanés sur un même projet : le second est refusé proprement.

---

## 7. Étape 5 — Analyse d'impact & publication

### 7.1 Objectif
Empêcher qu'une modification de code casse silencieusement ce qui est en aval (datasets Superset, dashboards, contrôles qualité, exports), et tracer toute modification.

### 7.2 Service — `services/impact.py`
Pour les modèles modifiés depuis la version active : colonnes de sortie avant / après (via `sqlglot` sur le SQL compilé ; repli sur un `SELECT ... LIMIT 0` sur le warehouse dev si le `SELECT *` empêche la résolution), puis croisement avec :
- modèles dbt en aval (manifest) ;
- `superset_publications` (M11) et `dashboard_specs` (M12) : colonnes utilisées ;
- `DataQualityCheck` (M16) portant sur les colonnes ;
- exports CSV gold (extension M11).
Résultat : liste des éléments impactés, par sévérité (`colonne supprimée`, `colonne renommée probable`, `type changé`).

### 7.3 Publication
Le build (et donc la version M8) intègre une étape **« Revue des changements de code »** quand des fichiers ont été modifiés depuis la version active : diff par fichier + analyse d'impact. Impacts **non bloquants** par défaut (confirmation explicite requise), à l'exception de ce qu'un check M16 en `Bloquer` bloque déjà — ce module n'invente aucun gate. Pré-conditions de build : parse OK, aucun conflit ouvert, compilation OK.

### 7.4 Audit — `project_file_audit`
`id`, `project_id`, `path`, `action` (`create | update | move | delete | accept_merge | resolve | discard`), `actor_id` (humain) ou `generator`, `content_hash_before`, `content_hash_after`, `created_at`. Consultable dans l'onglet Code (historique d'un fichier). Jamais de contenu de données, uniquement des hash de fichiers de code.

### 7.5 Définition du « terminé » (étape 5)
1. Supprimer une colonne gold publiée dans Superset → le build affiche l'impact (dataset Superset + chart + check M16 concernés) et exige une confirmation.
2. Le build d'un projet modifié en code crée une `MedallionVersion` dont le `dbt_project_snapshot` est exactement l'espace de travail ; la restauration de cette version restitue les fichiers modifiés.
3. La promotion M17 de cette version vers prod déploie les fichiers modifiés **sans** passer par l'éditeur ni régénérer.
4. L'historique d'un fichier montre qui (ou quel générateur) l'a modifié et quand.

---

## 8. Modèle de données (récapitulatif)

- `project_files` — l'espace de travail : contenu courant, base générée, générateur, lien dataset, version optimiste.
- `project_file_conflicts` — propositions de fusion et conflits en attente d'arbitrage.
- `project_file_audit` — journal des écritures (hash, jamais de données).
- `MedallionDataset` : ajout `origin` (`visual | code`) ; `code_modified` exposé en lecture (dérivé du fichier lié).
- `MedallionProject` : ajout `workspace_parse_status` (`ok | error`) + `workspace_parse_errors` (JSONB).

Liens clés : un `MedallionProject` a un espace de travail ; un fichier de modèle est lié à au plus un `MedallionDataset` ; une `MedallionVersion` (M8) fige l'espace de travail au build ; les bindings (M17) fournissent le `profiles.yml` à la volée, jamais stocké.

---

## 9. Roadmap de construction

1. **Étape 1 — Espace de travail & explorateur en lecture** : `project_files`, `workspace.py`, migration + vérification byte-identique, build rebranché, onglet Code lecture seule. Démo = §3.7.
2. **Étape 2 — Édition & sync** : écriture, `jinja_guard`, `workspace_sync` (dbt parse), badge « Modifié en code », fichiers gérés. Démo = §4.7.
3. **Étape 3 — Fusion à trois voies** : `workspace_merge`, `project_file_conflicts`, rebranchement des générateurs, vue « À arbitrer ». Démo = §5.8.
4. **Étape 4 — Compiler & exécuter en dev** : `dbt_runner`, cache de paquets, markers, SQL compilé, run dev + aperçu. Démo = §6.6.
5. **Étape 5 — Impact & publication** : `impact.py`, revue des changements au build, audit. Démo = §7.5.

---

## 10. Définition du « terminé » global

Un engineer ouvre l'onglet Code de son projet pharmacie, parcourt l'arborescence comme dans Talend, réécrit librement le mart gold généré, ajoute une macro et un test singulier, compile, corrige l'erreur signalée à la ligne 14, exécute en dev et voit les nouvelles lignes dans l'aperçu. Il revient sur le canvas, ajoute une dimension à un autre gold : la plateforme lui **propose** une fusion au lieu d'écraser quoi que ce soit. Au build, il voit que sa modification casse un chart Superset, confirme en connaissance de cause, et une nouvelle version M8 est créée ; il la promeut en prod via M17. Aucun secret n'a été affiché, aucun shell n'a été ouvert, aucune requête n'a touché la prod depuis l'éditeur, aucun paquet n'a été téléchargé depuis internet — et un projet que personne n'a édité en code continue de fonctionner exactement comme avant.

---

## 11. Hors périmètre v1 & évolutions

- **Intégration Git** (GitHub, Azure DevOps, dépôt par projet) : l'espace de travail est conçu comme un *working tree* — publier = commit, générateurs = branche technique, fusion = `merge`. Module dédié.
- **Reconnaissance du SQL arbitraire** pour réactiver l'édition visuelle d'un modèle modifié (parsing sqlglot vers le vocabulaire fermé gold) : seulement sur signal réel.
- **Édition du DAG** Airflow : exclue (M17 y résout `dag_id` et connexions).
- **Édition collaborative temps réel**, **LSP dbt** (autocomplétion `ref()` / colonnes) : l'autocomplétion des noms de modèles depuis le manifest est une amélioration simple à ajouter après la v1.
- **Modèles Python dbt** et **paquets arbitraires** : interdits en v1.
- **Run complet depuis l'éditeur** : non, le run complet reste `POST /{pid}/run`.

---

## 12. §12 — Décisions à confirmer avant de coder

1. **Code = source de vérité** (§0) : c'est une évolution du principe *declarative-first*. À valider explicitement, car tout le module en découle (générateurs rebranchés sur la fusion, canvas en projection).
2. **Perte de l'édition visuelle pour un modèle modifié** : proposé, un modèle dont le fichier diverge de sa génération passe en « Modifié en code » (formulaire lecture seule, lignée et aperçu conservés). Alternative coûteuse : reconnaître le SQL pour garder le formulaire.
3. **dbt dans l'image du control plane** (§1) : proposé, pour compile / run dev sans passer par Airflow. Alternative : tâche Airflow éphémère sur la stack dev (plus lent, pas d'erreur synchrone). La version dbt doit être **strictement** celle de la stack du tenant.
4. **Politique du `sql_validator` pour le code humain** : proposé, violations de sûreté (écriture, DDL, table hors lignée) **bloquantes** ; règles de style / grain en **avertissement**. Pour le SQL IA, la politique M14 reste inchangée.
5. **Liste de la garde Jinja** (§6.3) : à confirmer, en particulier l'interdiction de `run_query` (utilisée par certains paquets communautaires) et des hooks.
6. **Suppression d'un fichier de modèle = suppression du dataset** (§4.3), avec confirmation et impact. Alternative : dataset orphelin conservé en brouillon.
7. **`discard` d'une proposition adopte la nouvelle base** (§5.5), pour ne pas reproposer la même fusion à chaque régénération. À confirmer.
8. **Ingestion bronze hors espace de travail** (§4.3) : la configuration d'ingestion reste déclarative ; seuls les `sources.yml` sont éditables.
