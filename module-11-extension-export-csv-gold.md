# Module 11 — Extension : export CSV des tables gold

> Document de spécification à utiliser avec Claude Code, en **extension du Module 11 (Restitution & publication)**. Petite brique de restitution : permettre à l'engineer de **télécharger n'importe quelle table de la couche gold en CSV**, en flux depuis le warehouse. Réutilise le pattern d'accès **lecture seule** du **Module 10** (aperçu), la **propriété M9** (contrôle d'accès), et la connexion warehouse déjà portée par `MedallionProject.warehouse_source_id`. **Ne recrée rien** : aucun nouveau moteur, aucune dépendance. **Zéro régression.** Ce n'est **pas** un module neuf — c'est trop petit pour son propre numéro.

---

## 0. Vision & rattachement

Le gold est la couche destinée à la consommation. Il manque le geste le plus basique : le sortir. Cette extension ajoute un **export CSV par table gold**, téléchargé directement sur la machine de l'engineer.

Rappel d'architecture (ta spec complète) : le gold **n'est pas dans MinIO**. Seul le bronze y est archivé en Parquet. Le gold est **matérialisé en schéma Postgres** par dbt. L'export lit donc la **table du warehouse**, en flux — il n'y a pas d'objet prêt à tendre côté store.

**Parti pris central — transit, jamais stockage.** L'export streame les lignes du warehouse vers le client via `COPY … TO STDOUT`, relayé par une `StreamingResponse`. Rien n'est **bufferisé en mémoire**, **écrit sur disque**, ni **loggé** côté control plane. C'est exactement le relais lecture seule du M10 (aperçu), poussé jusqu'à la table entière au lieu d'un échantillon. L'invariant « le control plane ne stocke jamais la donnée brute » est respecté : la donnée transite, elle ne se pose pas.

**Portée : gold uniquement.** Silver et bronze sont exclus en v1 — l'export est une capacité de *restitution*, pas d'accès brut.

