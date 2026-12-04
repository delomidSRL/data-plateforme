# Module 6 — Extension : import en payload & structuration guidée avec quarantaine (bronze → silver) — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT », **du Module 6 (Import de fichiers)** qu'il étend directement (étapes 1 à 3), et **du Module 14 (Fiabilisation silver)** dont il réutilise `sql_validator.py`. Construis **strictement dans l'ordre des étapes** (§8), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien : ce module **étend** le Module 6 et son contrat de mapping, il ne les duplique pas. Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** : un import « colonnes typées » réalisé avant ce module se rejoue à l'identique, un projet qui n'importe rien en payload ne voit aucune différence.

---

## 0. Vision & ordre de dépendance

Le Module 6 pose un principe : **un fichier n'est pas une source, c'est un import**. Il atterrit dans le schéma `imports` du warehouse comme une table SQL ordinaire, et le médaillon (bronze → silver → gold) le lit ensuite comme il lirait une table Oracle cliente. Son étape 1 impose un **mapping design-time** (un modal décide colonnes et types une fois pour toutes) ; son étape 3 a introduit, pour les JSON/XML imbriqués, un **mode payload** : charger la donnée brute dans une colonne `JSONB` et différer la structuration au silver — mais sans outillage, juste un exemple de `SELECT payload->>'clé'` copiable.

Ce module fait deux choses, toutes deux **additives**.

1. **Il généralise le mode payload au CSV (et à l'Excel)** et en fait un **choix explicite et symétrique** à l'import : « colonnes typées » (mapping design-time, existant) **ou** « payload JSONB » (structuration différée). Le fichier atterrit alors dans `imports.<table>` sous forme d'une colonne `payload JSONB` + colonnes d'audit, fidèlement, sans qu'aucune décision de type ne soit prise à l'import.

2. **Il transforme l'orientation « débrouille-toi en silver » en une vraie étape de structuration guidée**, déterministe, dotée d'une **quarantaine récupérable**. Cette étape se place **entre le bronze** (lecture fidèle du payload) **et le silver** (transformations métier). Elle extrait d'abord **chaque champ en texte**, applique ensuite un **cast gardé par type** selon un contrat explicite, route les lignes dont un cast échoue vers une **relation de quarantaine tracée à la ligne**, et laisse l'engineer **corriger le contrat** (type, format, tolérance) pour **libérer** les lignes désormais valides.

**Parti pris central : structuration déterministe, pilotée par contrat, texte d'abord.** Le payload atterrit fidèlement (fidélité d'ingestion bronze, cf. M16). La structuration n'est **jamais** du SQL IA libre — ce serait le silver gaté du M13/M14. C'est un **compilateur déterministe** piloté par un contrat de mapping explicite et éditable, au même titre que `gold_builder`. Chaque champ est **texte d'abord** (`payload->>'clé'`), le cast est un **second passage explicite**, et le découpage propre / quarantaine est **toujours une fonction pure `contrat × payload`** — rejouable, sans LLM.

**Parti pris de choix à l'import : les deux modes couvrent deux réalités.**
- **Colonnes typées (existant)** — fichier propre et stable, schéma connu d'avance, on veut une table typée immédiatement, et mettre à `NULL` une cellule fautive est acceptable. La décision de schéma est prise **une fois, en amont**.
- **Payload (nouveau)** — fichier sale, à la forme mouvante, ou dont on ne connaît pas encore les bons types ; on veut **capter la source fidèlement d'abord** et décider du schéma **ensuite** ; on ne peut **pas** se permettre de perdre des lignes en `NULL` silencieux et il faut que **chaque valeur rejetée soit traçable et récupérable**. C'est le mode qui épouse la fidélité bronze du M16 : capter d'abord, structurer en aval.

**Parti pris de quarantaine plutôt que NULL (mode payload).** En mode colonnes typées, un cast raté → `NULL` + compteur `cast_errors` (**inchangé**). En mode payload, le défaut par champ est `on_cast_error: quarantine` : la ligne fautive est écrite dans `<name>__quarantine` avec `(row_number, source_file, colonne, valeur_brute, type_cible, erreur)`, **exclue** de la sortie propre, **jamais mise à NULL en silence**. Par champ, l'engineer peut basculer sur `null` (tolérer) ou `text` (accepter tel quel). C'est le comportement récupérable et tracé demandé ; il matérialise la **table de rejet à traçabilité ligne-à-ligne** de la roadmap produit.

