# Module 17 — Promotion dev → prod : environnements & bindings — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT », du Module 3 (Médaillon), du Module 8 (Versionnement) et du Module 9 (Propriété). Construis **strictement dans l'ordre des trois étapes** (§7), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». **Réutilise l'existant, ne recrée rien.** Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** : les projets existants continuent de se builder, s'exécuter, se versionner et se restaurer à l'identique.

---

## 0. Vision & ordre de dépendance

Le scénario métier, mot pour mot : un data engineer met au point une architecture médaillon sur un **serveur de développement** — il itère, corrige son SQL silver, ajuste ses marts gold, casse et répare sans conséquence. Quand il est satisfait, il veut **la faire tourner en production** sur un autre serveur, **sans reconstruire quoi que ce soit à la main**, et avec la garantie que ce qui tournera en prod est *exactement* ce qu'il a validé en dev. Aujourd'hui il n'a qu'un seul environnement : tester, c'est tester sur la prod. Pour un client santé ou public sector, c'est rédhibitoire. Ce module lui donne un geste unique et sûr : **« Déployer sur la prod »**.

**Parti pris central : un seul projet logique, deux liaisons d'environnement (bindings).** La **logique** d'un projet médaillon — datasets, lignée, SQL silver, marts gold, tests qualité — est **indépendante de l'environnement**. Seule la **liaison** change : quelle stack Airflow, quel warehouse Postgres, quel object store MinIO, quelles sources d'ingestion, quel `schedule`, quel `target` dbt. « Déployer sur la prod » = redéployer **la même version figée** contre le binding prod. Une seule source de vérité pour la logique → **aucun drift possible** entre dev et prod. C'est la logique des targets dbt, portée au niveau du produit.

**Parti pris de fidélité, hérité du Module 8 : on promeut une version, on ne régénère pas.** Une `MedallionVersion` (Module 8) capture la définition du pipeline **sans** ses liaisons d'infra, avec les credentials réinjectés au déploiement — elle est **agnostique à l'environnement par construction**. La promotion exploite exactement cette propriété : elle prend la version **active sur le binding dev** (donc une version déployée et validée, jamais un brouillon vivant) et **redéploie ses artefacts figés** sur le binding prod. Ce qui tourne en prod est **byte-identique en logique** à ce qui a été validé en dev. Seuls deux éléments sont **résolus au déploiement**, pas figés dans l'instantané : le `dag_id` (suffixé par environnement) et les **connexions Airflow** (résolues vers les sources du binding cible). C'est une extension directe du principe M8 « les credentials sont réinjectés au déploiement » — pas une entorse.

**Parti pris d'environnement (v1) : le tag vit sur le serveur.** Un serveur porte un `environment` (`dev | prod`) ; **un serveur = un environnement**. Deux serveurs distincts, un pour dev et un pour prod. Ce choix est **réversible** : si un petit client veut un jour cohabiter dev et prod sur une seule machine, on descendra le tag au niveau de la stack sans toucher au modèle de binding. On l'active sur signal réel, pas avant. Le tag serveur sert aussi de **garde-fou** : à la création d'un binding prod pointant vers une stack hébergée sur un serveur étiqueté `dev`, on **avertit** (sans bloquer).

**Parti pris de mapping des sources : suggéré, mais validé à la main.** Les sources d'ingestion référencées par les datasets bronze (ex. l'Oracle ERP du client) sont des `data_sources` **distinctes** en dev et en prod (host, credentials différents). Le warehouse et l'object store, eux, sont des champs **du binding** (choisis directement à sa création). Pour tout le reste — les sources bronze — la promotion **pré-remplit une suggestion** de correspondance dev→prod par nom/type pour gagner du temps, **mais chaque ligne reste à confirmer explicitement** et le premier déploiement prod est **bloqué** tant qu'une source n'est pas reliée. Jamais de mapping silencieux par convention : un mis-mapping, sur de la donnée santé, c'est un pipeline prod qui lit (ou écrit) au mauvais endroit.

**Parti pris de gate qualité : la promotion n'invente aucun gate.** Elle **respecte les sévérités déjà déclarées** (Module 16) : un check en `Bloquer` bloque la promotion comme il bloque un run ; les checks `Observer seulement` / `Prévenir` **remontent en avertissement** dans le diff de promotion, sans bloquer. Cohérent avec l'invariant produit « `Observer seulement` par défaut ». La qualité reste opt-in, jamais un gate imposé par ce module.

