# Module 11 — Restitution & consommation : publication vers Superset — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et des Modules 1 (Infrastructure), 3 (Médaillon), 7 (Orchestrateur), 9 (Propriété) et 10 (Aperçu canvas). Construis **strictement dans l'ordre des étapes** (§6), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** sur les modules existants (0-10).

---

## 0. Vision & ordre de dépendance

Aujourd'hui la donnée arrive jusqu'au **gold**… et s'y arrête. Superset est **déjà provisionné** par le Module 1 (service d'une stack, port 8088, admin + secret key chiffrés), mais le control plane ne lui **parle jamais** : c'est un conteneur qui tourne à côté, pas un maillon du workflow. Pour montrer une table gold à un client, l'engineer doit quitter la plateforme, ouvrir Superset à la main, recréer la connexion à la base, retrouver le schéma, taper le nom de la table — cinq minutes de plomberie, à refaire à chaque nouvelle table.

Ce module **ferme la boucle** : depuis le canvas `/medallion`, un clic sur un nœud gold le **publie** dans Superset — la connexion warehouse est créée (une fois, réutilisée), le dataset est créé, un lien direct est renvoyé. C'est le pendant **aval** du Module 10 : l'aperçu montre la donnée *pendant la construction* ; la publication la rend *consommable pour l'usage*.

**Parti pris central : le control plane devient client de l'API Superset, rien de plus.** Toute l'intégration se réduit à un **client d'API** (`services/superset_api.py`) et à une action « Publier ». Le reste de la plateforme (rendu dbt, DAG, runs, canvas, Module 5) ne change **pas d'une ligne**. Le module est **purement additif**.

**Parti pris de synchronicité : aucune asynchronie.** Contrairement au dépôt git (git-sync), l'API Superset est **synchrone** — le dataset apparaît immédiatement, le lien est renvoyé dans la foulée. Pas d'attente, pas de polling.

**Parti pris de premier rang : Superset devient une instance, comme Airflow au Module 7.** On promeut le service Superset en `SupersetInstance` (`origin` `platform | external`), **auto-enregistrée depuis la stack** au déploiement (même mécanique que `AirflowInstance` et que les `data_sources`). Cela prépare sans effort le « Superset externe du client » et donne un seul point de résolution des credentials.

**Parti pris de réutilisation des credentials : jamais de ressaisie.** La connexion que Superset doit ouvrir vers le warehouse est **construite à partir de la `DataSource platform` du projet** — creds déjà détenus par le control plane. L'engineer ne saisit ni URI, ni mot de passe, ni nom de table. La cible `(schéma, table)` est **dérivée du `MedallionDataset`**, exactement comme le Module 10.

**Parti pris d'idempotence & de cohabitation : on ne duplique jamais, on ne touche jamais au client.** Les objets créés dans Superset sont **préfixés `dp_`** (comme les DAG du Module 7) : une connexion par `(instance, warehouse)`, un dataset par `(projet, dataset gold)`. Republier **met à jour** au lieu de créer un doublon, et le control plane ne modifie **jamais** un objet que le client a créé lui-même dans son Superset. La frontière est dans le code, pas dans la discipline.

**Parti pris de sûreté : publier est une écriture, gouvernée par la propriété (Module 9).** Seul le **propriétaire** du projet peut publier (`get_owned_project`). L'admin en consultation ne publie pas les projets d'autrui. Seuls les nœuds **gold matérialisés** sont publiables (silver/bronze sont des étapes intermédiaires).

**Module optionnel et non régressif.** Un projet qui ne publie rien ne voit aucune différence. Aucun modèle existant n'est modifié ; les seuls points de contact sont **deux nouvelles tables applicatives**, **un client d'API**, **un endpoint** et **une action sur les nœuds gold** du canvas.