**Parti pris de boucle de correction déterministe, en design-time.** Modifier le `target_type`, le `format` ou la politique d'un champ **re-rend** les modèles de structuration et **ré-évalue** la quarantaine : les lignes qui castent désormais sont **libérées** vers le silver, la quarantaine rétrécit. **Aucun LLM dans la boucle.** Le contrat est l'unique source de vérité.

**Parti pris d'invariant M16 : la quarantaine ne fait jamais échouer un run.** La structuration produit **deux relations** (propre + quarantaine) ; une quarantaine non vide est un **signal**, pas un échec. Par défaut, le silver s'alimente de la sortie propre et **rien ne bloque**. Bloquer le silver au-delà d'un seuil de quarantaine est **opt-in** (cohérent avec le défaut « Observer seulement » du M16).

**Parti pris d'IA bornée, en amorçage seul.** Le seul rôle de l'IA est **optionnel** et **en amont** : profiler le payload pour **pré-remplir** les types proposés, en réutilisant **tel quel** `schema_infer.py` du M6 (cascade de types, score de confiance, drapeaux d'ambiguïté). L'IA ne calcule aucun cast, n'écrit aucun SQL de structuration, ne décide aucune quarantaine. L'engineer atteint tout résultat sans jamais passer par le LLM.

**Prérequis** : **Module 6 étapes 1–3 terminées** (modèle `FileImport`, `services/schema_infer.py`, `services/file_import.py`, schéma `imports`, mode payload JSON/XML) ; **Module 14** (`services/sql_validator.py` — validation AST des expressions de cast générées) ; médaillon (M3 : datasets, preview, canvas de lignée) et propriété (M9). Utile mais non requis : **M16** (le taux de quarantaine devient un signal de fidélité bronze) et ses notifications (M5). Ce module ajoute **une table applicative** (`payload_structurations`), **un service** (`services/payload_structure.py`), **étend** `FileImport` (un champ), `services/file_import.py` (le loader payload CSV/Excel) et le rendu dbt bronze, plus des ajouts frontend ciblés sur le modal d'import et le canvas médaillon.

---

## 1. Stack technique (rappel & ajouts)

**Aucune dépendance lourde nouvelle.** Tout est déjà là :
- **Chargement du payload** : `psycopg[binary]` (déjà présent) — `TRUNCATE`/`INSERT` par lots d'un `payload JSONB` keyé par l'en-tête, exactement la mécanique du loader de référence, adaptée pour écrire dans **`imports`** et non `bronze`. Lecture par paquets (`pandas` `chunksize`, déjà brique du M6) pour ne pas charger le CSV entier.
- **Profiling du payload** : `services/schema_infer.py` (M6) — **réutilisé tel quel**, appliqué aux **clés du JSONB** au lieu des colonnes d'un CSV brut (échantillon de 1 000 lignes, cascade de types, confiance, drapeaux d'ambiguïté, table des pièges francophones).
- **Validation des expressions de cast** : `services/sql_validator.py` (M14, `sqlglot`) — chaque expression de cast/garde générée est validée en AST (SELECT-only, colonnes ∈ payload, aucune écriture) **avant** d'être rendue dans un modèle dbt.
- **Rendu & exécution** : le modèle de structuration est un **modèle dbt déterministe** rendu par le control plane (comme `gold_builder`), versionné, exécuté par Airflow, présent dans la lignée. **Rien n'est ajouté à l'image Airflow.**
- **Migrations Alembic** : **une** table nouvelle (`payload_structurations`) + **une** colonne nullable sur `FileImport` (`import_mode`). Défauts sûrs, rétrocompat immédiate.

---

## 2. Conventions transverses (héritées M6, M14, M16)

