# Module 6 — Import de fichiers : CSV, Excel, JSON, XML — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et des Modules 4 et 5. Construis **strictement dans l'ordre des trois étapes** (§6), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner.

---

## 0. Vision & ordre de dépendance

Aujourd'hui la plateforme sait connecter des **bases** (Oracle, MySQL, PostgreSQL) et un **object store** (MinIO). Elle ne sait pas manger un fichier. Or en mission, la donnée arrive très souvent sous forme d'un export : un CSV de ventes, un Excel de référentiel, un XML d'ERP legacy, un JSON d'API.

**Parti pris central : un fichier n'est pas une source, c'est un import.** Le control plane le lit, le valide avec l'utilisateur, et en fait une **table SQL réelle** dans un schéma `imports` du warehouse. À partir de là, ce n'est plus un fichier : c'est une table Postgres ordinaire, que la plateforme sait déjà connecter, introspecter et ingérer. **Le fichier n'atteint jamais Airflow.**

Conséquence directe et voulue : `DataSource`, `MedallionDataset`, `services/ingest.py`, `services/dag_render.py`, dbt, les runs et le Module 5 ne changent pas d'une ligne. Le module est **purement additif**.

La table importée atterrit dans le schéma **`imports`**, **jamais dans `bronze`**. `bronze` appartient à dbt et aux projets médaillon ; `imports` est l'amont, exactement au même titre que le schéma d'une base Oracle chez le client. Un dataset bronze pointe sur `imports.ventes` comme il pointerait sur `ADMISSION` en Oracle. La discipline médaillon reste intacte.

**Parti pris de validation : design-time, pas run-time.** Une tâche Airflow ne peut pas attendre un humain. La validation du schéma (colonnes, types) se fait **une fois**, dans un modal, au moment de l'import — pas à chaque run. Le modal produit un **contrat de mapping persisté** ; c'est le control plane qui l'applique, immédiatement, en écrivant la table. Le contrat sert ensuite à **réimporter** un fichier de même forme en un clic, sans repasser par le modal.

**Parti pris d'archive : le fichier brut est conservé.** Il est copié dans MinIO **avant** tout parsing (si le parsing plante, on a toujours l'original pour comprendre). Seul le brut est archivé : la version parsée existe déjà en SQL dans `imports`, une troisième copie Parquet n'aurait aucun usage.

**Module optionnel et non régressif.** Un projet qui n'importe aucun fichier ne voit aucune différence. Aucun modèle existant n'est modifié ; les deux seuls points de contact avec l'existant sont des **enrichissements de réponse** (`introspect`, `lineage`), pas des changements de contrat.

**Portée assumée de la v1 : l'import est ponctuel, déclenché par un humain.** Il couvre le référentiel, la nomenclature, l'export ponctuel, le fichier de reprise — l'essentiel des cas réels. Il ne couvre **pas** le dépôt récurrent automatisé (un CSV chaque nuit sur un SFTP). Le contrat persisté garde la porte ouverte : « Réimporter » est déjà un clic ; un `schedule` sur un `FileImport` est une évolution v2 naturelle, à ne pas anticiper ici.

**Prérequis** : Modules 0, 1, 2, 3 terminés (Modules 4 et 5 non requis). Ce module s'appuie sur `services/connections.py` (accès warehouse, introspection), les modèles `DataSource`, `MedallionProject`, `MedallionDataset`, l'écran `/medallion` et son canvas de lignée — **à étendre par enrichissement, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

Tout se passe **dans le backend du control plane** (Python 3.12, FastAPI async, SQLAlchemy 2.x, Alembic, Pydantic v2). **Rien n'est ajouté à l'image Airflow** — c'est le point de tout le module.