**Portée assumée de la v1 :** publication d'une **table gold en dataset Superset** + lien de retour. Le graphique/dashboard de démarrage est une **étape optionnelle** (§5). Le Superset **externe** du client, le reverse-ETL et la couche sémantique sont **hors périmètre** (§8).

**Prérequis** : Modules 0, 1, 3 terminés ; Module 9 requis (la propriété gouverne la publication) ; Module 7 recommandé (pattern d'instance réutilisé). Ce module s'appuie sur `services/connections.py`, `services/deploy.py`, le champ `InfraStack.services`, les modèles `InfraStack`, `DataSource`, `MedallionProject`, `MedallionDataset`, l'écran `/medallion` et son canvas — **à étendre, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

**Aucune dépendance nouvelle.** Tout est déjà présent (Python 3.12, FastAPI async, SQLAlchemy 2.x, Alembic, Pydantic v2, PostgreSQL applicatif ; React + Vite côté front).
- **Client d'API Superset** : `httpx` (async) — **déjà utilisé** pour l'API Airflow. Auth JWT + jeton CSRF, appels `/api/v1/...`.
- **Construction de l'URI warehouse** : réutilise la résolution de `data_sources` de `services/connections.py` (secrets Fernet). On construit une URI SQLAlchemy, on **ne recrée aucun connecteur**.
- **Migrations Alembic** : deux tables nouvelles (`superset_instances`, `superset_publications`) — voir §7.

---

## 2. Conventions transverses (héritées)

- **Secrets** : credentials admin Superset et creds warehouse chiffrés au repos (Fernet, `APP_SECRET_KEY`), **jamais renvoyés en clair** au frontend (`••••`), jamais loggués. Les creds warehouse transitent **vers Superset** (sur le réseau du client), jamais vers le navigateur de l'utilisateur.
- **Jamais de saisie sensible côté utilisateur** : URI, mot de passe warehouse, nom de table — tout est **dérivé** de l'existant (`DataSource platform` + `MedallionDataset`).
- **Idempotence stricte** : republier ne crée jamais de doublon ; objets `dp_`-préfixés, réconciliés via `superset_publications` (§7).
- **Cohabitation** : le control plane n'écrit/modifie/supprime **que** ses propres objets `dp_`. Un objet non géré n'est jamais touché.
- **Plancher de version d'API** : constante `SUPERSET_MIN_VERSION` (à figer au test sur l'image effectivement provisionnée par le Module 1), vérifiée au test de l'instance — comme `AIRFLOW_MIN_VERSION = "3.0.6"` du Module 7. Pas de valeur en dur éparpillée.
- **Schémas Pydantic v2** en entrée/sortie, validation stricte. `.env.example` mis à jour si besoin.
- **Erreurs** : messages lisibles, jamais de stack trace brute. Cas explicites côté API — Superset **injoignable**, **credentials admin invalides**, **version non supportée**, table gold **non matérialisée**, échec de création côté Superset. Timeouts réseau courts.
- **Zéro régression** : aucun modèle existant modifié ; l'action de publication est purement additive sur les nœuds gold.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / `--text #1D252D` / `--text-muted #5B6774` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, URLs / IDs / noms d'objets en **JetBrains Mono**. Focus clavier visible, `prefers-reduced-motion` respecté.
- **Rôles** : la **publication** (écriture) est réservée au **propriétaire** du projet (Module 9). La **consultation** de l'état publié suit la visibilité projet du Module 9. La déclaration d'une instance Superset **externe** (étape hors v1) serait réservée à `admin`.

---

## 3. Étape 1 — Instance Superset & client d'API (le socle)

### 3.1 Objectif
Promouvoir Superset en entité de premier rang, l'auto-enregistrer depuis les stacks qui le contiennent, et pouvoir le **tester** (joignabilité + credentials admin + version). Aucune publication à ce stade : le socle d'abord.

### 3.2 Modèle (nouvelle table + auto-enregistrement)