**Parti pris d'écriture : promouvoir, c'est écrire.** La promotion vers prod est une opération d'écriture sur le projet → réservée à son **propriétaire** (Module 9). Un admin, en lecture seule sur les projets d'autrui, **ne peut pas** promouvoir un projet qu'il ne possède pas.

**Prérequis** : Modules 0, 1, 2, 3, 8, 9 terminés. Le Module 16 (qualité) est **compatible** mais non requis — sans lui, aucun check ne bloque, le comportement dégrade proprement. Ce module **étend** les modèles `Server`, `MedallionProject`, réutilise `services/dbt_project.py`, `services/dag_render.py`, `services/airflow_api.py`, `services/deploy.py`, les mécaniques M8 (`MedallionVersion`, `active_version_id`) et M9 (`owner_id`, `get_owned_project`) — **à étendre, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

**Aucune dépendance nouvelle.** Python 3.12, FastAPI async, SQLAlchemy 2.x, Alembic, Pydantic v2, PostgreSQL applicatif — tout est déjà présent.
- **Déploiement par binding** : réutilise `services/airflow_api.py` et `services/deploy.py` existants (création des connexions, dépôt SFTP du projet dbt + du DAG, reparse). Le chemin de `build` est **généralisé** pour opérer sur un binding, pas dupliqué.
- **Compilation** : réutilise `services/dbt_project.py` et `services/dag_render.py` ; la seule évolution est que le `dag_id` et les identifiants de connexion deviennent des **paramètres de rendu** résolus depuis le binding cible.
- **Stockage** : nouvelles tables `project_environment_bindings` et `binding_source_mappings` dans la base applicative. Aucun blob binaire.

---

## 2. Conventions transverses (héritées & spécifiques)