- **Sécurité DDL (non négociable, cf. M6 §2.1)** : tout identifiant (`target_name` de colonne, nom de table/modèle) validé contre `^[a-z_][a-z0-9_]{0,62}$` **avant** construction de requête, **quoté** à l'assemblage (`psycopg.sql.Identifier` / rendu dbt paramétré), **jamais** de f-string. `target_type` validé contre la **liste blanche fermée** du M6 : `text | integer | bigint | numeric | boolean | date | timestamp | jsonb`.
- **La structuration n'est jamais du SQL IA libre** : elle est **rendue depuis le contrat**, validée en AST (M14) avant matérialisation. L'IA n'intervient qu'en amorçage des types (§4), jamais dans le cast.
- **Hygiène de la donnée** : le profiling envoie au LLM (si sollicité) **des schémas + statistiques agrégées + échantillons courts**, **jamais** le payload entier ligne à ligne — mêmes garde-fous que M13/M14.
- **Rôles & propriété** : import et structuration ouverts à `engineer` et `admin`, gouvernés par la propriété projet (`get_owned_project`, M9 — accès non autorisé → **404, pas 403**). Vider/supprimer une quarantaine matérialisée : `engineer`/`admin` du projet.
- **Idempotence** : re-rendre un contrat inchangé produit un SQL identique ; ré-exécuter la structuration sur le même payload produit le même split. Le contrat porte un `contract_hash`.
- **Erreurs** : messages lisibles, jamais de stack trace. Cas explicites — clé absente du payload, payload non-objet, cast impossible sur 100 % des lignes (colonne à revoir), expression rejetée par l'AST, quarantaine au-delà du seuil bloquant.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / `--text #1D252D` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, colonnes / types / valeurs / SQL en **JetBrains Mono**. Focus clavier visible, `prefers-reduced-motion` respecté.

---

## 3. Étape 1 — Mode payload à l'import (CSV & Excel)

### 3.1 Objectif
Offrir, dans le modal d'import, un **choix explicite** entre « colonnes typées » (existant, inchangé) et « payload JSONB » (nouveau pour CSV/Excel), et faire atterrir en mode payload le fichier dans `imports.<table>` sous forme d'une colonne `payload` + colonnes d'audit, **sans aucune décision de type à l'import**.

### 3.2 Modèle (extension minimale du M6)
`FileImport` gagne **un** champ :
- `import_mode` (`typed | payload`, défaut `typed`) — `typed` = comportement M6 étape 1 **strictement inchangé**.

En mode `payload`, `column_mapping` **n'est pas renseigné à l'import** (la structuration viendra plus tard, §4). `format_options` conserve son rôle (délimiteur, encodage, feuille…).

### 3.3 Table cible `imports.<table>` en mode payload
DDL idempotent, écrit par le control plane (jamais par Airflow) :
- `payload` **JSONB NOT NULL** — l'objet keyé par l'en-tête du fichier, tel quel, **toutes valeurs en chaînes** (aucun cast à l'ingestion).
- **colonnes d'audit** (traçabilité ligne-à-ligne, socle de la quarantaine) : `load_id` (id de l'import), `source_file` (nom du fichier), `row_number` (rang 1-based dans le fichier). Optionnel : `source_pk` (nom de la clé du payload servant d'identifiant, s'il est connu — **le nom du champ, pas sa valeur**).
- `write_mode` réutilisé du M6 (`create | replace | append`). Le **full-refresh par `TRUNCATE` + `INSERT`** du loader de référence correspond à `replace` ; `append` exige que le `contract_hash` de forme corresponde.

### 3.4 Service `services/file_import.py` (extension du loader)
Ajouter le chemin **payload** au loader existant, dans l'ordre strict du M6 :
1. **`archive_raw()` en premier** — copie du fichier brut dans MinIO **avant** tout parsing, calcul du `checksum` (inchangé, non négociable).
2. **Pas d'inférence à l'import** en mode payload (on ne rejoue pas le modal de type).
3. **`run_import()` payload** — `CREATE SCHEMA IF NOT EXISTS imports`, DDL de la table payload+audit (§3.3), puis **lecture par paquets** du fichier → chaque ligne devient un `dict` keyé par l'en-tête (valeurs texte) → `INSERT` par lots du `payload` + audit (`load_id`, `source_file`, `row_number`). Idempotence via `write_mode`.
   - **Aucune valeur n'est castée, aucune n'est rejetée** : le mode payload est **fidèle par construction**. Un CSV illisible échoue proprement (`status=error`) ; un CSV lisible atterrit intégralement.
   - Réutiliser les garde-fous d'encodage du M6 (BOM, `cp1252` en fallback) pour **lire** le fichier ; la valeur stockée reste la chaîne d'origine.
3.bis **Excel payload** — même limite dure de **50 Mo** que le M6 (openpyxl charge tout en mémoire), message explicite. CSV : pas de limite (paquets).

