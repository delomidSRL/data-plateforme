# Module 16 — Qualité intrinsèque de la donnée : cohérence, intégrité, réconciliation par couche (extension de l'onglet Qualité du Module 5)

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT », **du Module 5 (Observabilité des données)** dont il étend l'onglet Qualité et le socle de collecte, et **du Module 14 (Fiabilisation silver)** dont il réutilise la détection de relations et le grain déclaré. Construis **strictement dans l'ordre des étapes** (§9), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien : ce module **complète le Module 5**, il ne le duplique pas. Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** sur les modules existants (0-15) : un projet qui n'active aucun indicateur de cohérence continue de tourner exactement comme avant.

---

## 0. Vision & ordre de dépendance

Le Module 5 surveille la donnée produite sur **un seul axe : la dérive dans le temps**. Fraîcheur, volume, tests dbt, schéma — comparés run à run, à seuils fixes. Il répond à « par rapport à avant ? ». Il ne dit rien sur la donnée **à l'intérieur d'un run** : il ignore si la colonne `email` contient des emails, si `date_fin < date_debut`, si un `code_produit` pointe vers un produit qui existe. Un run peut être vert, stable en volume, schéma inchangé — et plein de valeurs incohérentes.

Ce module ajoute le **deuxième axe, orthogonal** : la qualité **intrinsèque** d'un instantané de données. Il répond à une question que le Module 5 ne pose jamais : **dans cet instantané, la donnée est-elle saine ?** Validité, cohérence intra-ligne, intégrité référentielle réelle, réconciliation d'agrégats. Contrairement à la dérive, la cohérence a du sens **dès le premier run**, sans historique.

**Parti pris central : la couche change le sens de la qualité.** On ne mesure pas la même chose selon la couche médaillon :
- **bronze** → *fidélité d'ingestion* : ai-je capté la source sans perte ni corruption ?
- **silver** → *intégrité des transformations* : jointures, normalisation, grain sont-ils sains ?
- **gold** → *cohérence de restitution* : réconciliation, plausibilité, complétude métier.

Le jeu d'indicateurs est **dégressif** : le bronze se contente de 3-4 signaux de fidélité (l'intégrité référentielle et la réconciliation n'ont pas de sens avant les transformations) ; le poids de la mesure est sur silver et gold.

**Parti pris d'invariant IA : l'IA ne calcule jamais un indicateur.** Toute la mesure de qualité est **déterministe** (SQL pur : ratios, orphelins, profiling, réconciliation). L'IA reste une **fonction bornée** cantonnée à trois rôles, tous en amont ou en aval du calcul déterministe :
1. **Définir le contrat de qualité** — proposer *quels* checks poser sur *quelle* colonne (motif de validité, prédicat de cohérence, borne de plausibilité, règle conditionnelle), en lisant la sémantique (annotations M13). L'engineer valide.
2. **Amorcer la baseline & pondérer** — pré-remplir la déclaration de baseline et suggérer les poids du score composite selon le domaine du pipeline. L'engineer tranche.
3. **Expliquer un défaut mesuré** — transformer un taux (`taux_orphelins = 1,2 %`) en diagnostic lisible. En aval, jamais en amont.

Ce cadre reproduit exactement le pattern M13/M14 : l'IA propose, le déterministe calcule et valide, l'humain approuve.