- **Une version est agnostique à l'environnement** (spécifique, non négociable) : l'instantané M8 ne contient **jamais** de `dag_id` suffixé ni d'identifiant de connexion en dur — ceux-ci sont résolus au déploiement depuis le binding. Un instantané qui embarquerait un `dag_id__prod` ou une connexion prod inline est un bug bloquant. C'est la condition qui rend « la même version tourne sur dev et prod » vraie par construction.
- **Aucun secret ne transite d'un environnement à l'autre** (spécifique, non négociable) : les connexions Airflow prod sont construites **exclusivement** depuis les credentials des `data_sources` **prod**. Jamais un secret dev n'est copié vers prod, ni l'inverse. La promotion transporte de la **logique**, pas des identifiants.
- **Isolation des runs par `dag_id`** : le `dag_id` est suffixé par environnement (`<base>__dev`, `<base>__prod`). Deux environnements sur la même instance Airflow (topologie non recommandée mais non interdite) ne collisionnent jamais ; les runs, historiques et logs restent séparés.
- **Idempotence** : promouvoir deux fois la même version vers prod est rejouable sans doublon ni effet de bord (le binding prod converge vers l'état déployé). Re-builder un binding déjà à jour ne casse rien.
- **Zéro régression** : le refactor en bindings est **transparent** pour les projets existants — un projet mono-environnement continue de fonctionner via son binding « home ». Toutes les nouvelles colonnes ont des défauts sûrs ; le chemin de build existant n'échoue jamais à cause de l'introduction des bindings.
- **RBAC — l'API est la source de vérité** : promotion et gestion des bindings passent par `get_owned_project` (M9). Le masquage UI ne suffit pas.
- **Schémas Pydantic v2** en entrée/sortie ; migration **Alembic** dédiée par étape ; `.env.example` inchangé (rien de neuf en config).
- **Erreurs** : messages lisibles, jamais de stack trace brute. Timeouts courts sur SSH / dépôt SFTP / API Airflow.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, `dag_id`, hôtes, numéros de version et diffs en **JetBrains Mono**. Badges d'environnement lisibles (dev / prod) avec une couleur distincte et un libellé texte (jamais la couleur seule).

---

## 3. Étape 1 — Environnement serveur & refactor en bindings (le socle structurel)

### 3.1 Objectif
Poser le tag `environment` sur le serveur, extraire les champs spécifiques à un environnement de `MedallionProject` vers une table `ProjectEnvironmentBinding` (une ligne par environnement), et **migrer les projets existants sans aucune régression**. À ce stade, aucun projet n'a encore de second environnement : chaque projet existant obtient **un seul binding « home »** reflétant sa configuration actuelle. Rien de visible ne change pour l'utilisateur, hormis le badge d'environnement.

### 3.2 Modèle — tag serveur
Ajouter sur `Server` :
- `environment` : enum `dev | prod`, **NOT NULL**. Backfill des serveurs existants → voir §10 (décision à confirmer ; défaut proposé `prod`).

### 3.3 Modèle — `ProjectEnvironmentBinding` (nouvelle table)
Champs **déplacés** de `MedallionProject` (ils deviennent par binding) :
- `airflow_stack_id` (FK `infra_stacks`), `object_store_source_id` (FK MinIO), `warehouse_source_id` (FK Postgres),
- `schedule` (cron, nullable), `target` (`dev | prod` dbt — préfixe de schémas), `dag_id`, `dag_file_path`, `status` (`draft | built | deployed | paused | error`),
- `active_version_id` (FK `medallion_versions`, nullable — **déplacé de M8**, chaque environnement suit sa propre version déployée).

Champs propres au binding :
- `id`, `project_id` (FK `MedallionProject`), `environment` (`dev | prod`), `is_home` (bool — le binding créé avec le projet, environnement de travail par défaut), `created_at`.
- **Contrainte d'unicité** `(project_id, environment)` : au plus un binding par environnement et par projet.

Champs **conservés** sur `MedallionProject` (le noyau agnostique) : `id`, `name`, `description`, `dbt_project_name`, `owner_id` (M9), `has_pending_changes` (édition depuis le dernier déploiement du binding home), `created_at`. Les `MedallionDataset` (datasets + lignée + SQL + tests) et les `MedallionVersion` (M8) **restent rattachés au projet** — ils sont agnostiques à l'environnement.

### 3.4 Migration Alembic (backfill — point de vigilance)
Dans **une seule révision**, testée sur une base contenant des projets réels avant toute suite :
1. Créer la colonne `Server.environment` **nullable**, backfiller (§10), passer en **NOT NULL**.
2. Créer `project_environment_bindings`.
3. Pour chaque `MedallionProject` existant, créer **un binding** `is_home=true` :
   - `environment` = celui du serveur portant `airflow_stack_id` du projet ;
   - recopier `airflow_stack_id`, `object_store_source_id`, `warehouse_source_id`, `schedule`, `target`, `dag_id`, `dag_file_path`, `status`, `active_version_id` **depuis le projet**.
4. Supprimer ces colonnes de `medallion_projects` **après** recopie vérifiée.

### 3.5 Backend — généralisation de l'accès
- Une dependency/​helper `get_project_binding(pid, environment)` charge le binding, réutilisant `get_owned_project` (M9) pour l'écriture.
- Toutes les lectures qui liaient un projet à sa stack/​warehouse/​source passent désormais par le **binding home** par défaut (comportement identique à aujourd'hui).

### 3.6 Frontend
- Dans l'écran `/medallion`, un **badge d'environnement** (dev / prod) sur l'en-tête du projet, reflétant le binding actif à l'écran (home par défaut).
- Dans `/servers`, à l'ajout/​édition d'un serveur : un **sélecteur d'environnement** (`dev | prod`), obligatoire.

### 3.7 Définition du « terminé » (étape 1)
1. Un serveur se crée/​s'édite avec un environnement `dev` ou `prod` obligatoire. *(CA1)*
2. Après migration, **chaque projet existant a exactement un binding `is_home`** reprenant sa config antérieure, et `medallion_projects` ne porte plus les champs déplacés. *(CA2)*
3. Un projet existant **se builde, s'exécute, se versionne et se restaure à l'identique** via son binding home — aucune régression M3/M8. *(CA3)*
4. Le badge d'environnement s'affiche. Aucun secret manipulé. Thème respecté.

---

## 4. Étape 2 — Déploiement par binding (généraliser le build existant)

### 4.1 Objectif
Faire opérer le build/​déploiement existant **sur un binding** plutôt que sur le projet en direct. Aucune fonctionnalité neuve visible : c'est le pivot technique qui rend la promotion possible à l'étape 3. Le `dag_id` devient suffixé par environnement, les connexions sont résolues depuis le binding.

### 4.2 Compilation & rendu résolus par binding
- `services/dag_render.py` : le `dag_id` rendu = `<base>__<environment>` ; les références de connexions Airflow sont résolues vers les connexions **du binding cible**.
- `services/dbt_project.py` : le `target` dbt et les schémas préfixés proviennent du binding.
- Au **build d'un binding** : (ré)créer les connexions Airflow depuis les sources du binding (warehouse, object store, et — étape 3 — sources bronze mappées), pousser le projet dbt, déposer le DAG suffixé, reparser. Réutilise intégralement `services/airflow_api.py`.
- La **capture de version M8** reste inchangée et agnostique : elle fige la définition, **pas** le `dag_id` suffixé ni les connexions (§2). `active_version_id` est posé **sur le binding** déployé.

### 4.3 Endpoints
- `POST /api/medallion/projects/{pid}/bindings/{env}/build` — build & déploie le binding (généralise l'actuel `POST /{pid}/build`). L'ancien endpoint devient un alias vers le binding home (compat).
- `GET /api/medallion/projects/{pid}/bindings` — liste les bindings (environnement, statut, version active, stack).

### 4.4 Frontend
- L'onglet build/​runs opère sur le binding **sélectionné** (home par défaut) ; un sélecteur d'environnement apparaît **uniquement** si le projet a plus d'un binding (sinon rien ne change à l'écran).

### 4.5 Définition du « terminé » (étape 2)
1. Le build du binding home produit **exactement** le même résultat qu'avant, avec un `dag_id` désormais suffixé `__dev` (ou `__prod` selon l'environnement du home). *(CA4)*
2. La version M8 capturée reste **agnostique** : réinspectée, elle ne contient ni `dag_id` suffixé ni connexion inline. *(CA5)*
3. `active_version_id` est posé sur le binding, plus sur le projet. Runs et logs isolés par `dag_id`. *(CA6)*

---

## 5. Étape 3 — Mapping des sources & promotion vers prod

### 5.1 Objectif
Offrir le geste **« Déployer sur la prod »** : créer (à la première fois) le binding prod, mapper les sources bronze dev→prod avec suggestion + validation manuelle, puis redéployer la version active du binding dev sur le binding prod — après un **diff de promotion confirmé** et le respect des sévérités qualité M16.

### 5.2 Modèle — `BindingSourceMapping` (nouvelle table)
Une ligne par source d'ingestion distincte du projet à relier pour le binding cible :
- `id`, `binding_id` (FK, le binding **prod**), `origin_source_id` (FK `data_sources` — la source dev référencée par un dataset bronze), `target_source_id` (FK `data_sources` — la source prod correspondante, **nullable** tant que non validée), `confirmed` (bool), `created_at`.
- **Contrainte** `(binding_id, origin_source_id)` unique.

Le **périmètre du mapping** = l'ensemble des `MedallionDataset.source_id` **distincts** des datasets bronze du projet. Le warehouse et l'object store ne sont **pas** dans cette table (ce sont des champs du binding).

### 5.3 Création du binding prod (première promotion)
1. Le bouton **« Déployer sur la prod »** n'apparaît que si un serveur `environment=prod` avec une stack Airflow existe (sinon : désactivé, infobulle « aucun environnement de prod défini »).
2. Au premier clic : un **assistant de configuration prod** —
   - choix de la **stack Airflow prod**, du **warehouse prod**, de l'**object store prod** (parmi les stacks/​sources du/​des serveur(s) prod) ; si la stack choisie est sur un serveur étiqueté `dev`, **avertissement** non bloquant (§0) ;
   - **mapping des sources bronze** : chaque source dev listée avec une **suggestion** de correspondance prod (match par nom/​type), **à confirmer ligne par ligne** ; le `target` dbt prod par défaut = `prod` ; `schedule` prod saisissable (souvent un cron, là où le dev est manuel).
3. Le binding prod est créé en `status=draft`. **Le déploiement reste bloqué** tant qu'une source bronze n'a pas de `target_source_id` confirmé.

### 5.4 Promotion (déploiement sur prod)
1. **Source de la promotion** : la version **active du binding home (dev)**. Si le binding dev n'a **jamais été déployé** (`active_version_id` null), la promotion est **refusée** (message explicite) — on ne promeut que du validé.
2. **Diff de promotion** (avant confirmation) : compare la version à promouvoir à la version **actuellement active en prod** (ou « déploiement initial » si prod n'a pas d'historique) — datasets ajoutés/​supprimés, SQL modifié, tests modifiés (réutilise `services/version_diff.py` de M8). Le diff affiche aussi le **récapitulatif de mapping** (chaque source dev → sa source prod) et les **avertissements qualité** M16 (`Observer`/`Prévenir`).
3. **Gate qualité** : si au moins un check `Bloquer` (M16) est en échec sur la version, la promotion est **bloquée** avec le détail ; les autres sévérités n'apparaissent qu'en avertissement.
4. **Confirmation explicite** (modal, corps `{confirm: true}`) nommant *quelle version part en prod* et *sur quelle stack*.
5. **Exécution** : redéploie les **artefacts figés** de la version (dbt + DAG), en résolvant au déploiement le `dag_id__prod` et les **connexions prod** (warehouse, object store, sources bronze mappées) ; pose `active_version_id` sur le binding prod ; `status=deployed`. **Aucun run n'est déclenché** — l'engineer lance quand il est prêt (cohérent M8).
6. **Idempotence & staleness** : « prod en retard » est **dérivé** de la comparaison des `active_version_id` dev vs prod (numéro de version M8). Aucun flag stocké redondant.

### 5.5 Endpoints
- `POST /{pid}/bindings/prod` — crée/​met à jour le binding prod (stack, warehouse, object store, schedule, target). Owner only.
- `GET /{pid}/bindings/prod/source-mappings` — liste les sources à mapper + suggestions. `PUT .../source-mappings/{origin_source_id}` — confirme une correspondance.
- `GET /{pid}/promote/preview` — diff de promotion (version dev active vs prod active) + mapping + avertissements/​blocages qualité.
- `POST /{pid}/promote` — **exige `{confirm: true}`** ; refuse si dev jamais déployé, si une source non mappée, ou si un check `Bloquer` échoue. Owner only. **Ne déclenche pas de run.**

### 5.6 Frontend (dans `/medallion`)
- Bouton **« Déployer sur la prod »** au niveau du projet (visible/​actif selon §5.3.1), réservé au propriétaire.
- **Assistant prod** (drawer) : liaisons prod + tableau de mapping des sources (colonne dev / suggestion prod / statut confirmé), bloquant tant qu'incomplet.
- **Modal de promotion** : diff (datasets vert/​rouge, SQL en diff mono, tests), récap de mapping, encart qualité (bloquants en rouge, avertissements en orange), confirmation nommant la version et la stack cible.
- Après promotion : bandeau discret « promu en prod depuis vN — aucun run déclenché » + bouton d'exécution habituel sur le binding prod. Badge **prod** distinct du badge **dev**.

### 5.7 Définition du « terminé » (étape 3)
1. « Déployer sur la prod » n'est proposé **que** si un environnement de prod existe. *(CA7)*
2. À la première promotion, chaque source bronze doit être **explicitement mappée** (suggestion pré-remplie), sinon le déploiement est **bloqué**. *(CA8)*
3. La promotion **refuse** un projet dont le binding dev n'a jamais été déployé. *(CA9)*
4. Le diff de promotion montre datasets/​SQL/​tests modifiés vs la version en prod + le récap de mapping + l'état qualité ; un check `Bloquer` en échec **bloque**, les autres **avertissent seulement**. *(CA10)*
5. Après confirmation, **la version active de dev est redéployée à l'identique** sur la stack prod (`dag_id__prod`, connexions prod), `active_version_id` prod mis à jour, **aucun run déclenché**, **aucun secret dev transféré**. *(CA11)*
6. Re-promouvoir la même version est idempotent ; « prod en retard de N versions » est correctement dérivé. *(CA12)*

---

## 6. Modèle de données (récapitulatif)

- `servers.environment` — `dev | prod`, NOT NULL.
- `project_environment_bindings` — une ligne par (projet, environnement) : `airflow_stack_id`, `object_store_source_id`, `warehouse_source_id`, `schedule`, `target`, `dag_id`, `dag_file_path`, `status`, `active_version_id` (M8, déplacé), `is_home`, unique `(project_id, environment)`.
- `binding_source_mappings` — une ligne par source bronze à relier pour un binding : `origin_source_id`, `target_source_id` (nullable jusqu'à validation), `confirmed`, unique `(binding_id, origin_source_id)`.
- `medallion_projects` — noyau **agnostique** : `name`, `description`, `dbt_project_name`, `owner_id`, `has_pending_changes`. Les champs d'environnement en sont **retirés**.
- `medallion_datasets`, `medallion_versions` — **inchangés**, rattachés au projet, agnostiques à l'environnement.

Liens clés : un projet a **1..2 bindings** (home = dev, plus éventuellement prod) ; une **version** (M8) est agnostique et peut être l'`active_version_id` de n'importe quel binding ; la **promotion** copie l'`active_version_id` de dev vers le binding prod en redéployant ses artefacts figés, connexions et `dag_id` résolus au déploiement.

---

## 7. Roadmap de construction

1. **Étape 1 — Environnement serveur & refactor en bindings** : `Server.environment`, table `ProjectEnvironmentBinding`, migration + backfill home, généralisation des accès. Démo = §3.7 (CA1–CA3).
2. **Étape 2 — Déploiement par binding** : `dag_id` suffixé + connexions résolues par binding, `POST .../bindings/{env}/build`, capture M8 agnostique, `active_version_id` sur le binding. Démo = §4.5 (CA4–CA6).
3. **Étape 3 — Mapping & promotion** : `BindingSourceMapping`, assistant prod, `promote/preview` (diff + qualité), `POST /promote` (confirmation, gate M16, pas de run). Démo = §5.7 (CA7–CA12).

Construire strictement dans cet ordre : pas de promotion (3) sans déploiement par binding (2), pas de déploiement par binding sans le refactor (1). À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 8. Définition du « terminé » global

Un serveur est étiqueté dev ou prod. Un data engineer met au point son projet médaillon sur son environnement de développement, itère et le déploie (binding dev). Quand il est prêt, il clique **« Déployer sur la prod »** — proposé seulement si un environnement de prod existe. La première fois, il choisit les liaisons prod (stack, warehouse, object store) et **mappe explicitement** chaque source d'ingestion dev vers son équivalent prod (une suggestion lui est pré-remplie, la validation reste manuelle et bloque tant qu'elle est incomplète). La plateforme lui montre un **diff** de ce qui va changer par rapport à ce qui tourne déjà en prod, l'état des tests qualité (un check bloquant l'empêche d'avancer, les autres l'avertissent seulement), puis lui demande **une confirmation** nommant la version et la stack cible. À la validation, **la version validée en dev est redéployée à l'identique** sur la stack prod — même logique, `dag_id` prod et connexions prod résolus au déploiement, **aucun secret dev transféré**, **aucun run déclenché** : l'engineer lance la prod quand il le décide. Un seul projet logique, deux liaisons, une seule source de vérité pour la logique, zéro drift. Aucune régression pour les projets mono-environnement existants, qui vivent désormais sur leur binding home sans rien changer à leur usage.