### 3.5 Endpoints (extension `/api/imports`)
- `POST /` — le multipart accepte `import_mode` (`typed | payload`). En `payload`, l'appel **archive, charge et renvoie directement** un `FileImport` en `status=imported` (pas d'étape `awaiting_validation` — il n'y a pas de schéma à valider à l'import).
- `POST /{id}/reimport` — en `payload`, re-charge le fichier dans la même table payload selon `write_mode`, **sans modal** (la forme payload est insensible à la dérive de colonnes : une clé en plus ou en moins atterrit dans le JSONB sans casser la table — c'est tout l'intérêt du mode).
- Les autres endpoints M6 sont inchangés.

### 3.6 Frontend (modal d'import M6, enrichi)
- En tête du modal, **un sélecteur de mode** à deux options, avec une phrase d'aide sous chacune :
  - **Colonnes typées** — « décide les colonnes et types maintenant ; une cellule non convertible devient vide. Idéal pour un fichier propre et stable. »
  - **Payload JSONB** — « capte le fichier fidèlement d'abord, structure-le ensuite ; aucune ligne perdue, tout rejet est traçable. Idéal pour un fichier sale ou mouvant. »
- En mode payload : le modal **ne montre pas** le tableau de correspondance des types. Il montre le nom de la table cible `imports.<table>`, un aperçu du payload des 3 premières lignes (JSON mono), et un bouton **« Importer »**. La note d'orientation indique que la **structuration se fera depuis le canvas médaillon** (§4), pas ici.
- En mode typé : **strictement l'écran M6 étape 1**, inchangé.

### 3.7 Définition du « terminé » (étape 1)
1. J'importe un CSV en choisissant **Payload** : le brut est archivé dans MinIO **avant** parsing, puis `imports.<table>` est créée avec `payload` + `load_id`/`source_file`/`row_number`, remplie par paquets, **toutes valeurs en texte dans le JSONB**.
2. Aucune décision de type ne m'est demandée à l'import ; l'import passe directement en `imported`.
3. J'importe le **même mode en Excel** (feuille au choix) : même parcours ; > 50 Mo refusé proprement.
4. Je **réimporte** un fichier de forme légèrement différente (une colonne en plus) : il atterrit sans erreur (la clé supplémentaire est dans le payload), **sans modal**.
5. Un import en **Colonnes typées** se comporte **exactement** comme au M6 étape 1 (zéro régression).

---

## 4. Étape 2 — Contrat de structuration & profiling assisté

### 4.1 Objectif
Depuis le **dataset bronze** construit sur une table `imports.<table>` en mode payload, ouvrir un **panneau de structuration** qui profile le payload, **propose** des types (IA en amorçage, réutilisant `schema_infer`), et laisse l'engineer éditer un **contrat de structuration** (mêmes champs que le `column_mapping` M6 + une politique d'erreur par champ).