`SupersetInstance` (SQLAlchemy 2.x + Alembic) :
- `id`, `name`, `created_at`
- **`origin`** (`platform | external`) — même pattern que `data_sources` / `AirflowInstance` :
  - `platform` : dérivée d'une stack du Module 1 contenant Superset ; paramètres en lecture seule, cycle de vie lié à la stack.
  - `external` : déclarée par l'utilisateur (CRUD admin) — **hors v1**, le champ est prévu mais non exploité.
- `stack_id` (FK `infra_stacks`, nullable — renseigné si `origin=platform`)
- **API** : `base_url`, `admin_username`, `secret_encrypted` (mot de passe admin), `superset_version` (str — détectée au test), `verify_tls` (bool, défaut `true`)
- `status` (`unknown | reachable | unreachable | unsupported_version | bad_credentials`), `last_checked_at`

**Auto-enregistrement continu** : `services/deploy.py` — au déploiement d'une stack contenant Superset, créer/réactiver son `SupersetInstance` `platform` (base_url dérivée du serveur + port, creds admin déjà connus de la config du service) ; au `down`, la désactiver. **Même mécanique** que l'auto-enregistrement des `data_sources` (spec principale §6.4) et des `AirflowInstance` (Module 7 §3.2).

### 3.3 Service — client d'API
`services/superset_api.py` (nouveau) : encapsule l'accès. Un seul point de résolution `get_superset_config(instance)` déchiffre et renvoie URL + creds admin.
- **Auth** : `POST /api/v1/security/login` (creds admin, `provider=db`) → `access_token` JWT, **mis en cache**, renouvelé sur 401. (Comme le token Airflow.)
- **CSRF** : `GET /api/v1/security/csrf_token/` avec le bearer → jeton CSRF, **requis pour tout appel mutant** ; à joindre aux `POST`/`PUT`.
- **Version** : lecture de la version (endpoint dédié ou entête) → comparaison **sémantique** à `SUPERSET_MIN_VERSION` (tuples, pas de comparaison lexicale). En dessous → `status=unsupported_version`, message explicite avec la version détectée et le plancher requis.
- **Helpers idempotents** (utilisés à l'étape 2) : `ensure_database(...)`, `ensure_dataset(...)` — voir §4.2.
- Toute erreur remonte en statut lisible, **jamais** en stack trace.

### 3.4 Endpoints (`/api/superset-instances`)
- `GET /` — liste (origin, URL, statut, version, dernier test).
- `GET /{id}` — détail.
- `POST /{id}/test` — joignabilité + auth admin (token obtenu) + version ≥ plancher. Met à jour `status`.
- *(Hors v1, prévu)* `POST /` / `PUT /{id}` / `DELETE /{id}` (**admin**, external seulement) pour brancher un Superset client.

### 3.5 Frontend
Route `/orchestrators` **ou** section Infrastructure existante (au choix, cohérent avec `/servers` → onglet Stack) :
- **Liste des instances Superset** : nom, origine (badge « Géré par la plateforme »), URL (mono), version, statut, **« Tester la connexion »**.
- Lien **« Ouvrir Superset »** (nouvel onglet), comme le lien vers l'UI Airflow.
- Le service Superset dans le détail serveur (Module 1 §6.6) affiche désormais l'instance liée et son statut.

### 3.6 Définition du « terminé » (étape 1)
1. Le déploiement d'une stack contenant Superset **auto-enregistre** son `SupersetInstance` `platform` ; le `down` la désactive.
2. « Tester la connexion » valide joignabilité, credentials admin (token obtenu) et **version ≥ plancher** ; une version trop ancienne est refusée avec un message affichant la version détectée et le plancher requis.
3. Le mot de passe admin n'apparaît **jamais** en clair (API, logs, frontend).
4. Un lien « Ouvrir Superset » ouvre l'UI. Aucune publication encore. Zéro régression.

---

## 4. Étape 2 — Publier un dataset (le cœur)

### 4.1 Objectif
Depuis un **nœud gold matérialisé** du canvas `/medallion`, publier la table réelle en **dataset Superset** en un clic : garantir la connexion warehouse côté Superset (une fois), créer/mettre à jour le dataset, renvoyer le **lien direct**. Idempotent, propriété-gouverné, sans jamais toucher aux objets du client.

### 4.2 Service — publication idempotente
`services/superset_publish.py` (nouveau), orchestre via `superset_api.py` :

1. **Résolution de la cible** — réutilise la logique du Module 10 : `(data_source warehouse, schéma `gold`, table = `dbt_model_name`)` dérivée du `MedallionDataset`. Valide que la table **existe / est matérialisée** (`inspect()`), sinon statut `not_materialized`.
2. **`ensure_database`** — cherche dans `superset_publications` (ou par nom `dp_<project>_wh`) si la base Superset gérée existe pour ce `(instance, warehouse)` ; sinon `POST /api/v1/database/` avec l'**URI SQLAlchemy construite depuis la `DataSource platform`** (creds déchiffrés). Une base par `(instance, warehouse)`, réutilisée. Idempotent.
3. **`ensure_dataset`** — cherche le dataset géré `dp_<project>__<dataset>` ; s'il existe → `PUT /api/v1/dataset/{id}/refresh` (re-introspection des colonnes) ; sinon `POST /api/v1/dataset/` avec `{database: id, schema: "gold", table_name: "<table>"}`. Superset introspecte les colonnes seul.
4. **Persistance** — écrit/actualise un `SupersetPublication` (§7) : `(medallion_dataset_id, superset_instance_id, superset_database_id, superset_dataset_id, published_url, last_published_at, published_by)`.
5. **Retour** — `{status, superset_dataset_id, url, columns_count}`.

**Sûreté** : identifiants (schéma, table) **validés et quotés** — jamais de concaténation. Aucune écriture dans le warehouse (Superset lit). Cohabitation : on n'agit **que** sur les objets `dp_`-préfixés référencés dans `superset_publications`.

### 4.3 Endpoint (réutiliser `/api/medallion/projects`)
- `POST /{pid}/datasets/{did}/publish` — **écriture, `get_owned_project`** (Module 9). Corps optionnel `{superset_instance_id}` (défaut : l'instance `platform` de la stack du projet). Renvoie `{status, url, superset_dataset_id, columns_count}`.
  - `status` ∈ `ok | not_materialized | not_gold | unreachable | bad_credentials | superset_error`.
- `GET /{pid}/datasets/{did}/publication` — état publié (lecture, visibilité Module 9) : `{published: bool, url, last_published_at, published_by}`.
- `DELETE /{pid}/datasets/{did}/publication` — dépublier (**écriture, propriétaire**) : supprime le dataset géré côté Superset (jamais la base partagée si d'autres datasets en dépendent) et le `SupersetPublication`.

### 4.4 Frontend (dans l'écran `/medallion` existant)
- Sur un **nœud gold matérialisé**, action **« Publier vers Superset »** (dans le panneau de détail du nœud).
- Après succès, le panneau affiche : **« Publié ✅ — `dp_<project>__<dataset>` (N colonnes) »** + bouton **« Ouvrir dans Superset ↗ »** (le `published_url`).
- Une **pastille « Publié »** sur les nœuds gold déjà publiés (état lu via `GET .../publication`), avec date du dernier publish (mono).
- Bouton **« Republier »** (met à jour, ne duplique pas) et **« Dépublier »**.
- **États** : chargement, `not_materialized` (« lancez un run avant de publier »), `unreachable` / `bad_credentials` (message lisible), non-propriétaire (action masquée + refus API 404/403, Module 9).
- Zone claire, sidebar sombre, accent `#E57200`.

### 4.5 Définition du « terminé » (étape 2)
1. Sur un nœud **gold matérialisé**, « Publier » crée la base `dp_<project>_wh` (si absente) puis le dataset `dp_<project>__<dataset>` ; le lien ouvre le dataset dans Superset, prêt à explorer.
2. **Republier** après un changement de schéma **met à jour** le dataset (nouvelle colonne visible) **sans doublon** ; la base est réutilisée.
3. Un nœud **non matérialisé** renvoie « lancez un run avant de publier », **sans erreur** ; un nœud **silver/bronze** n'expose pas l'action.
4. Un **non-propriétaire** ne peut pas publier (action masquée **et** refus API — Module 9).
5. Un Superset **injoignable** ou des **creds invalides** donnent un message lisible, jamais une stack trace.
6. Le control plane ne touche **aucun** objet Superset créé par le client. Aucun secret en clair. Zéro régression sur un projet qui ne publie rien.

---

## 5. Étape 3 (optionnelle) — Graphique & dashboard de démarrage

### 5.1 Objectif
Que l'engineer arrive dans Superset sur **quelque chose de visible**, pas sur un dataset nu. À la publication, créer un **graphique de départ** et un **dashboard** `dp_<project>`, pré-câblés sur le dataset.

### 5.2 Service
Extension de `services/superset_publish.py` :
- `POST /api/v1/chart/` — un graphique par défaut inféré du schéma (ex. si une colonne date + une mesure : série temporelle ; sinon `count(*)` par première dimension catégorielle). Nommé `dp_<project>__<dataset>__starter`.
- `POST /api/v1/dashboard/` — un dashboard `dp_<project>` (créé une fois, réutilisé), auquel le graphique est rattaché. Idempotent, persisté dans `SupersetPublication` (champs `superset_chart_id`, `superset_dashboard_id`).
- Le `published_url` renvoyé pointe alors le **dashboard** plutôt que le dataset.

### 5.3 Définition du « terminé » (étape 3)
1. Publier crée un graphique de démarrage cohérent avec le schéma + un dashboard `dp_<project>` consultable en un lien.
2. Republier ne duplique ni le graphique ni le dashboard (mise à jour / réutilisation).
3. Si l'inférence de graphique échoue, la publication du **dataset** (étape 2) reste réussie — le dashboard est un bonus non bloquant.

---

## 6. Roadmap de construction

1. **Étape 1 — Instance & client d'API** : `SupersetInstance` + auto-enregistrement (`services/deploy.py`), `services/superset_api.py` (auth, CSRF, version, test), endpoints `/api/superset-instances`, UI liste + test + « Ouvrir Superset ». Démo = §3.6.
2. **Étape 2 — Publier un dataset** : `services/superset_publish.py` (`ensure_database` / `ensure_dataset` idempotents), `SupersetPublication`, endpoints `publish` / `publication` / dépublier, action + pastille sur le canvas. Démo = §4.5.
3. **Étape 3 (optionnelle) — Graphique/dashboard de démarrage** : extension de `superset_publish.py`, chart + dashboard `dp_`. Démo = §5.3.

Construire strictement dans cet ordre : on ne publie (2) pas sans instance testée (1), on n'ajoute un dashboard (3) que sur un dataset publié. À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 7. Modèle de données (récapitulatif)

- **`superset_instances`** — Superset promu en instance de premier rang (§3.2). `origin` (`platform | external`), `stack_id` (FK nullable), `base_url`, `admin_username`, `secret_encrypted`, `superset_version`, `verify_tls`, `status`, `last_checked_at`. Auto-enregistrée depuis la stack (`platform`), désactivée au `down`.
- **`superset_publications`** — trace idempotente du lien control plane ↔ objets Superset : `id`, `medallion_dataset_id` (FK), `project_id` (FK), `superset_instance_id` (FK), `superset_database_id`, `superset_dataset_id`, `superset_chart_id` (nullable, étape 3), `superset_dashboard_id` (nullable, étape 3), `published_url`, `published_by` (FK `users`), `last_published_at`. Contrainte d'unicité `(medallion_dataset_id, superset_instance_id)` → un dataset publié une fois par instance, réconcilié à la republication.

Les modèles existants (`MedallionProject`, `MedallionDataset`, `DataSource`, `InfraStack`) **ne changent pas** : la publication les lit, elle ne les modifie pas.

---

## 8. Définition du « terminé » global

Depuis le canvas d'un projet médaillon, le propriétaire clique « Publier vers Superset » sur un nœud gold matérialisé : le control plane s'authentifie sur le Superset `platform` de la stack, garantit (sans jamais la redemander) la connexion vers le warehouse à partir de la `DataSource` du projet, crée le dataset pointant `gold.<table>`, et renvoie un **lien direct** — la donnée est immédiatement explorable, sans quitter le control plane pour faire de la plomberie. Republier après un changement de schéma **met à jour** l'existant sans jamais dupliquer ; le control plane n'agit que sur ses objets `dp_`-préfixés et ne touche **jamais** ce que le client a bâti dans son Superset. Publier est une **écriture gouvernée par la propriété** (Module 9) ; seuls les nœuds gold matérialisés sont publiables ; un nœud non construit, un Superset injoignable ou des credentials invalides donnent un **message lisible**, jamais une stack trace. Le module vit entièrement dans le control plane, ne déploie aucun conteneur chez le tenant, ne manipule aucun secret en clair, et un projet qui ne publie rien tourne exactement comme avant.

---

## 9. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Superset externe du client** : le champ `origin=external` est déjà prévu. Brancher le Superset que le client possède déjà (URL + compte de service admin, CRUD réservé à `admin`) suit exactement le pattern du Module 7 pour Airflow. À ouvrir dès qu'un client le demande — l'essentiel du code (publication) est agnostique à l'origine.
- **Dashboard de démarrage plus riche** (étape 3 étendue) : plusieurs graphiques inférés, filtres pré-câblés, thème Delomid appliqué au dashboard. À construire après validation de l'usage réel.
- **Reverse-ETL / activation** : renvoyer une table gold vers un système opérationnel (CRM, fichier livrable, API) — l'inverse de l'ingestion, même plomberie `services/connections.py` + Module 6. Maillon aval distinct, à specer séparément.
- **Couche sémantique / métriques** : définir une métrique une fois (« CA net ») et la servir partout via les métriques Superset, au lieu de la réécrire dans chaque gold. Plus mature, gros comptes.
- **Rafraîchissement auto post-run** : déclencher `ensure_dataset(refresh)` en fin de run (branché sur le même point que le Module 5) pour que les datasets publiés suivent le schéma sans republication manuelle. Découpage produit à envisager, pas à anticiper.
- **Gouvernance / masquage PII à la publication** : ne pas exposer dans Superset les colonnes marquées sensibles, en lien avec un futur module de gouvernance de la donnée.

---

## 10. Décisions d'architecture prises seul (à valider)

- **`SupersetInstance` de premier rang** plutôt que réutilisation directe de `InfraStack.services` : cohérent avec le Module 7, prépare le Superset externe, un seul point de résolution des creds. Alternative plus légère possible si tu préfères ne pas ajouter la table tout de suite.
- **`superset_publications` persistée** plutôt que réconciliation par nom à chaque appel : évite le matching fragile, permet la pastille « Publié » sans interroger Superset, et le lien direct. Coût : une table de plus (assumé — l'idempotence robuste le justifie).
- **Publication au niveau dataset en v1**, dashboard en étape optionnelle : la valeur (« la donnée est consommable ») est atteinte dès l'étape 2 ; le dashboard est du confort.
- **Plancher `SUPERSET_MIN_VERSION` à figer** sur l'image effectivement provisionnée par le Module 1 : l'API Superset a bougé entre versions (auth, endpoints dataset). À vérifier avant de coder l'étape 1.