---

## 9. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Environnement au niveau stack** : autoriser dev et prod à cohabiter sur un même serveur (petit client) en descendant le tag `environment` de `Server` vers `InfraStack`. Le modèle de binding est déjà prêt ; seule la résolution du garde-fou change. À activer sur signal réel.
- **Environnement de recette/​staging** : le modèle `environment` est un enum — ouvrir un troisième palier (`staging`) est un ajout de valeur, pas un refactor. Le flux de promotion se chaîne (dev → staging → prod).
- **Promotion depuis une alerte M5** : « volume −97 % en prod » → proposer « revenir à la version prod précédente » (restauration M8 sur le binding prod) directement depuis l'alerte.
- **Auto-map par empreinte de schéma** : au-delà du match par nom, suggérer la correspondance dev→prod en comparant les schémas introspectés (M2) — toujours confirmé à la main.
- **Journal de promotions** : un historique dédié (qui a promu quelle version, quand, vers quelle stack) au-delà de la trace M8, pour l'audit public sector.
- **Garde d'écriture inter-environnement** : détecter et refuser qu'un binding prod pointe (via un mapping) vers une `data_source` déjà utilisée en dev en écriture — protection dure contre la contamination croisée.

---

## 10. §10 — Décisions à confirmer avant de coder

1. **Backfill de `Server.environment`** : quelle valeur pour les serveurs existants ? Proposition : **`prod`** (un serveur déjà en service est l'environnement réellement utilisé) — mais si les serveurs actuels du pilote sont des serveurs de mise au point, `dev` est plus juste. À trancher explicitement ; c'est la seule valeur non dérivable de l'existant.
2. **Garde-fou stack dev pour un binding prod** : avertissement non bloquant (proposé) ou blocage dur ? Proposé : **avertir**, pour ne pas empêcher une topologie légitime (une seule machine chez un petit client).
3. **`schedule` par défaut du binding prod** : reprendre le `schedule` du binding dev, ou forcer une saisie explicite en prod ? Proposé : **pré-remplir avec celui de dev mais exiger une confirmation** (un cron de prod n'est pas anodin).
4. **Suppression du binding prod** : autoriser un « dé-déploiement » de la prod (down du DAG prod + purge du binding) dans ce module, ou le repousser ? Proposé : **hors v1** — v1 crée et met à jour le binding prod, la dépose complète viendra avec le module d'arrêt de stack.