### 4.2 Modèle (nouvelle table, base applicative)
`PayloadStructuration` (SQLAlchemy 2.x + Alembic) — **rattachée au dataset médaillon**, car la structuration est une préoccupation médaillon, pas d'import :
- `id`, `dataset_id` (FK `MedallionDataset` bronze), `created_at`, `updated_at`, `updated_by`
- `payload_column` (défaut `payload`)
- `column_mapping` (JSONB) — **même structure que le M6** (`source_name` = clé du payload, `target_name`, `target_type`, `format`, `include`, `nullable`, + les champs produits par l'inférence : `inferred_type`, `confidence`, `ambiguous`, `sample`), **augmentée** par champ de :
  - `on_cast_error` (`quarantine | null | text`, **défaut `quarantine`**)
- `quarantine_policy` (`report | block`, **défaut `report`**)
- `quarantine_threshold_pct` (float, nullable — n'a de sens qu'en `block`)
- `contract_hash`
- Unicité `(dataset_id)` — un contrat de structuration par dataset bronze payload.

**Décision à valider (§9)** : contrat rattaché au **dataset** (retenu) plutôt qu'au `FileImport`, pour que la structuration suive le médaillon (lignée, run, propriété) et non l'amont d'import.

### 4.3 Service `services/payload_structure.py` (nouveau) — profiling
- `profile_payload(dataset)` : échantillonne les **1 000 premières lignes** de `imports.<table>`, extrait **l'ensemble des clés** rencontrées dans le payload (union des clés, pour capter la dérive de forme), et pour chaque clé appelle **`schema_infer`** sur les valeurs texte → `inferred_type`, `confidence`, `ambiguous`, `sample`. Les **pièges francophones du M6** s'appliquent tels quels (décimale `,`, milliers en espace insécable, dates JJ/MM indécidables, `Oui/Non`, zéros non significatifs → `text`, colonne vide → `text` confiance 0).
- Écrit la proposition dans `column_mapping` (une entrée par clé, `include=true` par défaut, `on_cast_error=quarantine`), passe le contrat en état éditable.
- **Amorçage IA optionnel** : au-delà de l'inférence déterministe, une passe IA peut proposer des `target_name` plus lisibles ou signaler une clé sémantiquement typée (annotations M13) — **pré-remplissage effaçable**, jamais imposé. L'engineer atteint le même résultat sans IA.

### 4.4 Endpoints (`/api/datasets/{id}/structuration`)
- `POST /profile` — (re)profile le payload, renvoie le `column_mapping` proposé.
- `GET /` — le contrat courant (mapping complet, confiances, échantillons, politiques).
- `PUT /` — écrit le contrat **validé** (types, noms, `include`, `on_cast_error`, `quarantine_policy`), calcule le `contract_hash`. Chaque expression de cast dérivée est validée par `sql_validator` (M14) **avant** persistance ; hors cadre → rejet lisible.

### 4.5 Frontend (canvas médaillon M3, enrichi)
- Sur un **nœud bronze** dont l'origine est un import payload, une action **« Structurer »** ouvre le **panneau de structuration** (drawer), très proche du modal de mapping M6 :
  - **Bandeau d'ambiguïté** par champ à risque (date JJ/MM, décimale française…), texte explicite.
  - **Tableau éditable**, une ligne par clé du payload : inclure/exclure · clé source (lecture seule, mono) · nom cible (éditable, mono, pré-rempli) · type cible (select fermé, liste blanche) · format de date (si `date`/`timestamp`) · **politique d'erreur** (`quarantaine | vide | texte`) · badge de fiabilité (vert ≥ 95 %, orange sinon, gris si exclu).
  - **Aperçu après cast** : 3 lignes telles qu'elles atterriront en sortie propre, + un compteur estimé « lignes propres / en quarantaine » sur l'échantillon, mis à jour en direct quand on change un type.
  - Bloc **politique de quarantaine** : `Observer seulement` (défaut) / `Bloquer le silver au-delà de N %`.
  - Validation bloquée si un champ inclus a un `target_name` vide, invalide ou en collision.

### 4.6 Définition du « terminé » (étape 2)
1. Depuis un nœud bronze payload, « Structurer » profile le JSONB : chaque clé reçoit un type inféré, un score de fiabilité, un échantillon — **réutilisant l'inférence du M6**.
2. Une date ambiguë et un code postal `00475` sont signalés exactement comme au M6 (forcé `text` pour les zéros non significatifs).
3. Je change un type, je renomme une clé, je passe un champ en `on_cast_error=null`, je règle la politique sur « Observer seulement » → le contrat est persisté avec son `contract_hash`, chaque cast validé en AST.
4. Un `target_type` hors liste blanche ou un nom malveillant est rejeté à la validation.

---

## 5. Étape 3 — Rendu déterministe : parse (texte d'abord) + quarantaine

### 5.1 Objectif
Rendre, **depuis le contrat**, les modèles dbt déterministes qui structurent le payload : extraction **texte d'abord**, **cast gardé** par type, **split** propre / quarantaine. Aucun SQL IA.

### 5.2 Modèles rendus (par dataset bronze payload)
- **`<name>`** (bronze, existant/enrichi) : lecture **fidèle** de `imports.<table>` — `payload` + audit, tel quel. C'est le bronze du médaillon (fidélité d'ingestion, M16).
- **`<name>__parsed`** (structuration, nouveau — la sortie propre) : les lignes dont **tous** les champs inclus castent, en colonnes typées.
- **`<name>__quarantine`** (nouveau, **matérialisé en table**) : les lignes ayant **≥ 1** cast en échec, avec traçabilité — `row_number`, `source_file`, et le **détail des échecs** (`colonne`, `valeur_brute`, `type_cible`, `motif`) sous forme de lignes filles ou d'un JSONB `failures`, **plus le payload d'origine** pour permettre la correction.

Le silver (transformations M13/M14) lit désormais **`<name>__parsed`** (colonnes typées) au lieu de `payload->>` à la main.