**Parti pris de baseline : c'est une assertion de vérité terrain, déclarée par l'engineer.** Plusieurs indicateurs (complétude d'ingestion, réconciliation, conservation du total, complétude dimensionnelle) supposent une **baseline** : un volume source attendu, une mesure qui doit se conserver, des dimensions obligatoires. Cette baseline **ne se déduit pas des données** — elle est un fait externe que seul quelqu'un qui connaît la source peut affirmer. La faire inférer par l'IA rendrait le raisonnement circulaire (comparer la donnée à une baseline dérivée de la donnée) : une source déjà amputée passerait pour conforme. Donc **l'engineer déclare, l'IA amorce seulement**. La baseline est **globale par pipeline**, **optionnelle par assertion**, et **ancrée implicitement à une couche** selon la nature de l'assertion.

**Parti pris d'emplacement : on complète le Module 5, on ne crée pas de module parallèle.** Le module vit dans le **même onglet Qualité**, réutilise le **même socle** (`DataQualitySnapshot`, `DataQualityRule`, `DataQualityAlert`, notifications email/webhook) et la **même collecte post-run** (déclenchée en fin de run via `services/airflow_api.py`). C'est la **seconde moitié du Module 5** — celle que sa propre §9 annonçait sans la construire. Le module reste **entièrement dans le control plane**, interroge les warehouses tenant **en lecture seule**, ne déploie aucun conteneur chez le tenant.

**Parti pris de collecte en passage unique (best-effort, indépendant par indicateur).** Les indicateurs de cohérence se calculent dans **le même balayage post-run** que les 4 signaux du Module 5, écrits dans le même snapshot enrichi. Comme au Module 5, la collecte **ne fait jamais échouer un run** : chaque indicateur se calcule et s'écrit indépendamment, avec timeout court ; un indicateur qui échoue (JOIN lourd, timeout warehouse) laisse un **trou propre** (`status = skipped`) sans emporter les autres ni la collecte M5 déjà en place.

**Prérequis** : **Module 5 terminé** (socle qualité : snapshot, collecte post-run, règles, alertes, notifications, onglet Qualité — **obligatoire, c'est son extension**) ; **Module 13** (annotations sémantiques, `services/ai_client.py`, `get_ai_config()`, intent) ; **Module 14** (`source_relationships` pour l'intégrité référentielle, grain déclaré pour l'unicité, `sql_validator.py` pour valider les prédicats générés). Modules 2 (introspection), 3 (médaillon, preview), 9 (propriété). Module 6 utile mais non requis (taux de rejet de parsing des imports). Module 12 utile mais non requis (dimensions structurantes du dashboard). Ce module ajoute **trois tables applicatives** (`data_quality_metrics`, `data_quality_checks`, `data_quality_baselines`), **deux services** (`quality_intrinsic.py`, `quality_contract.py`), **étend** `services/quality_collector.py`, `services/quality_rules.py` et les modèles `DataQualitySnapshot` / `DataQualityRule` / `DataQualityAlert` du Module 5, plus des ajouts frontend ciblés sur l'onglet Qualité.

---

## 1. Stack technique (rappel & ajout)

**Aucune dépendance nouvelle.** Tout est déjà présent :
- **Calcul des indicateurs** : requêtes SQL sur le warehouse tenant via `services/connections.py` / SQLAlchemy 2.x — `count(*)`, `count(distinct …)`, `LEFT JOIN … IS NULL` (orphelins), agrégats de réconciliation, lecture `information_schema`. Aucun profiling exotique : du SQL standard, multi-dialecte via la connexion projet.
- **Validation des prédicats/motifs générés par l'IA** : `services/sql_validator.py` (Module 14, `sqlglot`) — un prédicat de cohérence ou un motif proposé par l'IA est une expression SQL, validée en AST (SELECT-only, lecture seule, colonnes ∈ introspection, aucune écriture) **avant** d'être persisté dans le contrat.
- **Détection de relations & grain** : `source_relationships` et le grain déclaré du plan (Module 14) — consommés, pas recalculés.
- **Client IA** : `services/ai_client.py` (socle) — `chat_completion(messages, ...)`. Consommé. **Aucune** variable `.env` nouvelle.
- **Collecte & déclencheur** : `services/quality_collector.py` (Module 5) étendu — même point de branchement sur la fin de run (`MedallionRun.state → success/failed`), aucun nouveau polling.
- **Notifications** : réutilise `services/quality_notify.py` (email SMTP du Module 0, webhook `httpx`) sans une ligne neuve.
- **Migrations Alembic** : trois tables nouvelles + colonnes ajoutées (nullable, défauts sûrs) à `DataQualityRule` et à l'énuméré `type` de `DataQualityAlert`. `DataQualitySnapshot` **inchangé structurellement** (les résultats de cohérence vivent dans la table fille `data_quality_metrics`, rattachée au snapshot).

---

## 2. Conventions transverses (héritées des Modules 5, 13, 14)

- **Best-effort, jamais bloquant** : la collecte de cohérence ne fait jamais échouer un run ; chaque indicateur est indépendant, avec timeout court ; un échec se logue et pose `status = skipped`.
- **Zéro credential en dur** : accès warehouse via `data_sources` / `services/connections.py`, comme dbt et le Module 5.
- **Hygiène de la donnée face au LLM** : l'IA reçoit **schémas + statistiques agrégées + annotations sémantiques + relations agrégées** — **jamais de lignes brutes**, jamais de valeurs individuelles. Un motif ou un prédicat est proposé à partir du *profil* d'une colonne, pas de son contenu.
- **Sortie IA fermée** : chaque proposition de check (motif, prédicat, borne, mesure conservative, dimension) est validée par un schéma Pydantic v2 strict, puis — pour les checks exprimés en SQL — par `sql_validator.py`. Hors cadre → rejet + message lisible, jamais persisté.
- **JSON-mode explicite** : prompts en JSON-mode, jamais dépendants d'un format de function-call propriétaire ; le `.env` (`*_BASE_URL`, `*_API_KEY`, `*_MODEL`) reste le seul point de bascule Mistral ↔ Qwen ↔ autre.
- **Idempotence** : recollecter les métriques d'un run déjà historisé ne crée pas de doublon (unicité `(snapshot_id, dataset_id, indicator, target_column)`). Une suggestion IA rejouée ne réappelle pas le LLM si le contrat existe déjà.
- **Rôles & propriété** : consultation de l'onglet Qualité ouverte à `engineer` ; déclaration de baseline et validation du contrat de qualité = **écriture gouvernée par la propriété** (`get_owned_project`, Module 9), accès non autorisé → 404. Gestion des seuils et canaux réservée à `admin` (comme au Module 5).
- **Secrets** : inchangé (Fernet, `APP_SECRET_KEY`), aucun secret nouveau introduit.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / `--text #1D252D` / `--text-muted #5B6774` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, valeurs / colonnes / mesures / SQL en **JetBrains Mono**. Focus clavier visible, `prefers-reduced-motion` respecté.

---

## 3. Catalogue des indicateurs par couche (référence des formules)

Chaque indicateur produit un **taux de défaut** ∈ [0,1], converti en **score** = `1 − taux_défaut` (1 = parfait). Les indicateurs marqués **⟨baseline⟩** ne s'évaluent qu'avec une assertion déclarée (§6) ; sans elle, ils dégénèrent proprement en « variation vs run précédent » (comportement Module 5) ou restent `skipped`. Les indicateurs marqués **⟨contrat⟩** nécessitent un check paramétré validé (§7). Les autres sont **auto-portants** (aucune déclaration requise).

### 3.1 Bronze — fidélité d'ingestion

| Indicateur | Portée | Formule (taux de défaut sauf mention) | Rôle IA |
|---|---|---|---|
| **Complétude d'ingestion** ⟨baseline⟩ | table | `1 − rows_bronze / rows_source_attendues` | — |
| **Taux de rejet de parsing** (imports M6) | table | `lignes_rejetées / lignes_totales` | — |
| **Conformité de type** ⟨contrat⟩ | colonne | `1 − count(castable vers type_cible) / count(non null)` | propose le `type_cible` depuis le nom/sémantique |
| **Null rate brut** *(descriptif)* | colonne | `count(*) filter (col IS NULL) / count(*)` | — |
| **Doublons bruts** *(descriptif)* | table | `1 − count(distinct *) / count(*)` (ligne intégrale) | — |

> En bronze, null rate et doublons sont **descriptifs, pas des alertes** : une source brute est légitimement sale. Ils fixent la **baseline** que le silver doit corriger (cf. gain de complétude §3.2).

### 3.2 Silver — intégrité des transformations (le cœur)

| Indicateur | Portée | Formule (taux de défaut) | Rôle IA |
|---|---|---|---|
| **Intégrité référentielle** (orphelins) | relation | `count(child) filter (fk NOT IN (select pk from parent)) / count(child)` | fournit *quelles* FK vérifier via `source_relationships` (M14) |
| **Taux de perte à la jointure** | table | `1 − rows_silver / rows_bronze_éligibles` | explique si la perte est un filtre voulu ou une jointure trop stricte |
| **Unicité du grain** | table | `1 − count(distinct grain_cols) / count(*)` *(attendu = 0)* | fournit le grain déclaré (M14) ; propose les colonnes si absent |
| **Validité de format** ⟨contrat⟩ | colonne | `1 − count(match motif) / count(non null)` | **propose le motif/domaine** depuis le type sémantique |
| **Cohérence intra-ligne** ⟨contrat⟩ | table | `count(*) filter (prédicat violé) / count(*)` | **propose les prédicats** (ex. `date_fin ≥ date_debut`, `montant ≥ 0`) |
| **Normalisation catégorielle** | colonne | `1 − count(distinct valeur_attendue) / count(distinct valeur)` *(cardinalité résiduelle)* | signale qu'une colonne « binaire » à 14 modalités = normalisation ratée |
| **Gain de complétude** *(score direct)* | colonne | `null_rate_bronze − null_rate_silver` *(doit être ≥ 0)* | — |

### 3.3 Gold — cohérence de restitution

| Indicateur | Portée | Formule (taux de défaut) | Rôle IA |
|---|---|---|---|
| **Réconciliation d'agrégat** ⟨baseline⟩ | mesure | `abs(sum(mesure)_gold − sum(mesure)_silver) / sum(mesure)_silver` *(→ 0)* | **propose quelle mesure doit se conserver** (une somme de montants, pas un COUNT) |
| **Conservation du total bout-en-bout** ⟨baseline⟩ | mesure | `abs(1 − sum(mesure)_gold / sum(mesure)_source)` | explique à quelle couche la déperdition s'est produite |
| **Complétude dimensionnelle** ⟨baseline⟩ | dimension | `1 − count(distinct dim présentes) / count(distinct dim attendues)` | propose les dimensions structurantes depuis l'intention (M12/M13) |
| **Complétude conditionnelle métier** ⟨contrat⟩ | table | `count(*) filter (condition ET cible IS NULL) / count(*) filter (condition)` | **propose la règle** (ex. `statut=facturé ⇒ montant NOT NULL`) |
| **Plausibilité des mesures** ⟨contrat⟩ | colonne | `count(*) filter (mesure NOT BETWEEN min AND max) / count(*)` ; ou IQR : hors `[Q1−1,5·IQR, Q3+1,5·IQR]` | **propose les bornes métier** (âge ∈ [0,120]) ; IQR est déterministe |

### 3.4 Score composite par couche (tri visuel uniquement)

Pour la lecture d'ensemble, chaque couche d'un pipeline agrège ses indicateurs :

```
score_couche = Σ (wᵢ · scoreᵢ)     avec Σ wᵢ = 1,  scoreᵢ = 1 − taux_défautᵢ
```

- **Poids `wᵢ` uniformes par défaut** (déterministe). L'IA peut *suggérer* un ajustement selon le domaine (un pipeline financier pondère la réconciliation, un pipeline patient l'intégrité référentielle) ; l'engineer valide. Les poids vivent dans `DataQualityRule.layer_weights` (nullable = uniforme).
- **Le score composite ne sert qu'au tri visuel** — quelle couche de quel pipeline est en rouge. On **ne pilote jamais** sur le score seul : une cellule rouge se déplie **toujours** sur les indicateurs bruts. Un score à 0,95 peut masquer un indicateur catastrophique. C'est le même refus des scores nus qu'au Module 14 (evidence, pas score).
- **Non stocké** : le composite est calculé **à la lecture** depuis `data_quality_metrics` (pas de dénormalisation).

---

## 4. Étape 1 — Indicateurs auto-portants & collecte post-run (le socle)

### 4.1 Objectif
Calculer et historiser les indicateurs qui **ne nécessitent aucune déclaration** (ni baseline ni contrat) : orphelins, perte à la jointure, unicité du grain, doublons bruts, null rate, normalisation catégorielle, gain de complétude. Les brancher sur le **même balayage post-run** que le Module 5, dans un snapshot enrichi. Sans écran ni alerte à ce stade — une collecte fiable et interrogeable. **Socle indispensable** : rien ne s'affiche ni ne s'alerte sans métrique.

### 4.2 Modèle (nouvelle table fille, base applicative)
`DataQualityMetric` (SQLAlchemy 2.x + migration Alembic) :
- `id`, `snapshot_id` (FK `data_quality_snapshots` — Module 5), `dataset_id` (FK), `project_id` (FK), `layer` (`bronze | silver | gold`), `indicator` (enum, cf. §3), `target_column` (str, nullable — colonne/relation/mesure concernée), `computed_at`.
- **résultat** : `defect_rate` (float, nullable), `score` (float 0-1, nullable), `raw` (JSONB — numérateur/dénominateur bruts, ex. `{"orphans": 1200, "total": 100000}` pour un diagnostic lisible), `status` (`ok | warning | critical | skipped`).
- Unicité **(snapshot_id, dataset_id, indicator, target_column)** → idempotence.

> `DataQualitySnapshot` reste **inchangé** (ses 4 signaux M5) et devient le parent des métriques de cohérence. Table fille plutôt qu'élargissement du snapshot avec N colonnes : le nombre de résultats est variable (par colonne, par relation) — cf. décision §13.

### 4.3 Services
- `services/quality_intrinsic.py` (nouveau) : pour un `MedallionRun` terminé, pour chaque dataset et sa couche, calcule les indicateurs **auto-portants** applicables (les orphelins consomment `source_relationships` ; l'unicité consomme le grain déclaré ; les autres sont du SQL direct). Écrit un `DataQualityMetric` par indicateur, **best-effort et indépendant** (un échec → `skipped`, sans emporter les autres).
- **Extension de `services/quality_collector.py` (Module 5)** : au **même point de déclenchement** (fin de run), après la collecte des 4 signaux M5, appeler `quality_intrinsic.collect(run)` dans le **même passage**. Aucun nouveau mécanisme de déclenchement.

### 4.4 Endpoints (réutiliser `/api/medallion/projects`)
- `GET /{pid}/quality/metrics?run_id=…` : métriques de cohérence d'un run (ou du dernier), groupables par couche.
- `POST /{pid}/quality/metrics/recompute` : rejeu manuel (debug/backfill), idempotent.

### 4.5 Définition du « terminé » (étape 1)
1. Après un run, un `DataQualityMetric` par indicateur auto-portant applicable est créé, rattaché au snapshot M5 du même run.
2. Recollecter le même run ne crée pas de doublon.
3. Un indicateur qui échoue (relation absente, timeout) pose `status = skipped` et **n'interrompt ni les autres indicateurs ni la collecte M5**.
4. `raw` contient les compteurs bruts (ex. orphelins : `{orphans, total}`) permettant un diagnostic ultérieur.
5. Zéro régression : un projet Module 5 sans ce module produit des snapshots identiques ; l'historique déjà collecté se relit sans métriques de cohérence.

---

## 5. Étape 2 — Tableau de suivi par couche (à l'écran)

### 5.1 Objectif
Matérialiser le **tableau de suivi** demandé : une matrice **pipeline × couche** dans l'onglet Qualité, score composite par couche en **photo du dernier run**, dépliable sur les indicateurs bruts. Aucune alerte encore — on montre, on n'agit pas.

### 5.2 Frontend (onglet Qualité du Module 5, étendu)
Deux temporalités, deux grammaires visuelles — **côte à côte, jamais fusionnées** :
- **En-tête de l'onglet — la matrice de cohérence** (nouvelle dimension) : lignes = tables (groupées par couche bronze/silver/gold), colonnes = indicateurs applicables ; chaque cellule = score en photo du dernier run (vert → rouge accent). En haut, un **score composite par couche**. Toute cellule rouge se **déplie** sur `defect_rate` + `raw` (ex. « `gold_admissions` · intégrité référentielle : 1,2 % — 1 200 lignes orphelines sur 100 000 »).
- **Sous chaque table, deux lectures distinctes** : à gauche l'**évolution** (Module 5 : sparklines fraîcheur/volume/schéma, « par rapport à avant »), à droite la **cohérence** (ce module : indicateurs en photo, « sain maintenant »). Même écran, deux colonnes de sens — on ne mélange pas « ça a bougé » et « c'est faux ».
- Valeurs en **JetBrains Mono**, accent `#E57200`, zone claire / sidebar sombre. Accessible à `engineer`.

### 5.3 Endpoints
- `GET /{pid}/quality/overview` : matrice agrégée (par table, par couche, score composite calculé à la lecture) pour le dernier run — ou un run donné.

### 5.4 Définition du « terminé » (étape 2)
1. L'onglet Qualité affiche la matrice pipeline × couche avec un score composite par couche.
2. Une cellule dégradée se déplie sur l'indicateur brut et ses compteurs (`raw`).
3. La lecture « dérive » (M5) et la lecture « cohérence » coexistent par table sans se confondre.
4. Un pipeline sans métrique de cohérence (projet M5 seul) affiche l'onglet Qualité **exactement comme avant**.

---

## 6. Étape 3 — Baseline globale par pipeline

### 6.1 Objectif
Débloquer les indicateurs à **baseline** (complétude d'ingestion, réconciliation, conservation du total, complétude dimensionnelle) via une **déclaration globale, unique par pipeline**, faite par l'engineer, **optionnelle par assertion**, **ancrée par couche** implicitement.

### 6.2 Modèle (nouvelle table, Alembic)
`DataQualityBaseline` :
- `id`, `project_id` (**unique** — une baseline par pipeline), `updated_at`, `updated_by`.
- `assertions` (JSONB, chaque bloc optionnel) :
  - `expected_source_volume` : `{ value, source_ref }` → ancré **bronze** (complétude d'ingestion).
  - `conservative_measures` : `[ { column } ]` → ancré **bout-en-bout** (réconciliation, conservation du total).
  - `required_dimensions` : `[ { column } ]` → ancré **gold** (complétude dimensionnelle).

> La déclaration est **globale et unique**, mais chaque assertion **pointe implicitement la couche** qu'elle contraint — l'engineer ne raisonne jamais couche par couche. Légèreté de saisie du global, précision d'évaluation du fin.

### 6.3 Services
- **Extension de `quality_intrinsic.py`** : à la collecte, résoudre la baseline du projet et calculer les indicateurs à baseline **contre la couche ancrée** de chaque assertion.
- **Amorçage IA (borné)** : à l'ouverture de l'écran de baseline, `quality_contract.suggest_baseline(project)` **pré-remplit** un brouillon (« cette colonne ressemble à un montant → candidate à la conservation ? », « ces dimensions structurent le dashboard M12 → obligatoires ? ») à partir des profils + annotations, **jamais affirmé** : l'engineer confirme ou corrige. Sortie fermée (Pydantic v2).

### 6.4 Endpoints
- `GET /{pid}/quality/baseline` · `PUT /{pid}/quality/baseline` (écriture gouvernée par la propriété).
- `POST /{pid}/quality/baseline/suggest` (brouillon IA, non persistant).

### 6.5 Frontend
- Sous-écran **« Baseline »** dans l'onglet Qualité : trois blocs optionnels (volume attendu, mesures conservatives, dimensions obligatoires), brouillon IA pré-rempli et **explicitement modifiable**, chaque assertion effaçable. Réservé au propriétaire du projet.
- **Double chemin drift / violation** : quand un indicateur à baseline dévie, l'alerte (étape 5) propose **deux issues** — « corriger la donnée » ou « la source a changé, mettre à jour la baseline » — au lieu d'imposer un défaut. Mettre à jour la baseline versionne (`updated_at` / `updated_by`).

### 6.6 Définition du « terminé » (étape 3)
1. Je déclare tout ou partie des trois assertions ; une baseline non déclarée ne casse rien (indicateurs `skipped` ou repli variation M5).
2. Un volume source déclaré débloque la complétude d'ingestion contre le bronze ; une mesure conservative débloque la réconciliation bout-en-bout ; des dimensions obligatoires débloquent la complétude dimensionnelle contre le gold.
3. Le brouillon IA pré-remplit sans jamais s'imposer ; je peux tout vider.
4. Une déviation à baseline offre le choix explicite « corriger » vs « mettre à jour la baseline ».

---

## 7. Étape 4 — Contrat de qualité paramétré (IA propose, engineer valide)

### 7.1 Objectif
Débloquer les indicateurs à **contrat** (validité de format, cohérence intra-ligne, plausibilité, complétude conditionnelle, conformité de type) : l'IA **propose** les checks paramétrés (motifs, prédicats, bornes, règles) en lisant la sémantique ; l'engineer **valide** ; les checks se persistent et se rejouent à chaque run.

### 7.2 Modèle (nouvelle table, Alembic)
`DataQualityCheck` :
- `id`, `project_id` (FK), `dataset_id` (FK, nullable = portée projet), `layer`, `target_column` (nullable), `check_type` (`type_conformity | format_validity | intra_row_consistency | plausibility | conditional_completeness`), `parameters` (JSONB — motif, prédicat SQL, bornes min/max, condition+cible…), `source` (`ai_suggested | engineer`), `status` (`proposed | active | dismissed`), `created_at`.
- Unicité fonctionnelle sur `(dataset_id, check_type, target_column, hash(parameters))` pour éviter les doublons.

### 7.3 Services
- `services/quality_contract.py` (nouveau) : `suggest_checks(dataset)` construit un prompt **JSON-mode** (schémas + stats agrégées + annotations — **jamais de lignes brutes**) et renvoie des propositions de checks. Chaque proposition est validée par un **schéma Pydantic v2 strict**, et — pour les checks exprimés en SQL (prédicat, condition, motif compilé en expression) — par **`sql_validator.py` (M14)** : SELECT-only, lecture seule, colonnes ∈ introspection, aucune écriture. Hors cadre → rejeté, jamais présenté à l'engineer.
- **Extension de `quality_intrinsic.py`** : à la collecte, charger les checks `active` du dataset et évaluer les indicateurs à contrat correspondants.

### 7.4 Endpoints
- `POST /{pid}/quality/checks/suggest?dataset_id=…` (propositions IA, non persistées).
- `GET /{pid}/quality/checks` · `POST /{pid}/quality/checks` (valider/créer) · `PUT /{id}` (activer/désactiver) · `DELETE /{id}`.

### 7.5 Frontend
- Sous-écran **« Contrôles »** dans l'onglet Qualité : liste des checks proposés par l'IA (badge `ai_suggested`) que l'engineer **active**, **modifie** ou **écarte** ; possibilité d'ajouter un check manuel. Prédicat/motif affiché lisiblement (mono), avec l'evidence (colonne, type sémantique) qui a motivé la proposition.

### 7.6 Définition du « terminé » (étape 4)
1. L'IA propose des checks pertinents à partir de la sémantique (ex. motif email, `date_fin ≥ date_debut`, borne d'âge), **sans jamais accéder aux lignes brutes**.
2. Un prédicat/motif invalide (écriture, colonne inexistante, cross-join) est rejeté par `sql_validator.py` avant d'atteindre l'engineer.
3. J'active un check ; il est évalué au run suivant et alimente la matrice ; je l'écarte ; il ne réapparaît pas.
4. Un check manuel se saisit et fonctionne à l'identique.

---

## 8. Étape 5 — Règles de couche, alertes typées & explication IA

### 8.1 Objectif
Passer de « je montre » à « je détecte », en **réutilisant le socle d'alertes du Module 5** : seuils de défaut par couche, alertes **typées cohérence**, poussées par les canaux M5 existants, et **expliquées** par l'IA en aval.

### 8.2 Modèles (extension du Module 5, Alembic, défauts sûrs)
- **`DataQualityRule` étendu** : `orphan_rate_max` (défaut 0), `join_loss_max_pct` (défaut 5), `validity_min_pct` (défaut 95), `reconciliation_tolerance_pct` (défaut 0.5), `plausibility_max_pct` (défaut 1), `layer_weights` (JSONB nullable = poids uniformes). Surcharge fine par `dataset_id` possible, comme au M5.
- **`DataQualityAlert` étendu** : l'énuméré `type` accueille `integrity | validity | consistency | reconciliation | plausibility | completeness` **en plus** des types M5 (`volume | freshness | tests | schema`). **Aucune table d'alertes nouvelle** — c'est ce qui rend l'unification propre plutôt que cosmétique.

### 8.3 Services
- **Extension de `services/quality_rules.py` (M5)** : après la collecte (étapes 1/3/4), comparer chaque `DataQualityMetric` aux seuils de couche → générer les `DataQualityAlert` typés. Anti-bruit hérité (pas de ré-émission d'une alerte identique déjà `open`). Regroupement par run pour la notification (réutilise `quality_notify.py`).
- **Explication IA (bornée, en aval)** : `quality_contract.explain_alert(alert)` transforme le défaut mesuré + ses `raw` en diagnostic lisible (« 1 200 consommations pointent vers un médicament absent du référentiel ; tes agrégats par DCI sont sous-estimés »). L'IA **n'a mesuré ni décidé** — elle formule. Optionnel, mis en cache sur l'alerte.

### 8.4 Frontend
- **Zone d'alertes unifiée mais typée** dans l'onglet Qualité : une seule liste M5, chaque alerte porte son `type` (l'engineer voit si c'est un *changement à enquêter* — dérive — ou un *défaut à corriger* — cohérence). Les alertes à baseline offrent le double chemin « corriger » / « mettre à jour la baseline » (§6.5). Explication IA dépliable.
- Les seuils de couche s'ajoutent au sous-écran **« Seuils »** existant du M5 (défauts pré-remplis).

### 8.5 Définition du « terminé » (étape 5)
1. Un taux d'orphelins > seuil, une validité < seuil, une réconciliation hors tolérance génèrent chacun une alerte typée au message explicite.
2. L'alerte apparaît dans la **liste M5 unique**, distinguable par son `type`, et se pousse par les canaux email/webhook M5 sans code de notification neuf.
3. J'acquitte une alerte ; elle n'est pas ré-émise en boucle.
4. Une alerte à baseline propose « corriger » vs « mettre à jour la baseline ».
5. L'explication IA est lisible et n'invente aucun chiffre (elle reformule `defect_rate` / `raw`).
6. Aucune alerte parasite sur un projet nominal.

---

## 9. Roadmap de construction

Construire **strictement dans cet ordre** — chaque étape s'appuie sur la précédente, démo par « Définition du terminé » :

1. **Étape 1 — Indicateurs auto-portants & collecte** : `DataQualityMetric`, `services/quality_intrinsic.py`, extension de `quality_collector.py` (passage unique post-run). Démo = §4.5.
2. **Étape 2 — Tableau de suivi** : matrice pipeline × couche + score composite dans l'onglet Qualité, `GET /quality/overview`. Démo = §5.4.
3. **Étape 3 — Baseline globale** : `DataQualityBaseline`, écran de déclaration, amorçage IA, indicateurs à baseline, double chemin drift/violation. Démo = §6.6.
4. **Étape 4 — Contrat de qualité** : `DataQualityCheck`, `services/quality_contract.py` (suggestion IA + validation `sql_validator`), écran « Contrôles », indicateurs à contrat. Démo = §7.6.
5. **Étape 5 — Règles, alertes typées & explication IA** : extension `DataQualityRule` / `DataQualityAlert`, `quality_rules.py` étendu, branchement notifications M5, explication IA. Démo = §8.5.

On ne montre (2) rien sans collecte (1) ; on ne débloque baseline (3) et contrat (4) qu'une fois le socle posé ; on n'alerte (5) qu'avec des indicateurs et leurs seuils. À chaque étape : incréments visibles, commits clairs, rétrocompat vérifiée sur un projet Module 5 pré-existant.

---

## 10. Modèle de données (récapitulatif)

- **`data_quality_metrics`** (nouvelle — table fille de `data_quality_snapshots`) : `id`, `snapshot_id` (FK M5), `dataset_id`, `project_id`, `layer`, `indicator`, `target_column` (nullable), `defect_rate`, `score`, `raw` (JSONB), `status`, `computed_at`. Unicité `(snapshot_id, dataset_id, indicator, target_column)`.
- **`data_quality_checks`** (nouvelle — contrat de qualité) : `id`, `project_id`, `dataset_id` (nullable), `layer`, `target_column` (nullable), `check_type`, `parameters` (JSONB), `source`, `status`, `created_at`.
- **`data_quality_baselines`** (nouvelle — une par pipeline) : `id`, `project_id` (**unique**), `assertions` (JSONB : `expected_source_volume`, `conservative_measures`, `required_dimensions`, chaque bloc optionnel), `updated_at`, `updated_by`.
- **`data_quality_snapshots`** (Module 5 — **inchangée structurellement**) : devient le parent des métriques de cohérence.
- **`data_quality_rules`** (Module 5 — **étendue**) : + seuils de couche (`orphan_rate_max`, `join_loss_max_pct`, `validity_min_pct`, `reconciliation_tolerance_pct`, `plausibility_max_pct`) + `layer_weights` (JSONB nullable). Défauts sûrs.
- **`data_quality_alerts`** (Module 5 — **énuméré `type` étendu**) : + `integrity | validity | consistency | reconciliation | plausibility | completeness`. **Aucune table nouvelle.**
- Réutilisés sans changement : `source_relationships` et grain déclaré (M14), `NotificationChannel` (M5), `SemanticAnnotation` (M13), `MedallionProject / Dataset / Run`.

---

## 11. Définition du « terminé » global

À chaque run d'un pipeline, dans le **même balayage post-run** que le Module 5, la plateforme calcule et historise — pour chaque couche bronze/silver/gold — les indicateurs de **qualité intrinsèque** : fidélité d'ingestion, intégrité référentielle réelle, unicité du grain, validité de format, cohérence intra-ligne, réconciliation d'agrégats, plausibilité, complétude métier. L'onglet **Qualité** affiche un **tableau de suivi pipeline × couche** (score composite par couche pour le tri, dépliable sur les indicateurs bruts), à côté de la lecture de dérive du Module 5 — deux temporalités distinctes, jamais confondues. Une **baseline globale par pipeline**, déclarée par l'engineer et amorcée par l'IA, débloque les indicateurs qui exigent une vérité terrain et offre le double chemin « corriger » / « mettre à jour la baseline ». Un **contrat de qualité** proposé par l'IA et validé par l'engineer débloque les checks paramétrés, chaque prédicat passant le validateur AST du Module 14. Les écarts lèvent des **alertes typées** dans la liste unique du Module 5, poussées par ses canaux email/webhook, expliquées par l'IA en aval.

Aucun indicateur n'est calculé par l'IA : la mesure est déterministe (SQL), l'IA reste une **fonction bornée** à trois rôles — proposer les checks, amorcer la baseline, expliquer les défauts. Aucune ligne brute n'a circulé vers le LLM, aucun secret en clair, le `.env` reste le seul point de bascule modèle. La collecte ne fait jamais échouer un run. Un projet qui n'active rien — pas de baseline, pas de check — continue de tourner exactement comme au Module 5, sans régression.

---

## 12. Complémentarité & évolutions (hors périmètre v1)

- **Bandes statistiques adaptatives** : remplacer les seuils fixes de cohérence par des bornes apprises sur l'historique (moyenne mobile ± écarts-types) — à ouvrir seulement avec assez d'historique, comme la v2 annoncée par le Module 5 (sinon fausses alertes qui décrédibilisent).
- **Baseline par dataset/couche** : granularité plus fine que le global — à évaluer si un client démontre le besoin ; coût de saisie supérieur, tenu « au frigo » jusqu'à signal réel.
- **Réutilisation par le DataTrust Agent** : `quality_intrinsic.py`, les `data_quality_metrics` et le contrat deviennent le socle du futur module diagnostic (analyse RAG des défauts, suggestion de tests dbt à partir des checks validés).
- **Dérivation de tests dbt depuis le contrat** : un check `active` (grain unique, plage, non-null conditionnel) peut générer un test dbt matérialisé — cohérent avec le vocabulaire fermé de tests du Module 13.
- **Profiling échantillonné pour très gros volumes** : passage en mode séparé (Option B) si une trace réelle montre que le calcul de cohérence ralentit trop la collecte — mesuré, pas anticipé.
- **Réconciliation multi-sources** : étendre la conservation bout-en-bout à des pipelines fédérant plusieurs sources — même mécanique, coût supérieur, à cadrer.

---

## 13. Décisions d'architecture prises seul (à valider)

- **Table fille `data_quality_metrics` plutôt qu'élargissement de `DataQualitySnapshot`** : le nombre de résultats de cohérence est variable (par colonne, par relation, par check), à l'inverse des 4 signaux fixes du M5. Une table fille garde `DataQualitySnapshot` inchangé (zéro migration structurelle sur le M5) et évite un snapshot à dizaines de colonnes. Coût = une jointure à la lecture, assumé.
- **Score composite calculé à la lecture, non stocké** : évite la dénormalisation et l'incohérence entre poids et résultats. Recalcul depuis `data_quality_metrics` à chaque affichage ; acceptable au volume d'un onglet.
- **Collecte en passage unique (Option A), best-effort indépendant par indicateur** : cohérent avec « on historise ce qu'on mesure déjà » (M5) et avec sa règle « la collecte ne fait jamais échouer un run ». Le passage séparé (B) n'est ouvert que sur trace réelle de lenteur (§12).
- **Baseline globale par pipeline, ancrée par couche implicitement** : une seule déclaration légère par pipeline (unicité sur `project_id`), chaque assertion pointant sa couche sans que l'engineer raisonne couche par couche. La granularité par dataset est repoussée (§12).
- **Baseline déclarée par l'engineer, IA en amorçage seul** : la baseline est une assertion de vérité terrain ; l'inférer par l'IA serait circulaire. L'IA pré-remplit un brouillon effaçable, jamais une valeur imposée. Même pattern que l'annotation sémantique du M13 (amorcer, l'humain tranche, persister).
- **Réutilisation de `DataQualityAlert` (type étendu) plutôt qu'une table d'alertes dédiée** : unification propre de la dérive (M5) et de la cohérence dans une liste unique, distinguable par `type` ; les notifications M5 fonctionnent sans code neuf.
- **Validation des prédicats/motifs IA par `sql_validator.py` (M14)** : tout check exprimé en SQL passe l'AST (SELECT-only, lecture seule, colonnes ∈ lignée) avant persistance. La frontière de sécurité du M14 est réutilisée, pas réinventée.
- **L'IA ne calcule aucun indicateur** : invariant dur. Seuls trois rôles bornés (proposer les checks, amorcer la baseline/les poids, expliquer les défauts), tous en amont ou en aval du calcul déterministe. Cette contrainte prime sur toute demande d'« autonomie » ultérieure.