**Prérequis** : **M11** (restitution — rattachement) et **M10** (pattern d'accès lecture seule au warehouse, emplacement du bouton). **M9** (propriété). La connexion warehouse existe déjà (`warehouse_source_id`, secrets Fernet).

---

## 1. Stack technique

**Aucune dépendance nouvelle.**

- **`psycopg` (v3)** — déjà présent : `cursor.copy("COPY (…) TO STDOUT (FORMAT CSV, HEADER)")`, itéré par blocs.
- **FastAPI `StreamingResponse`** — déjà présent : `media_type="text/csv"`, en-tête `Content-Disposition: attachment`.
- Résolution de la table physique et de la connexion depuis les métadonnées plateforme (`MedallionDataset`, `MedallionProject.warehouse_source_id`) — pas de saisie libre.

---

## 2. Conventions transverses (héritées)

- **Lecture seule** : le `SELECT` sous le `COPY` ne touche que la table gold ; aucune écriture warehouse.
- **Identifiants quotés** : schéma et table proviennent des métadonnées plateforme (jamais d'un champ libre) et sont **quotés** (`psycopg.sql.Identifier`, jamais de f-string ni de concaténation) — même hygiène que le DDL du M6.
- **Secrets** : connexion warehouse via la `data_source` du projet, secret Fernet, jamais en clair, jamais loggé.
- **Propriété M9** : accès gouverné par la propriété du projet ; **404** (pas 403) si non autorisé, pour ne pas révéler l'existence du projet.
- **Thème** : bouton conforme aux tokens (Inter UI, icône Tabler outline).

---

## 3. Mécanisme

**Endpoint** : `GET /{pid}/datasets/{dataset_id}/export.csv`

1. Charger le `MedallionDataset` ; **rejeter si `layer != gold`** (404 — la ressource d'export n'existe que pour le gold).
2. Vérifier la **propriété M9** (404 sinon).
3. Résoudre schéma gold + table physique (depuis `target` du projet → schéma préfixé, et le nom matérialisé du dataset) et ouvrir la connexion warehouse (`warehouse_source_id`, secret Fernet).
4. Streamer :
   ```
   COPY (SELECT * FROM <schema_gold>.<table>) TO STDOUT WITH (FORMAT CSV, HEADER)
   ```
   via `cursor.copy(...)`, yieldé par blocs dans une `StreamingResponse`.
5. En-têtes : `text/csv`, `Content-Disposition: attachment; filename="<dataset>_<yyyymmdd-hhmm>.csv"`.
6. Écrire **une ligne de journal d'export** (§4) à l'ouverture du flux (best-effort, n'interrompt jamais le téléchargement).

**Export = table entière.** Pas de sélection de colonnes, pas de filtre, pas de limite en v1 (cf. hors périmètre).

**Frontend** : bouton **« Exporter en CSV »** sur chaque table gold, à côté de l'aperçu M10 (ou dans la zone restitution M11). Déclenche le téléchargement du navigateur. Visible seulement sur les datasets `layer = gold`.

---

## 4. Modèle de données (delta)

- **`ExportLog` (nouvelle — petite)** : `id`, `project_id` (FK), `dataset_id` (FK), `exported_by` (FK `users`), `exported_at`, `kind` (`csv`), `row_count` (nullable — renseigné si connu sans coût, sinon laissé nul), `client_ip` (nullable). Traçabilité d'export, pertinente en santé/public.
  - *Note* : c'est la généralisation du `DbtExportLog` évoqué pour l'export dbt — **une seule table `ExportLog`** couvre les deux (`kind ∈ {csv, dbt_project}`), pas deux tables.
- **Aucune autre table.** `MedallionDataset`, `MedallionProject` : inchangés.

---

## 5. Sécurité & souveraineté

- **La donnée transite, ne se pose pas** : streaming pur, jamais bufferisée/écrite/loggée côté control plane (seules les métadonnées d'export le sont).
- **Gold uniquement** : silver/bronze inaccessibles par cet endpoint.
- **Propriété M9** : 404 si non autorisé.
- **Auditabilité** : `ExportLog` trace qui a exporté quoi et quand — exigence de fait dans tes secteurs cibles.
- **Souveraineté** : la donnée reste dans le périmètre du tenant (le control plane du tenant relaie vers l'engineer du tenant) ; rien ne sort vers un tiers, rien vers un LLM.

---

## 6. Roadmap de construction

1. **Étape 1 — Export en flux.** Endpoint `GET /{pid}/datasets/{dataset_id}/export.csv` : garde `layer = gold`, propriété M9, `COPY … TO STDOUT` streamé en `StreamingResponse`, identifiants quotés. Bouton « Exporter en CSV » sur les tables gold. *DoD* : télécharger une table gold produit un CSV valide (en-tête + lignes) ; une grosse table s'exporte **sans pic mémoire** côté control plane (mesuré) ; l'endpoint renvoie **404** sur un dataset silver/bronze et sur un projet non possédé.

2. **Étape 2 — Journal d'export.** Table `ExportLog` (généralisée `csv | dbt_project`) ; écriture best-effort à l'ouverture du flux ; vue simple des exports récents d'un projet. *DoD* : chaque export gold crée une ligne `ExportLog` (qui, quand, quelle table) ; l'échec d'écriture du journal **n'interrompt pas** le téléchargement.

---

## 7. Hors périmètre (v1)

- **Silver / bronze** : non exportables — restitution = gold.
- **Sélection de colonnes, filtres, limite de lignes** : export = table entière.
- **Format Parquet & export *vers* MinIO/lac** : c'est une capacité différente (sink / reverse-ETL, symétrique de l'ingestion M6) — **module dédié à venir**, pas cette extension.
- **Génération asynchrone / très gros volumes** : le streaming gère la mémoire ; si un client bute sur la *durée* d'un téléchargement massif, on ajoutera une génération asynchrone alors — pas avant (principe du frigo).
- **Export planifié / récurrent** : hors périmètre.
- **Droit d'export distinct du droit de lecture** : en v1, exporter = pouvoir lire (propriété M9). Un droit séparé est une évolution possible (cf. §8).

---

## 8. Décisions prises seul (à valider)

- **Rattachement au M11 (restitution)**, bouton co-localisé avec l'aperçu M10 — plutôt qu'un module neuf (trop petit).
- **Gold uniquement en v1** : silver/bronze exclus, cohérent avec « restitution ≠ accès brut ».
- **Streaming pur `COPY TO STDOUT`, jamais de buffer/log de la donnée** : respecte l'invariant control plane, même relais lecture seule que le M10.
- **`ExportLog` unique et généralisée** (`csv | dbt_project`) plutôt que deux tables — journal activé par défaut pour la traçabilité santé/public.
- **Droit d'export = droit de lecture en v1** : pas de permission distincte pour l'instant ; à rouvrir si un client réclame une séparation (ex. lecture autorisée, export soumis à validation).
- **CSV seul en v1** : Parquet et publication vers le lac renvoyés au futur module sink.