### 5.3 Forme du SQL généré (déterministe, gardé)
Rendu en deux CTE, reflétant « texte d'abord, puis cast » :
1. **`extracted`** — `payload->>'clé' AS <target_name>_txt` pour chaque champ inclus (+ audit). **Tout est texte.**
2. **`typed`** — pour chaque champ, une **expression de cast gardée par type**, dérivée de la cascade et des pièges du M6, exprimée en SQL sûr qui **ne fait pas échouer la requête sur une valeur fautive** :
   - `integer/bigint` : garde regex (`~ '^-?\d+$'` après nettoyage des séparateurs de milliers), sinon marqué en échec ;
   - `numeric` : normalisation décimale française (`,`→`.`, espaces insécables retirés) puis garde regex, sinon échec ;
   - `boolean` : mapping localisé (`oui/non`, `vrai/faux`, `o/n`, `1/0`, `true/false`), sinon échec ;
   - `date/timestamp` : `to_date`/`to_timestamp` avec le `format` du contrat, gardé (validité du format), sinon échec ;
   - `text` / `jsonb` : jamais en échec (fallback fidèle).
   Un helper `try_cast`-style (fonction SQL déterministe ou CASE gardé) porte chaque garde ; **chaque expression passe `sql_validator` (M14)** avant rendu.
- **Drapeau par ligne** : une ligne est **propre** ssi **tous** les champs inclus en politique `quarantine` castent ; les champs en `null` n'entraînent jamais de quarantaine (valeur → `NULL`), les champs en `text` non plus (valeur → texte brut). Sinon la ligne va en `__quarantine` avec le détail des champs fautifs.

### 5.4 Service `services/payload_structure.py` (extension) — rendu
- `render_models(structuration)` : produit le SQL des trois modèles à partir du contrat, valide chaque expression via `sql_validator`, écrit les modèles dans le projet dbt (versionné, M8), déclenche `has_pending_changes` (redeploy DAG, convention plateforme). **Idempotent** : contrat inchangé → SQL identique.
- La structuration s'exécute **dans le run** comme n'importe quel modèle dbt ; `__quarantine` matérialise pour inspection. **Elle ne fait jamais échouer le run** (invariant M16) — sauf politique `block` explicite au-delà du seuil (§7).

### 5.5 Définition du « terminé » (étape 3)
1. Je valide un contrat → trois modèles sont rendus : `<name>` (payload fidèle), `<name>__parsed` (typé), `<name>__quarantine` (matérialisé).
2. Le SQL est **texte d'abord** puis cast gardé ; une valeur fautive **ne fait pas échouer la requête** : sa ligne part en quarantaine, les autres castent.
3. Chaque expression de cast a passé le **validateur AST** du M14 (SELECT-only, colonnes ∈ payload).
4. Un modèle **silver** lit `<name>__parsed` en colonnes typées ; la lignée du canvas affiche `origine → bronze → parsed → silver` normalement.
5. Re-rendre un contrat inchangé produit un SQL identique (idempotence).

---

## 6. Étape 4 — Inspection de la quarantaine & boucle de correction

### 6.1 Objectif
Rendre la quarantaine **lisible et récupérable** : l'engineer voit les valeurs fautives, **corrige le contrat**, et les lignes désormais valides sont **libérées** vers `__parsed` — sans LLM, sans perte.

### 6.2 Endpoints
- `GET /datasets/{id}/quarantine` — pagination des lignes en quarantaine : `row_number`, `source_file`, colonnes fautives, valeur brute, type cible attendu, motif. Filtrable par colonne fautive.
- `GET /datasets/{id}/quarantine/summary` — agrégat par colonne : nombre de lignes rejetées, motif dominant, exemples de valeurs — pour orienter la correction (« `montant` : 214 rejets, tous du type `1 249,90` → décimale française »).
- La correction passe par `PUT /structuration` (§4.4) : changer un `target_type`/`format`/`on_cast_error` → `render_models` → **re-run** → la quarantaine est **recalculée**, les lignes réparées rejoignent `__parsed`.

