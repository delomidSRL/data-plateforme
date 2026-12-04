# Module 9 — Aperçu de données dans le canvas — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et des Modules 3 (Médaillon), 4 (nœuds Python) et 6 (imports). Construis **strictement dans l'ordre des deux étapes** (§6), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner.

---

## 0. Vision & ordre de dépendance

Aujourd'hui le canvas de lignée **représente** le pipeline — nœuds bronze/silver/gold, dépendances, fraîcheur, volume, tests (§8.6) — mais il ne montre **jamais la donnée elle-même**. Pour voir ce qu'une couche produit réellement, l'engineer doit quitter la plateforme : ouvrir Superset ou se connecter au warehouse en SQL à la main. Ce module rend la lignée **inspectable** : un clic sur un nœud affiche les premières lignes de la table réelle, sans quitter l'écran `/medallion`.

Le cas qui le justifie, c'est le pendant *design-time* du Module 5. Le Module 5 **détecte après coup** (« `gold_admissions` : −97 % ») ; ce module laisse voir **pendant la construction**, avant même le run de nuit. Le scénario canonique : un engineer ajoute un filtre `WHERE statut = 'ADMIS'` à un modèle gold, déploie, et le volume s'effondre. Avec l'aperçu, il remonte la lignée en trois clics — l'aperçu du nœud silver montre que `statut` vaut `Admis`, `admis`, `ADMISE`… : son filtre est sensible à la casse. Il corrige en `upper(statut) = 'ADMIS'` sans avoir tâtonné. La donnée devient **visible là où on la construit**.

**Parti pris central : lecture seule, à la volée, aucune table nouvelle.** L'aperçu est un `SELECT ... LIMIT n` sur la table réelle, exécuté à la demande via `services/connections.py` (Module 2), qui sait **déjà** se connecter aux sources et au warehouse. Rien n'est stocké, rien n'est mis en cache côté control plane, aucun modèle applicatif n'est ajouté. Le module est **purement additif** et se réduit à un endpoint de lecture + un panneau.

**Parti pris de résolution : le nœud sait où vit sa donnée.** Chaque `MedallionDataset` porte déjà de quoi localiser sa table :
- **silver / gold** : matérialisés par dbt dans le **warehouse Postgres du projet**, schéma de couche (`silver` / `gold`), table = `dbt_model_name`.
- **bronze** : la table chargée dans le warehouse (schéma `bronze`), à défaut sa source amont (cf. étape 2).
- **nœud Python ML** (Module 4) : sa table de sortie `output_table` dans le warehouse gold.
L'endpoint dérive `(connexion, schéma, table)` du dataset — l'utilisateur ne saisit **jamais** de SQL.