Dépendances à ajouter au backend :
- `pandas` — lecture par paquets (`chunksize`), déjà la brique de `services/ingest.py`.
- `openpyxl` — lecture `.xlsx`. ⚠️ **pas de streaming** : le classeur entier passe en mémoire.
- `lxml` — parsing XML itératif (`iterparse`), obligatoire pour ne pas charger le document entier.
- `charset-normalizer` (ou `chardet`) — détection d'encodage.
- `minio` (déjà présent) — archive du fichier brut.
- `psycopg[binary]` (déjà présent) — écriture de la table cible, `COPY` par paquets.

Aucune dépendance lourde, aucun moteur distribué : cohérent avec la spec principale (§8.4) et le Module 4 (§0, compute en process).

---

## 2. Conventions transverses (héritées)

- **Secrets** : la connexion au warehouse cible et à MinIO passe par les `data_sources` existantes (secrets chiffrés Fernet, `APP_SECRET_KEY`) — **jamais de credential dans le code ni dans un `format_options`**.
- **Schémas Pydantic v2** en entrée/sortie, validation stricte ; migrations **Alembic** dédiées ; `.env.example` mis à jour.
- **Zéro régression** : aucun modèle existant modifié ; les enrichissements de réponse (`provenance`, nœuds origine) sont des clés **optionnelles** — un consommateur qui les ignore fonctionne comme avant.
- **Erreurs** : messages lisibles, jamais de stack trace brute renvoyée au client. Timeouts courts sur les opérations réseau (MinIO, warehouse).
- **Idempotence** : réimporter le même fichier (même `checksum`, même contrat) doit être rejouable sans casser l'existant ni dupliquer les lignes.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, noms de colonnes / types / valeurs / chemins en **JetBrains Mono**.
- **Rôles** : import et réimport ouverts à `engineer` et `admin`. La suppression d'un import **avec drop de la table** est réservée à `admin`.

### 2.1 Sécurité DDL (spécifique à ce module — non négociable)

Le control plane **génère du DDL à partir de saisies utilisateur** (nom de table, noms de colonnes). C'est le seul endroit de la plateforme où c'est le cas.

- Tout identifiant (`target_schema`, `target_table`, `target_name` de colonne) est validé contre `^[a-z_][a-z0-9_]{0,62}$` **avant** toute construction de requête, et rejeté proprement sinon.
- Tout identifiant est **quoté** à l'assemblage (`psycopg.sql.Identifier`) — **jamais** de f-string ni de concaténation.
- `target_type` est validé contre une **liste blanche fermée** : `text | integer | bigint | numeric | boolean | date | timestamp | jsonb`. Aucun type libre.
- Le schéma `imports` est créé via `CREATE SCHEMA IF NOT EXISTS` ; si l'utilisateur du warehouse n'a pas le droit `CREATE`, l'erreur est remontée explicitement (« le compte X n'a pas le droit de créer un schéma sur la base Y »), pas masquée.

---

## 3. Étape 1 — Import & validation (CSV, Excel)

### 3.1 Objectif
Uploader un fichier, l'archiver, en inférer le schéma, le faire **valider par l'utilisateur dans un modal**, puis créer et remplir une table SQL dans `imports`. CSV et Excel uniquement à ce stade — ils couvrent l'essentiel des cas et n'ont pas de structure imbriquée.

### 3.2 Modèle (nouvelle table, base applicative)