### 6.3 Frontend
- Le nœud bronze payload porte un **badge quarantaine** (« 214 lignes en quarantaine ») — orange, non bloquant.
- Panneau **Quarantaine** : le résumé par colonne (le plus utile pour agir) en tête, puis la table des lignes fautives (valeurs en mono). Deux gestes de réparation directs sur une colonne fautive :
  - **« Corriger le type / le format »** → ouvre la ligne correspondante du contrat pré-remplie (ex. proposer `numeric` + normalisation décimale française pour `1 249,90`).
  - **« Accepter tel quel (texte) »** → bascule la colonne en `on_cast_error=text` (ou type `text`).
- Après re-run, le badge se met à jour ; un bandeau discret confirme « 214 lignes libérées vers `parsed` ».

### 6.4 Définition du « terminé » (étape 4)
1. J'ouvre la quarantaine : le résumé me dit **quelle colonne** rejette, **combien**, et **pourquoi**, avec des exemples.
2. Je corrige le type d'une colonne (`text`→`numeric` + décimale française) → re-run → les lignes concernées **quittent** la quarantaine et **apparaissent dans `__parsed`** ; aucune ligne perdue au passage.
3. Je passe une autre colonne en « accepter tel quel » → ses lignes ne sont plus quarantinées, la valeur brute est conservée en texte.
4. Toute la boucle est **déterministe** : aucun appel LLM, le split est reproductible depuis `contrat × payload`.

---

## 7. Étape 5 — Signal de qualité & garde optionnelle (M16)

### 7.1 Objectif
Faire de la quarantaine un **signal de fidélité bronze** dans l'onglet Qualité (M16), et permettre — **en opt-in** — de bloquer le silver au-delà d'un seuil.