**Parti pris de sûreté : jamais de SQL arbitraire.** La requête est **construite** à partir d'identifiants validés (schéma + table du dataset, quotés par le dialecte via SQLAlchemy), jamais par concaténation d'une saisie utilisateur. Un `LIMIT` **plafonné en dur** et un **timeout court** (~5 s, comme l'introspection) garantissent qu'un aperçu ne peut ni scanner une table entière ni peser sur le warehouse. Aucune écriture, jamais — `SELECT` seul.

**Parti pris vis-à-vis d'Airflow : aucun contact.** L'aperçu lit le warehouse **directement**, il ne passe pas par Airflow. Il est donc totalement indifférent au Module 7 : que l'orchestrateur soit `platform` ou `external`, l'aperçu fonctionne à l'identique, puisqu'il ne dépend que des liaisons de source/warehouse du projet.

**Module optionnel et non régressif.** Un projet qui n'ouvre jamais un aperçu ne voit aucune différence. Aucun modèle existant n'est modifié, aucune dépendance n'est ajoutée, aucune étape n'est insérée dans le DAG ou le build. Le seul point de contact est **l'ajout d'un endpoint de lecture** et **d'une action sur les nœuds** du canvas.

**Portée assumée de la v1 :** aperçu des **tables SQL** (warehouse et sources SGBD). L'aperçu d'un objet MinIO / Parquet brut, la pagination profonde et le filtrage sont **hors périmètre** (cf. §7).

**Prérequis** : Modules 0, 1, 2, 3 terminés (Modules 4, 6, 7 non requis mais **compatibles par construction** : le nœud Python du Module 4 s'aperçoit via `output_table`, un bronze issu d'un import du Module 6 s'aperçoit via `imports.<table>`, et l'orchestrateur du Module 7 n'intervient jamais). Ce module s'appuie sur `services/connections.py`, les modèles `MedallionProject`, `MedallionDataset`, l'écran `/medallion` et son canvas de lignée — **à étendre par enrichissement, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

**Aucune dépendance nouvelle.** Tout est déjà présent (Python 3.12, FastAPI async, SQLAlchemy 2.x, Pydantic v2 ; React + Vite côté front).
- **Accès données** : `services/connections.py` existant — connexion warehouse / source via `data_sources` (secrets Fernet), moteur SQLAlchemy, `inspect()` pour le schéma. On ajoute une fonction de lecture d'échantillon, on **ne recrée aucun connecteur**.
- **Aucune migration Alembic** : le module n'introduit **aucune table** ni colonne.

---

## 2. Conventions transverses (héritées)

- **Secrets** : la connexion réutilise les `data_sources` (secrets chiffrés Fernet, `APP_SECRET_KEY`) — **jamais de credential dans le code**, jamais renvoyé au frontend.
- **Lecture seule stricte** : `SELECT` uniquement, `LIMIT` plafonné (constante `PREVIEW_MAX_ROWS`, défaut **200**), timeout court. Aucune écriture, aucun `count(*)` (le volume est déjà l'affaire du Module 5).
- **Jamais de SQL utilisateur** : requête construite à partir d'identifiants **validés et quotés** (schéma/table du dataset). Pas d'interpolation de chaîne brute.
- **Schémas Pydantic v2** en entrée/sortie, validation stricte.
- **Erreurs** : messages lisibles, jamais de stack trace brute renvoyée au client. Trois cas explicites côté API — table **inexistante / pas encore matérialisée** (« lancez un run »), **warehouse injoignable**, **timeout**. Timeout réseau court (~5 s).
- **Zéro régression** : aucun modèle modifié ; l'action d'aperçu est purement additive sur le canvas.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / `--text #1D252D` / `--text-muted #5B6774` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, **valeurs, noms de colonnes, types et NULL en JetBrains Mono**.
- **Rôles** : aperçu ouvert à `engineer` (c'est son espace de travail), au même niveau que l'introspection du Module 2 — un engineer peut déjà lire ces tables. Aucune nouvelle exposition de données.

---

## 3. Étape 1 — Aperçu de la sortie matérialisée (le cœur)

### 3.1 Objectif
Afficher, au clic sur un nœud **silver / gold** (et **bronze** si matérialisé en table dans le warehouse, ainsi que le **nœud Python** du Module 4), les **N premières lignes** de la table réelle produite, avec ses colonnes et leurs types — directement dans un panneau de l'écran `/medallion`.

### 3.2 Résolution de la cible
`services/preview.py` (nouveau) : `resolve_target(dataset, project) -> (data_source, schema, table)` —
- **silver / gold** : `data_source` = warehouse Postgres du projet ; `schema` = schéma de couche (`silver` / `gold`, selon la config dbt du projet) ; `table` = `dbt_model_name` (relation matérialisée).
- **bronze** : warehouse Postgres du projet, schéma `bronze`, table dérivée du dataset — **si** la couche bronze est matérialisée en table. Sinon → renvoie un statut `not_materialized` traité par l'étape 2 (aperçu de la source amont).
- **nœud Python (Module 4)** : warehouse gold, table = `output_table`.
La résolution **valide** que schéma et table existent (`inspect()`), sinon statut explicite (`not_found` / `not_materialized`).

### 3.3 Service de lecture
`services/preview.py` : `sample(data_source, schema, table, limit, offset) -> {columns, rows, truncated}` —
- Construit `SELECT * FROM <schema>.<table> LIMIT :limit OFFSET :offset` avec **identifiants quotés par le dialecte** (SQLAlchemy `quoted_name` / `Table(..., autoload)`), `limit` **borné** à `PREVIEW_MAX_ROWS`.
- Retourne `columns` = liste `{name, type}` (types lus via `inspect()`), `rows` = lignes sérialisées (types non-JSON — `datetime`, `Decimal`, `bytes`, `JSONB` — convertis proprement ; `NULL` distingué de chaîne vide).
- **Troncature de cellule** : une valeur textuelle très longue (ou un `payload JSONB` du Module 6) est tronquée à ~500 caractères avec un marqueur, la valeur complète disponible à la demande côté front.
- Timeout court ; toute erreur remonte en statut lisible, **jamais** en stack trace.

### 3.4 Endpoint (réutiliser `/api/medallion/projects`)
- `GET /{pid}/datasets/{did}/preview?limit=50&offset=0` — renvoie `{status, columns, rows, truncated, target: {schema, table, source}}`.
  - `status` ∈ `ok | not_materialized | not_found | unreachable | timeout`.
  - `limit` défaut **50**, plafonné à `PREVIEW_MAX_ROWS`. `offset` pour « voir la suite » (léger, pas de pagination avancée en v1).

### 3.5 Frontend (dans l'écran `/medallion` existant)
- Sur chaque nœud du canvas, une **action « Aperçu »** (icône dans le nœud ou entrée du panneau de détail du nœud existant).
- Ouvre un **panneau / drawer** « Aperçu — `<schéma>.<table>` » :
  - En-têtes = noms de colonnes + **type** en dessous (mono, `--text-muted`).
  - Valeurs en **JetBrains Mono** ; `NULL` en italique atténué, distinct d'une chaîne vide ; cellules larges tronquées avec expansion au clic.
  - Barre : nombre de lignes affichées, bouton **« Actualiser »**, bouton **« Voir 50 de plus »** (offset), sélecteur de limite (25 / 50 / 100).
  - **États** : chargement (squelette), vide (« table pas encore matérialisée — lancez un run » pour `not_materialized`), erreur lisible (`unreachable` / `timeout`).
- Réutilise le composant **Table** du Module 0. Zone claire, sidebar sombre, accent `#E57200`.

### 3.6 Définition du « terminé » (étape 1)
1. Sur un nœud **gold** matérialisé, l'aperçu affiche les 50 premières lignes avec colonnes et types ; « Voir 50 de plus » charge la suite.
2. Sur un nœud **silver**, idem — je repère visuellement une incohérence de casse/valeurs sans ouvrir Superset.
3. Un nœud **jamais matérialisé** (projet jamais run) affiche « table pas encore matérialisée — lancez un run », **sans erreur**.
4. Un warehouse injoignable ou un timeout affiche un **message lisible**, jamais une stack trace.
5. La requête est **plafonnée** (`LIMIT`) et **quotée** ; aucune saisie SQL n'est possible ; aucune écriture n'est émise. Zéro régression sur un projet qui n'ouvre jamais d'aperçu.

---

## 4. Étape 2 — Aperçu de la source amont (avant run)

### 4.1 Objectif
Étendre l'aperçu au **nœud bronze non encore matérialisé** et au **nœud origine** (source Oracle/MySQL/PostgreSQL, ou table `imports.<table>` du Module 6) : voir quelques lignes de la **table source réelle** *avant* de construire, pour confirmer qu'on a pointé la bonne table. C'est le cas d'usage « je vérifie mon branchement » — complémentaire de l'introspection (Module 2), qui donne le schéma mais pas les lignes.

### 4.2 Résolution & lecture
- `resolve_target` (étape 1) : pour un bronze `not_materialized`, bascule sur `source_id` + `source_object` du dataset → `(data_source de la source, schéma, table)` de l'objet source.
- Réutilise **strictement** le service `sample()` de l'étape 1 : même lecture bornée, mêmes conversions, mêmes garanties. La seule différence est la connexion cible (source au lieu du warehouse).
- Les **nœuds origine** ajoutés au canvas par le Module 6 (source d'un import) s'aperçoivent de la même façon, via la `data_source` PostgreSQL cible et `imports.<table>`.

### 4.3 Frontend
- Sur un nœud bronze `not_materialized`, le panneau propose **« Aperçu de la source »** (au lieu du message d'étape 1) — même tableau, badge « source amont » pour lever toute ambiguïté sur *ce qu'on regarde* (source vs sortie matérialisée).
- Sur un **nœud origine** (Module 6), l'action « Aperçu » est disponible d'emblée.

### 4.4 Définition du « terminé » (étape 2)
1. Sur un bronze pointant une table **Oracle** jamais matérialisée, « Aperçu de la source » affiche des lignes de la table Oracle réelle, badgées « source amont ».
2. Sur un **nœud origine** d'un fichier importé (Module 6), l'aperçu lit `imports.<table>`.
3. Le badge distingue clairement **source amont** et **sortie matérialisée** — aucune confusion possible.
4. Le service de lecture est **le même** qu'à l'étape 1 (aucune duplication) ; mêmes plafonds, mêmes garanties. Zéro régression.

---

## 5. Modèle de données

**Aucun.** Le module n'ajoute ni table ni colonne — c'est un endpoint de lecture à la volée. (Point de conception assumé : rien à historiser, l'aperçu est éphémère par nature.)

---

## 6. Roadmap de construction

1. **Étape 1 — Sortie matérialisée** : `services/preview.py` (`resolve_target` + `sample`), endpoint `GET /{pid}/datasets/{did}/preview`, action « Aperçu » sur les nœuds + panneau/drawer, états (chargement / vide / erreur). Démo = §3.6.
2. **Étape 2 — Source amont** : extension de `resolve_target` au bronze non matérialisé et aux nœuds origine (Module 6), réutilisation intégrale de `sample()`, badge « source amont ». Démo = §4.4.

Construire strictement dans cet ordre : l'étape 2 ne fait que rebrancher la même lecture sur une autre connexion. À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 7. Définition du « terminé » global

Depuis le canvas d'un projet médaillon, l'engineer clique sur n'importe quel nœud et voit, dans un panneau, les premières lignes de la table réelle — colonnes, types, valeurs en mono, `NULL` distingués, cellules larges tronquées. Pour un nœud silver/gold matérialisé, c'est la **sortie** ; pour un bronze non encore construit ou un nœud origine, c'est la **source amont**, clairement badgée. La lecture est **bornée, quotée, en lecture seule**, avec un timeout court ; elle passe par `services/connections.py` sans nouveau connecteur, **ne touche jamais Airflow**, ne stocke rien et n'ajoute aucune table. Une table pas encore matérialisée, un warehouse injoignable ou un timeout donnent un **message lisible**, jamais une stack trace. Un projet qui n'ouvre jamais d'aperçu tourne exactement comme avant, et aucun secret n'est manipulé en clair.

---

## 8. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Aperçu d'objet MinIO / Parquet brut** : lire un échantillon d'un objet du store (bronze pointant un Parquet, archive du Module 6) via un lecteur dédié (`pyarrow`/`pandas`). À ne construire que si le besoin est réel — la v1 couvre déjà tout le SQL-adressable.
- **Filtrage / tri léger** : un `WHERE` guidé (par sélecteurs, jamais du SQL libre) et un tri par colonne rapprocheraient l'aperçu d'une mini-exploration, sans devenir un second Superset.
- **Diff d'aperçu entre deux versions (Module 8)** : comparer un échantillon de la version active à celui d'une version antérieure fermerait la revue « avant de restaurer ».
- **Profilage minimal** : sur la colonne cliquée, quelques stats (distinct, % NULL, min/max) — la brique de qualité *au niveau colonne*, complémentaire des quatre signaux *au niveau table* du Module 5.
- **Masquage PII** : une option de floutage des colonnes marquées sensibles, si la plateforme sert un jour des rôles à visibilité restreinte (cf. évolution « rôle lecture seule »).