`FileImport` (SQLAlchemy 2.x + migration Alembic) :
- `id`, `name`, `created_at`, `imported_by` (FK `users`)
- **fichier** : `source_file_name`, `file_size`, `checksum` (sha256), `uploaded_at`
- **archive** : `archive_source_id` (FK `data_sources` type `minio`, nullable), `archive_path`
- **format** : `format` (`csv | excel | json | xml`), `format_options` (JSONB)
- **contrat** : `column_mapping` (JSONB), `contract_hash`
- **cible** : `target_source_id` (FK `data_sources` type `postgresql`), `target_schema` (défaut `imports`), `target_table`, `write_mode` (`create | replace | append`)
- **résultat** : `row_count`, `cast_errors` (JSONB — nb d'échecs de cast par colonne), `imported_at`
- **état** : `status` (`draft | awaiting_validation | importing | imported | error`), `last_error`
- Index sur `(target_source_id, target_schema, target_table)` — c'est la clé de jointure de l'étape 2.

**Structure de `column_mapping`** (une entrée par colonne du fichier) :
```json
[{ "source_name": "Date Cmd",
   "target_name": "date_commande",
   "target_type": "date",
   "format": "%d/%m/%Y",
   "include": true,
   "nullable": true,
   "inferred_type": "date",
   "confidence": 0.62,
   "ambiguous": true,
   "sample": ["04/03/2026", "05/03/2026"] }]
```
`inferred_type`, `confidence`, `ambiguous` et `sample` sont **produits par l'inférence et consommés par le modal** ; ils sont conservés pour tracer ce qui a été proposé face à ce que l'utilisateur a décidé.

**`format_options` par format** :
- `csv` : `delimiter`, `encoding`, `header_row`, `quotechar`, `decimal`, `thousands`, `skiprows`, `na_values`
- `excel` : `sheet`, `header_row`, `skiprows`

### 3.3 Services

**`services/schema_infer.py`** (nouveau)

- **Échantillon** : les **1 000 premières lignes** non vides (pas 100 — l'inférence sur 100 lignes rate les cas rares).
- **Cascade de types**, premier qui passe gagne : `integer → bigint → numeric → boolean → date → timestamp → text`. `text` est le fallback toujours vrai.
- **Confiance** = % de valeurs **non nulles** qui castent. Seuil **0.95** : en dessous, on remonte d'un cran dans la cascade et on marque la colonne comme à vérifier.
- **Normalisation des noms** : minuscules, translittération des accents (`é → e`), espaces et caractères spéciaux → `_`, collapse des `_` multiples, préfixe `col_` si le nom commence par un chiffre, suffixe `_2`, `_3`… en cas de collision après normalisation, rejet des mots réservés SQL.

**Pièges à traiter explicitement** (contexte client francophone — ce sont les cas réels, pas des cas d'école) :

| Cas | Traitement |
|---|---|
| `1 249,90` | décimale `,` + séparateur de milliers **espace insécable** (`\u00a0`) et espace fine (`\u202f`) |
| `04/03/2026` | JJ/MM ou MM/JJ ? **Indécidable** si tous les jours de l'échantillon sont ≤ 12 → `ambiguous: true`, confiance dégradée, **le modal force le choix** |
| `Oui/Non`, `VRAI/FAUX`, `O/N` | booléens localisés, en plus de `true/false`, `1/0` |
| Encodage | pas de BOM UTF-8 → tenter `utf-8`, fallback `cp1252` via `charset-normalizer`, encodage retenu écrit dans `format_options` |
| `00475` | zéro non significatif (code postal, n° de compte) → **forcer `text`**, jamais `integer` |
| Colonne vide sur tout l'échantillon | `text` + confiance 0, marquée à vérifier |

**`services/file_import.py`** (nouveau)

Ordre d'exécution **strict** :
1. **`archive_raw()` — EN PREMIER.** Copie du fichier brut tel quel dans MinIO : `imports/<import_id>/<source_file_name>`. Calcul du `checksum` (sha256) au passage. Si l'archive échoue, l'import s'arrête ici (`status=error`) — on n'importe jamais une donnée qu'on ne peut pas rejouer. Si aucun `archive_source_id` n'est fourni, l'import est **refusé** avec un message explicite ; l'archive n'est pas optionnelle.
2. **`infer_schema()`** — lit l'échantillon depuis l'archive, appelle `schema_infer`, écrit la proposition dans `column_mapping`, passe `status=awaiting_validation`.
3. *(l'utilisateur valide dans le modal — `PUT /{id}` écrit le `column_mapping` corrigé et le `contract_hash`)*
4. **`run_import()`** — en **tâche de fond** :
   - `CREATE SCHEMA IF NOT EXISTS imports`
   - DDL de la table à partir du `column_mapping` (colonnes `include: true` seulement), selon `write_mode` :
     - `create` : échec propre si la table existe déjà
     - `replace` : `DROP TABLE IF EXISTS` puis `CREATE`
     - `append` : la table doit exister **et** son `contract_hash` doit correspondre, sinon refus explicite
   - lecture par paquets depuis l'archive → application du contrat (sélection, renommage, cast) → `COPY` par lots dans la table cible
   - **`on_cast_error` = `null`** : une valeur qui échoue au cast devient `NULL` et **incrémente un compteur** dans `cast_errors`. Un import ne plante pas sur une cellule pourrie ; il le dit.
   - `status=imported`, `row_count`, `imported_at`, `cast_errors` renseignés.

**Contrainte Excel** : `openpyxl` charge tout en mémoire. Imposer une **limite dure de 50 Mo** sur les fichiers `excel`, avec un message d'erreur explicite (« fichier Excel trop volumineux — exporte-le en CSV »), plutôt qu'un OOM du conteneur. Le CSV n'a pas cette limite (lecture par paquets).

**Une seule feuille par import** : un classeur multi-feuilles = plusieurs `FileImport` (le sélecteur de feuille est dans `format_options`). Ne pas inventer d'import multi-tables.

### 3.4 Endpoints (`/api/imports`)

- `GET /` — liste des imports (nom, fichier, format, cible, statut, lignes, date).
- `POST /` — **multipart** : fichier + `format` + `format_options` + `target_source_id` + `archive_source_id`. Archive, calcule le checksum, infère, renvoie le `FileImport` en `awaiting_validation` avec sa proposition de `column_mapping`.
- `GET /{id}` — détail (le `column_mapping` complet, avec confiance et échantillons).
- `PUT /{id}` — écrit le `column_mapping` **validé** (+ `target_table`, `write_mode`), calcule le `contract_hash`.
- `POST /{id}/run` — lance `run_import()` en tâche de fond, renvoie immédiatement.
- `GET /{id}/status` — `status`, `row_count` courant, `last_error` — pour le polling du frontend.
- `POST /{id}/reimport` — **multipart** : nouveau fichier, **même contrat**. Archive, vérifie que les colonnes source correspondent au `column_mapping`, importe directement **sans modal**. Si les colonnes diffèrent → `status=awaiting_validation` + retour au modal.
- `DELETE /{id}` — supprime l'import ; paramètre `?drop_table=true` (**admin uniquement**) pour supprimer aussi la table cible. L'archive MinIO n'est **jamais** supprimée automatiquement.

### 3.5 Frontend

Route `/imports` (sidebar, section **Data**) :
- **Liste des imports** : nom, fichier d'origine (mono), format, table cible (mono), lignes, statut, date. Actions : Réimporter / Ouvrir / Supprimer.
- **Assistant d'import** (drawer) : dépôt du fichier → sélection du format → paramètres du format (délimiteur, encodage, feuille…) → warehouse cible + MinIO d'archive → nom de la table cible → **« Analyser »**.

**Modal de validation du schéma** — le cœur de l'étape :
- En-tête : `<fichier> → imports.<table>`, et la mention du nombre de lignes échantillonnées.
- **Bandeau d'avertissement** pour chaque colonne ambiguë, avec le cas explicité (ex. « `Date Cmd` : format ambigu, tous les jours sont ≤ 12. JJ/MM ou MM/JJ ? »).
- **Tableau de correspondance éditable**, une ligne par colonne du fichier :
  - case à cocher **inclure / exclure**
  - **colonne source** (lecture seule, mono)
  - **colonne cible** (champ éditable, mono, pré-rempli par la normalisation)
  - **type cible** (select fermé sur la liste blanche §2.1)
  - **fiabilité** (badge : vert ≥ 95 %, orange sinon, gris si exclue)
  - le format de date est éditable quand `target_type` ∈ {`date`, `timestamp`}
- **Aperçu après conversion** : les 3 premières lignes telles qu'elles atterriront en base (mono), reflétant les corrections en direct.
- Pied : « N colonnes retenues sur M », **Annuler** / **Valider le schéma**.
- Validation bloquée tant qu'une colonne incluse a un `target_name` vide, invalide ou en collision.

**Suivi de l'import** : à la validation, le modal se ferme, la ligne passe en « import en cours » avec un indicateur, puis « importée — 12 340 lignes ». Les échecs de cast s'affichent en avertissement discret sur la ligne (« 12 valeurs non converties sur `montant_ttc` »), pas en erreur.

Zone claire, sidebar sombre, accent `#E57200`, valeurs et identifiants en mono.

### 3.6 Définition du « terminé » (étape 1)

1. J'importe un CSV : le fichier brut est archivé dans MinIO **avant** parsing, le modal s'ouvre avec les types inférés et un score de fiabilité par colonne.
2. Le modal signale une date ambiguë et me force à trancher ; je change un `integer` en `text` (code postal), je renomme une colonne, j'en exclus une.
3. Je valide → la table `imports.<table>` est créée avec exactement les colonnes et types validés, remplie par paquets ; le suivi affiche le nombre de lignes.
4. J'importe un Excel (feuille au choix) : même parcours. Un fichier > 50 Mo est refusé avec un message clair, pas un crash.
5. Une cellule non convertible donne `NULL` + un compteur dans `cast_errors` ; l'import n'échoue pas.
6. « Réimporter » avec un fichier de même forme rejoue le contrat **sans modal** ; avec un fichier de forme différente, le modal se rouvre.
7. Un nom de table ou de colonne malveillant est rejeté à la validation (§2.1). Aucun secret en clair. Thème respecté.

---

## 4. Étape 2 — Provenance & intégration au canvas médaillon

### 4.1 Objectif
Que la table importée soit **découvrable et identifiable** depuis un projet médaillon : visible à la création d'un dataset bronze, badgée avec le fichier dont elle provient, et représentée sur le canvas de lignée comme une **origine** — sans jamais devenir une tâche du DAG.

### 4.2 Parti pris : le DAG ne relit jamais le fichier

`imports.ventes` **est** une source, au même titre qu'une table Oracle chez le client. Le pipeline la **lit**, il ne la produit pas. On ne demande pas au DAG de reconstruire la base Oracle du client ; on ne lui demande pas non plus de reconstruire une table importée. Faire relire le fichier à chaque run serait du travail gratuit sur une donnée qui ne bouge pas, et ressusciterait tout le parsing CSV/Excel/XML dans l'image Airflow — exactement ce que le module supprime.

Le nœud d'import sur le canvas est donc un **nœud origine** : représenté, mais **jamais exécuté**. La convention visuelle doit rendre ça évident au premier coup d'œil.

### 4.3 Provenance dans l'introspection (aucun mécanisme neuf)

La table importée est une table Postgres réelle : `GET /api/sources/{id}/introspect` (Module 2) **la liste déjà**. Rien à ajouter côté découverte.

Il suffit d'**enrichir** la réponse : jointure sur `file_imports` par `(target_source_id, target_schema, target_table)` et ajout d'une clé **optionnelle** :
```json
{ "schema": "imports", "table": "ventes",
  "provenance": {
    "type": "file_import",
    "import_id": "...",
    "file": "export_2026_07.csv",
    "imported_at": "2026-07-14T09:12:00Z",
    "row_count": 12340 }}
```
Une table sans `provenance` est une table native du client. Un consommateur qui ignore la clé fonctionne comme avant.

### 4.4 Nœuds origine sur le canvas (dérivés, non stockés)

`GET /{pid}/lineage` est enrichi : pour chaque dataset **bronze**, un **nœud origine** est **dérivé** de `source_id` + `source_object` — qui existent déjà sur `MedallionDataset`. **Aucun modèle n'est modifié, aucune table n'est ajoutée.**

```json
{ "id": "origin:<source_id>:<source_object>",
  "kind": "origin",
  "source_type": "postgresql | oracle | mysql | minio",
  "label": "imports.ventes",
  "provenance": { ... },
  "downstream_dataset_ids": ["..."] }
```

**Règle de cohérence, à ne pas rater : tous les datasets bronze reçoivent un nœud origine**, pas seulement ceux issus d'un fichier. Un bronze alimenté par Oracle affiche `ADMISSION @ oracle-prod`, un bronze alimenté par MinIO affiche son bucket, un bronze issu d'un import affiche `imports.ventes` + le badge fichier. Un canvas où certains bronze ont un amont et d'autres non serait incompréhensible.

### 4.5 Frontend (dans l'écran `/medallion` existant)

**Sur le canvas de lignée** :
- Nouvelle classe de nœud **origine**, en amont de la colonne bronze : **contour en pointillés** et **flèche en pointillés** vers son dataset bronze. La convention porte tout le sens : *ce nœud n'est pas exécuté par le pipeline*.
- Le nœud origine ne porte **ni** pastille de tests, **ni** fraîcheur de run — ce ne sont pas des notions qui s'appliquent à lui. Il porte : le libellé de la source (mono), et pour un import : le nom du fichier, la date d'import, le nombre de lignes.
- Clic sur un nœud origine issu d'un import → panneau latéral : détail de la provenance, lien vers l'archive MinIO, bouton **« Réimporter »** (rejoue le contrat, un clic).
- En vue **3 colonnes**, les origines forment une bande à gauche de Bronze.

**Import depuis le canvas** (le vrai gain UX) :
- Action **« + Ajouter une source » → « Importer un fichier »** directement sur le canvas.
- Parcours : upload + format → **modal de validation** (§3.5, identique) → import en tâche de fond → **auto-création du nœud origine et d'un dataset bronze pré-rempli** pointant sur `imports.<table>` (`load_mode: full` par défaut).
- Le MinIO d'archive proposé par défaut est l'`object_store_source_id` du projet ; le warehouse cible proposé par défaut est son `warehouse_source_id`.
- L'engineer ne quitte jamais `/medallion` : il arrive avec un CSV, il repart avec un nœud bronze branché. C'est le principe §8.6 de la spec principale — « pas de page blanche », « un seul écran ».

**Dans l'assistant de démarrage** (§8.6) : les tables issues d'un import portent un badge « Importée depuis `export_2026_07.csv` · 14/07 · 12 340 lignes ».

### 4.6 Définition du « terminé » (étape 2)

1. `GET /{id}/introspect` sur le warehouse liste `imports.ventes` avec sa clé `provenance` ; une table native n'a pas cette clé.
2. Le canvas d'un projet affiche un **nœud origine en pointillés** en amont de **chaque** dataset bronze — y compris ceux issus d'Oracle ou de MinIO.
3. Le nœud origine d'un import affiche fichier, date et lignes ; il ne porte ni tests ni fraîcheur de run.
4. Depuis le canvas, « Ajouter une source → Importer un fichier » ouvre le modal, importe, et crée automatiquement le nœud origine + un dataset bronze pré-rempli, sans quitter l'écran.
5. « Réimporter » depuis le nœud rejoue le contrat en un clic.
6. « Build & déployer » puis « Exécuter » : le DAG généré est **exactement** celui d'avant — aucune tâche d'import, aucun parsing de fichier dans Airflow. Le run lit `imports.ventes` comme n'importe quelle table SQL.
7. Zéro régression sur un projet sans import.

---

## 5. Étape 3 — JSON & XML

### 5.1 Objectif
Étendre l'import aux deux formats structurés, **sans écrire de moteur d'aplatissement**.

### 5.2 Parti pris : brut en `imports`, aplatissement en silver

Un JSON imbriqué ou un XML à attributs n'a pas de forme tabulaire naturelle. Deux options :
- construire un mapping d'aplatissement dans le modal (chemins, tableaux à exploser, cardinalités) — **c'est un projet en soi**, et ça transforme un modal lisible en usine à gaz ;
- charger la donnée **brute dans une colonne `JSONB`** et laisser **dbt en silver** faire la structuration. Postgres a tout ce qu'il faut (`->`, `->>`, `jsonb_array_elements`, `jsonb_to_record`).

**On retient la seconde**, pour trois raisons : elle respecte « archive fidèle en amont, nettoyage en silver » (§8.1 de la spec principale) ; elle met la structuration là où l'engineer a déjà ses outils et sa lignée ; et elle ne coûte presque rien à construire.

### 5.3 Traitement par format

**JSON** — deux modes, à distinguer absolument :
- **NDJSON** (une ligne = un objet) : **streamable**, `pandas.read_json(lines=True, chunksize=...)`. Mode privilégié, à détecter automatiquement.
- **JSON array** (`[{...}, {...}]`) : tout en mémoire → **limite dure de 50 Mo**, comme Excel.

Détection automatique du mode à l'analyse ; `root_path` optionnel dans `format_options` quand les enregistrements sont nichés sous une clé (ex. `data.results`).

**Deux formes de chargement**, proposées dans le modal :
- **objets plats** (aucune valeur imbriquée dans l'échantillon) → l'inférence de l'étape 1 s'applique **telle quelle**, une colonne typée par clé. C'est le cas courant et il ne faut surtout pas le compliquer.
- **objets imbriqués** → une seule colonne `payload JSONB` (+ les clés scalaires de premier niveau extraites en colonnes typées, si l'utilisateur le souhaite dans le modal).

**XML** — le plus pénible, et le moins fréquent.
- `record_xpath` **obligatoire** (ex. `//commande`) : c'est ce qui définit une ligne. Sans lui, on ne sait pas ce qu'est un enregistrement.
- Parsing **itératif** (`lxml.etree.iterparse`) avec libération mémoire à chaque enregistrement — jamais de chargement complet du document.
- `namespaces` optionnel dans `format_options`.
- Chaque enregistrement est converti en dict (attributs préfixés `@`, texte sous `#text`) puis suit exactement la logique JSON : plat → colonnes typées ; imbriqué → `payload JSONB`.

**Assistant `record_xpath`** : à l'analyse, proposer les chemins répétés candidats détectés dans les 200 premiers éléments, avec leur nombre d'occurrences. L'utilisateur choisit dans une liste plutôt que de taper un XPath à l'aveugle.

### 5.4 Modèle & endpoints
Aucun changement structurel. `format` accepte `json` et `xml` ; `format_options` accueille :
- `json` : `mode` (`ndjson | array`), `root_path`, `nested` (bool)
- `xml` : `record_xpath`, `namespaces`, `nested` (bool)

Le `column_mapping` accepte `target_type: "jsonb"` (déjà dans la liste blanche §2.1).

### 5.5 Frontend
- Le modal gagne, pour JSON et XML, un **sélecteur de forme** : « objets plats → colonnes typées » ou « imbriqué → colonne `payload` JSONB », avec un aperçu de la structure détectée.
- Pour XML : sélecteur de `record_xpath` alimenté par les candidats détectés, avec le nombre d'occurrences de chacun.
- Quand la colonne `payload` est retenue, afficher une note d'orientation dans le modal : la structuration se fait en silver, avec un exemple de SELECT dbt (`payload->>'client_id'`) copiable — pour que l'engineer sache immédiatement quoi faire ensuite.

### 5.6 Définition du « terminé » (étape 3)

1. J'importe un NDJSON d'objets plats : l'inférence de l'étape 1 s'applique, une colonne typée par clé, lecture par paquets.
2. J'importe un JSON imbriqué : le modal me propose la colonne `payload JSONB`, la table est chargée fidèlement, et le modal me montre un exemple de SELECT dbt pour l'aplatir.
3. J'importe un XML : les `record_xpath` candidats me sont proposés avec leur nombre d'occurrences, je choisis, le parsing est itératif (un gros fichier ne fait pas exploser la mémoire).
4. Un JSON array > 50 Mo est refusé proprement.
5. Un modèle silver dbt lit `payload` et produit une table structurée ; le canvas montre la lignée `origine → bronze → silver` normalement.
6. Zéro changement sur les imports CSV/Excel de l'étape 1.

---

## 6. Roadmap de construction

1. **Étape 1 — Import & validation (CSV, Excel)** : modèle `FileImport`, `services/schema_infer.py`, `services/file_import.py` (archive d'abord), `/api/imports`, écran `/imports` + modal de validation. Démo = §3.6.
2. **Étape 2 — Provenance & canvas** : enrichissement de `introspect` (clé `provenance`) et de `lineage` (nœuds origine dérivés, **tous types de sources**), nœud pointillé sur le canvas, import depuis le médaillon, réimport. Démo = §4.6.
3. **Étape 3 — JSON & XML** : détection NDJSON/array, `record_xpath` assisté, forme plate vs `payload JSONB`, orientation vers dbt silver. Démo = §5.6.

Construire strictement dans cet ordre : l'étape 2 suppose qu'un import existe et ait produit une table ; l'étape 3 n'est qu'un lecteur de plus branché sur la mécanique de l'étape 1. À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 7. Définition du « terminé » global

Un engineer dépose un CSV, un Excel, un JSON ou un XML depuis le canvas de son projet médaillon. Le fichier brut est archivé dans MinIO avant tout parsing. Un modal lui présente les colonnes détectées, leurs types inférés avec un score de fiabilité, signale les ambiguïtés (dates JJ/MM, zéros non significatifs, décimales françaises) et lui laisse la main pour corriger types, noms et inclusions avant confirmation. Le control plane crée alors une table dans le schéma `imports` du warehouse et la remplit par paquets. La table apparaît immédiatement à la création d'un dataset bronze, badgée du fichier dont elle provient, et le canvas de lignée affiche un nœud origine en pointillés — représenté, jamais exécuté. Le DAG généré est identique à celui d'un projet branché sur Oracle : il lit une table SQL, il ne connaît aucun fichier. Un fichier de même forme se réimporte en un clic, sans modal. Les projets qui n'importent rien continuent de tourner à l'identique : aucun modèle existant n'a été modifié, aucune dépendance n'a été ajoutée à l'image Airflow, et aucun secret n'est manipulé en clair.

---

## 8. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Import récurrent** : un `schedule` sur un `FileImport` + un transport SFTP/MinIO transformerait l'import ponctuel en dépôt automatisé. Le contrat persisté (`column_mapping` + `contract_hash`) est déjà exactement ce qu'il faut pour ça. À ne construire que si un client réel le demande.
- **`cast_errors` comme signal de qualité** : le compteur d'échecs de cast est une mesure de qualité de la donnée entrante. Le Module 5 surveille la donnée **produite** (gold) ; un cinquième signal sur la donnée **entrante** serait sa symétrie naturelle. Découpage produit à envisager, pas à anticiper.
- **Dérive de forme au réimport** : aujourd'hui un fichier de forme différente rouvre le modal. Un diff lisible (« colonne `remise` ajoutée, colonne `tva` disparue ») rendrait la revalidation immédiate plutôt que manuelle. Le `column_mapping` de l'import précédent contient tout le nécessaire.