### 7.2 Intégration M16 (si présent)
- À la collecte post-run, un indicateur bronze **`taux_de_quarantaine`** = `count(__quarantine) / (count(__parsed) + count(__quarantine))` est écrit dans `data_quality_metrics` (couche `bronze`, indicateur de **fidélité d'ingestion**) — symétrique du `cast_errors` du mode typé. **Calcul déterministe SQL**, jamais IA.
- Dépassement d'un seuil → **alerte typée** (`validity`/`consistency`) dans la liste unique du M5, poussée par ses canaux, expliquée par l'IA **en aval** (« 12 % des lignes rejetées sur `montant`, motif dominant : décimale française »).

### 7.3 Garde bloquante (opt-in)
- Si `quarantine_policy=block` et `taux_de_quarantaine > quarantine_threshold_pct`, le modèle `__parsed` **échoue explicitement** le run avec un message lisible. **Défaut = `report` (jamais bloquant)**, conforme à l'invariant M16.

### 7.4 Définition du « terminé » (étape 5)
1. Après un run, l'onglet Qualité montre le **taux de quarantaine** en signal de fidélité bronze, à côté de la dérive M5.
2. Un dépassement lève une alerte typée dans la liste unique, expliquée en aval par l'IA.
3. En `report` (défaut), un fort taux de quarantaine **ne bloque jamais** le run ; en `block` opt-in au-delà du seuil, le run s'arrête proprement avec un message clair.

---

## 8. Roadmap de construction

Construire **strictement dans cet ordre** — démo par « Définition du terminé » :
1. **Étape 1 — Mode payload à l'import** : champ `import_mode`, DDL `imports.<table>` payload+audit, chemin payload de `file_import.py`, sélecteur de mode dans le modal. Démo = §3.7.
2. **Étape 2 — Contrat de structuration & profiling** : table `payload_structurations`, `payload_structure.py` (profiling via `schema_infer`), endpoints `structuration`, panneau de structuration. Démo = §4.6.
3. **Étape 3 — Rendu parse + quarantaine** : `render_models` (texte d'abord + casts gardés), validation AST (M14), modèles `<name>__parsed` / `<name>__quarantine`. Démo = §5.5.
4. **Étape 4 — Inspection & correction** : endpoints quarantaine, panneau quarantaine, boucle de correction déterministe. Démo = §6.4.
5. **Étape 5 — Signal qualité & garde** : indicateur M16, alerte typée, garde bloquante opt-in. Démo = §7.4.

On ne rend (3) rien sans contrat (2) ; on n'inspecte/corrige (4) qu'une quarantaine produite ; on ne signale (5) qu'un taux qu'on calcule. Le mode payload à l'import (1) est le socle de tout. À chaque étape : incréments visibles, commits clairs, rétrocompat vérifiée sur un import typé M6 pré-existant.

---

## 9. Définition du « terminé » global

À l'import d'un CSV, l'engineer choisit entre **colonnes typées** (décider le schéma maintenant, comportement M6 inchangé) et **payload JSONB** (capter fidèlement d'abord). En payload, le fichier atterrit dans `imports.<table>` sous forme d'un `payload` keyé par l'en-tête, **toutes valeurs en texte**, avec un `row_number` et un `source_file` par ligne — sans qu'aucune décision de type ne soit prise. Depuis le canvas médaillon, « Structurer » profile ce payload en réutilisant l'inférence du Module 6 (types proposés, fiabilité, ambiguïtés, pièges francophones), et l'engineer valide un **contrat de structuration** déterministe. Le control plane rend alors, **sans jamais faire écrire de SQL à l'IA**, trois modèles dbt : un bronze fidèle, un `__parsed` typé (**texte d'abord, puis cast gardé par type**), et un `__quarantine` matérialisé où atterrit **toute ligne dont un cast échoue**, tracée à la ligne avec sa valeur brute et le motif. L'engineer ouvre la quarantaine, comprend quelle colonne rejette et pourquoi, **corrige le type ou le format** (ou accepte le champ en texte) et, au re-run, les lignes réparées **rejoignent la sortie propre** — aucune ligne perdue, aucun `NULL` silencieux, aucune boucle passant par le LLM. La quarantaine est un **signal** (fidélité bronze au M16), jamais un échec, sauf garde bloquante explicitement activée. Un import « colonnes typées » et un projet qui n'importe rien en payload continuent de tourner exactement comme avant.

---

## 10. Hors périmètre v1

- **Structuration récurrente automatisée** : un dépôt SFTP nocturne re-alimentant le payload puis re-structurant — le contrat persisté (`contract_hash`) est déjà ce qu'il faut ; à construire sur signal client réel (cohérent avec l'évolution « import récurrent » du M6 et le File Watcher).
- **Réparation IA-assistée de la quarantaine** : proposer automatiquement le bon type/format depuis le motif dominant (« ça ressemble à une décimale française → `numeric` »). L'inférence déterministe le fait déjà partiellement ; l'assistance IA en amorçage est une porte naturelle, pas une nécessité v1.
- **Structuration multi-payload / dérive de forme guidée** : diff lisible entre deux formes de payload (clé apparue/disparue) pour re-proposer le contrat — le M6 note déjà cette idée pour le réimport.
- **Dérivation de tests dbt depuis le contrat** : un champ `date` non-null validé peut générer un test dbt matérialisé (cohérent avec le vocabulaire fermé de tests du M13/M16).

---

## 11. Décisions d'architecture prises seul (à valider avant de coder)

1. **Le payload atterrit dans `imports.<table>`, jamais `bronze`** (règle de fer du M6). Le DDL de référence `bronze.<table>` est donc **réécrit vers `imports`** ; le « bronze » du médaillon est le modèle dbt qui lit fidèlement ce payload. → *Confirmer la réconciliation de nommage avec le code d'origine.*
2. **Structuration = modèles dbt déterministes** (versionnés, dans la lignée, exécutés par Airflow), **pas** une table matérialisée par le control plane. Retenu pour rester dans la grammaire médaillon. → *Confirmer.*
3. **Contrat rattaché au `MedallionDataset` bronze**, pas au `FileImport` : la structuration est une préoccupation médaillon (lignée, run, propriété). → *Confirmer.*
4. **Défaut `on_cast_error = quarantine`** en mode payload (vs `null` en mode typé) : le mode payload existe précisément pour ne rien perdre en silence. → *Confirmer.*
5. **`<name>__quarantine` matérialisé en table**, avec payload d'origine conservé pour la correction ; politique de rétention = full-refresh par run (le payload source ne bouge pas). → *Confirmer la rétention.*
6. **Quarantaine non bloquante par défaut** (`report`), blocage du silver **opt-in** au-delà d'un seuil (invariant M16). → *Confirmer.*
7. **Casts gardés par helper `try_cast`-style déterministe**, chaque expression validée par `sql_validator` (M14) avant rendu — jamais de cast Postgres nu qui ferait échouer toute la requête sur une cellule. → *Confirmer l'approche (fonction SQL vs CASE gardé).*
8. **IA en amorçage seul** (pré-remplir les types via `schema_infer`), jamais dans le cast ni la quarantaine — l'engineer atteint tout résultat sans LLM. → *Confirmer (cohérent M13/M14/M16).*
