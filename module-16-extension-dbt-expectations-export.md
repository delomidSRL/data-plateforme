# Module 16 — Extension : exécution du contrat de qualité via dbt-expectations & export du projet dbt autoportant
 
> Document de spécification à utiliser avec Claude Code, en **extension du Module 16 (Qualité intrinsèque)** — précisément de son **étape 4 (contrat de qualité paramétré, §7)** et de sa piste d'évolution §12 « dérivation de tests dbt depuis le contrat ». Il complète aussi le **Module 5** (onglet Qualité, collecte des tests dbt comme signal de dérive), le **Module 14** (`sql_validator.py`, grain déclaré, `source_relationships`) et le **Module 15** (organisation en dossiers). Construis **strictement dans l'ordre des étapes** (§9), par incréments visibles, une démo par « Définition du terminé ». **Réutilise l'existant, ne recrée rien** : le contrat de qualité (`DataQualityCheck`) reste la source de vérité unique ; cette extension ne fait qu'ajouter un **second backend d'exécution** (test dbt matérialisé) et une **fonction d'export**. **Zéro régression** : un check qui n'active pas la matérialisation continue de se comporter exactement comme au M16 (métrique post-run observationnelle). Pose une question si un choix d'architecture est ambigu plutôt que de deviner.
 
---
 
## 0. Vision & rattachement
 
Le M16 mesure la qualité intrinsèque en **SQL déterministe côté control plane**, post-run, en lecture seule, best-effort qui **ne fait jamais échouer un run**, résultat dans `data_quality_metrics`. C'est un chemin d'**observation** : le check constate après coup, il n'empêche rien.
 
Cette extension ajoute un **second chemin, orthogonal et opt-in : la prévention**. Un check du contrat, quand sa famille le permet, peut être **matérialisé en test dbt** dans le projet dbt du tenant. Il s'exécute alors **au build** (`dbt build`/`dbt test`), dans le run, et — selon sa sévérité — peut le **bloquer** avant qu'une donnée viciée ne se propage vers silver/gold.
 
Ce n'est pas un module parallèle : c'est la promotion de l'évolution annoncée par le M16 §12. La surface graphique existe déjà (écran « Contrôles »), la table de contrat existe déjà (`DataQualityCheck`). On ajoute trois choses :
 
1. Un **catalogue versionné en code** qui associe chaque `check_type` M16 à sa forme dbt (macro dbt-expectations, test natif dbt, ou test singulier compilé) — exactement le rôle que joue `chart_catalog.json` pour les charts Superset : le savoir « quelle forme, quels arguments » vit dans du **template versionné, jamais généré par l'IA**.
2. Un **renderer déterministe** qui sérialise les checks `active` du contrat vers les fichiers du projet dbt (jumeau conceptuel de `gold_builder.py`). L'IA propose (rôle 1 borné du M16), le renderer génère, l'humain a approuvé — le triptyque intact.
3. Une **fonction d'export** produisant un projet dbt **autoportant et runnable hors plateforme** (tests compris). Argument de souveraineté direct : le tenant repart avec un artefact standard, **zéro lock-in**.
**Parti pris de sévérité (décision validée avec Moatez).** La matérialisation est **opt-in par check**, avec une sévérité `warn` par **défaut sûr** — `warn` ne bloque jamais le build, ce qui **préserve l'invariant M16 « la collecte ne fait jamais échouer un run »**. La prévention (`error`, qui bloque) est un **choix explicite de l'engineer, check par check**, jamais un comportement imposé.
 
**Parti pris de non-duplication de sens.** Le contrat reste **une seule déclaration**. Il alimente toujours le chemin d'observation (métrique post-run M16 → matrice + alertes), inchangé. La matérialisation dbt est un **ajout** sur ce même check, pas une seconde déclaration. Un check n'est jamais saisi deux fois.
 
**Parti pris d'export = sérialisation, pas génération.** L'export ne « fabrique » rien de neuf : il sérialise l'état déjà produit par le renderer déterministe (+ les tests structurels natifs + les tests singuliers métier compilés). **Aucune IA dans l'export.** Le bundle ne contient que de la **config** (noms de colonnes, motifs regex, bornes, ensembles, prédicats, valeurs de baseline) — **jamais une ligne de données**.
 
**Prérequis** : **M16 terminé jusqu'à l'étape 4 incluse** (contrat `DataQualityCheck`, `quality_contract.py`, écran « Contrôles ») — obligatoire. **M14** (`sql_validator.py`, grain déclaré, `source_relationships`). **M5** (collecte des tests dbt comme signal, onglet Qualité). **M15** (dossiers de projet, pour la portée de l'export). Point d'infrastructure à confirmer (§11) : la nature du projet dbt sur disque par tenant.
 
---
 
## 1. Stack technique (rappel & ajout)
 
**Une seule dépendance nouvelle, et elle est dbt-native, pas un runtime.**
 
- **`dbt-expectations`** (paquet dbt de `metaplane/dbt-expectations`, ex-`calogica`) + sa dépendance `dbt-utils`, déclarés dans le **`packages.yml`** du projet dbt du tenant, **version épinglée** (pin exact, jamais « latest » — reproductibilité de déploiement multi-tenant). Récupérés par `dbt deps`. **Aucun conteneur, aucun runtime Python nouveau** dans le control plane : ce sont des macros SQL/Jinja exécutées par ta chaîne dbt existante, strictement dans ton périmètre déterministe.
- **Renderer** : `services/dbt_test_renderer.py` (nouveau) — Python/Jinja2 déjà présents, écrit des fichiers YAML/SQL dans l'arborescence du projet dbt.
- **Validation** : `services/sql_validator.py` (M14, `sqlglot`) — déjà consommé par le M16 §7 pour les prédicats ; réutilisé tel quel pour les tests singuliers compilés.
- **Export** : `zipfile`/`tarfile` (stdlib) — sérialisation d'un répertoire, aucune dépendance.
- **Migrations Alembic** : deux colonnes ajoutées à `DataQualityCheck` (nullable, défauts sûrs). Aucune table nouvelle obligatoire (une table de journal d'export est optionnelle, §7).
**Compatibilité vérifiée** : dbt-expectations est déclaré compatible avec les versions récentes de dbt-core (1.9 → 1.12) et `dbt-postgres`, y compris le moteur Fusion. À figer et valider une fois sur ton Postgres avant câblage (cf. §9 étape 1, DoD).
 
---
 
## 2. Conventions transverses (héritées M5/13/14/16)
 
Toutes les conventions du M16 §2 s'appliquent **sans exception** : best-effort jamais bloquant côté observation, zéro credential en dur, hygiène LLM (schémas + stats agrégées, **jamais de lignes brutes**), sortie IA fermée (Pydantic v2 + `sql_validator`), JSON-mode explicite (`.env` seul point de bascule modèle), idempotence, propriété M9, thème (sidebar sombre / contenu clair, tokens `--bg #F5F7F9` etc., **Space Grotesk** titres, **Inter** UI, **JetBrains Mono** pour valeurs/colonnes/SQL/YAML), accessibilité.
 
Deux ajouts propres à cette extension :
 
- **Idempotence du rendu** : re-rendre un contrat inchangé ne modifie pas les fichiers dbt (comparaison de contenu avant écriture ; pas de churn Git chez le tenant). Chaque test porte un identifiant stable dérivé de `DataQualityCheck.id` (ex. `name:` explicite) pour un diff lisible.
- **Réversibilité** : un check passé `dismissed` retire son test du projet dbt au rendu suivant. Le renderer est **autoritatif** sur les fichiers qu'il gère et **ne touche jamais** aux fichiers hors de sa zone (modèles, sources écrits ailleurs).
---
 
## 3. Catalogue d'expectations versionné (`expectation_catalog`)
 
Artefact de **code versionné** (jumeau de `chart_catalog.json` / `catalog_contract.py`). Il mappe chaque `check_type` du M16 — et la forme de ses `parameters` — vers sa forme dbt. **Le savoir vit ici, jamais dans une sortie LLM.**
 
Trois **tiers d'exécution**, selon la famille :
 
**Tier A — générique dbt-expectations** (le cœur de l'apport) :
 
| M16 `check_type` | `parameters` | Forme dbt |
|---|---|---|
| `format_validity` | `{ pattern }` | `dbt_expectations.expect_column_values_to_match_regex` |
| `plausibility` (bornes) | `{ min, max }` | `dbt_expectations.expect_column_values_to_be_between` |
| `type_conformity` (ensemble fermé) | `{ accepted_values }` | `dbt_expectations.expect_column_values_to_be_in_set` |
| *(cardinalité / volume)* | `{ min_rows, max_rows }` | `dbt_expectations.expect_table_row_count_to_be_between` |
| *(longueur)* | `{ min_len, max_len }` | `dbt_expectations.expect_column_value_lengths_to_be_between` |
 
**Tier B — test natif dbt** (pas besoin de dbt-expectations) :
 
| Source M16 | Forme dbt |
|---|---|
| Intégrité référentielle (`source_relationships`, M14) | test natif `relationships` |
| Unicité du grain (grain déclaré, M14) | `unique` / `dbt_utils.unique_combination_of_columns` |
| Non-null structurel | test natif `not_null` |
 
**Tier C — test singulier compilé** (familles métier, hors périmètre dbt-expectations) :
 
| M16 `check_type` | Forme dbt |
|---|---|
| `intra_row_consistency` (prédicat) | test singulier `.sql` : `SELECT * FROM {{ ref(...) }} WHERE NOT (<prédicat>)` — doit renvoyer 0 ligne |
| `conditional_completeness` (condition ⇒ cible non null) | test singulier `.sql` généré par le compilateur (prédicat validé `sql_validator`) |
| Réconciliation d'agrégat / conservation (⟨baseline⟩) | test singulier `.sql` avec la **valeur de baseline déclarée inlinée** + tolérance |
 
**Contrat du catalogue** : chaque entrée déclare (a) le `check_type` source, (b) le schéma de `parameters` attendu, (c) le template dbt (macro + args, ou squelette de test singulier), (d) le **tier**, (e) les dialectes supportés (certaines expectations statistiques s'appuient sur des macros d'adaptateur — **restreindre au sous-ensemble validé sur Postgres**, cf. §9 étape 1). Une entrée absente ⇒ le check reste **observation seule** (comportement M16), jamais matérialisé — repli propre.
 
---
 
## 4. Renderer déterministe (contrat → projet dbt)
 
`services/dbt_test_renderer.py`. Pour un projet, lit les `DataQualityCheck` `active` **flaggés pour matérialisation** (§5) et émet leur forme dbt dans l'arborescence du projet dbt du tenant :
 
- **Tier A & B** → propriétés `data_tests:` sous la colonne/le modèle concerné dans le **schema YAML** du modèle (`schema.yml` / `_models.yml`), avec `severity:` (§5) et un `name:` stable dérivé de `DataQualityCheck.id`.
- **Tier C** → un fichier `.sql` dans `tests/` (test singulier), le prédicat/condition ayant **déjà passé `sql_validator.py`** au moment de la validation du contrat (M16 §7.3) — le renderer **ne régénère ni ne re-valide aucun SQL**, il place ce qui a été approuvé.
- **`packages.yml`** : garantit la présence de `dbt-expectations`/`dbt-utils` épinglés dès qu'au moins un check Tier A est matérialisé.
Propriétés : **idempotent** (§2), **autoritatif** sur sa zone uniquement, **réversible** (`dismissed` ⇒ retrait). Le rendu est déclenché (a) à la validation/activation/désactivation d'un check, (b) à la demande d'export (rendu à jour garanti avant sérialisation). **Aucune IA. Aucune écriture warehouse.**
 
---
 
## 5. Sévérité par check & double chemin d'exécution
 
**Deux colonnes ajoutées à `DataQualityCheck`** (Alembic, nullable, défauts sûrs) :
 
- `materialize_as_dbt_test` (bool, défaut `false`) — le check est-il matérialisé en test dbt dans le projet live ?
- `dbt_test_severity` (`warn | error`, défaut `warn`) — sévérité du test matérialisé.
**Deux chemins, sur une seule déclaration :**
 
| | Observation (M16, toujours actif) | Prévention (opt-in) |
|---|---|---|
| Quand | Post-run, balayage control plane | Au build, dans le run dbt |
| Effet | Constate → `data_quality_metrics` → matrice + alerte typée | `warn` : signale sans bloquer · `error` : **bloque le build** |
| Collecte | `quality_intrinsic.py` (M16) | Résultats de test dbt → signal « tests dbt » du **M5** |
| Bloque un run ? | **Jamais** | Seulement si `error`, par choix explicite |
 
**Réconciliation des deux chemins dans le tableau de suivi (M16 étape 2).** Un check matérialisé produit *deux* signaux (métrique post-run + résultat de test dbt). Règle d'affichage : **la métrique M16 reste la valeur de référence** de la matrice pipeline × couche (elle porte `defect_rate` + `raw`, plus riche qu'un pass/fail). Le résultat du test dbt est rendu comme **badge d'enforcement** sur la cellule (`prévenu au build` / `bloquant`), pas comme une seconde ligne. On n'affiche jamais deux nombres concurrents pour le même check.
 
**Écran « Contrôles » (M16 §7.5), étendu.** Sur chaque check des familles supportées (Tier A/B/C), un contrôle : `Observer seulement` (défaut) · `Prévenir au build (warn)` · `Bloquer le build (error)`. Familles non supportées : contrôle grisé + info-bulle « observation seule ». La forme dbt cible (macro / test natif / singulier) est affichée en **JetBrains Mono** sous le check, en lecture — l'engineer voit exactement ce qui sera écrit dans son projet dbt.
 
---
 
## 6. Export du projet dbt autoportant
 
Fonction d'export produisant un **projet dbt standard, runnable hors plateforme**, tests compris.
 
**Contenu du bundle (auto-portant — sinon inutile) :**
 
- `dbt_project.yml` du projet.
- `packages.yml` avec `dbt-expectations`/`dbt-utils` **épinglés**.
- Les **modèles** medallion (`.sql`) et leurs **sources** (voir dépendance §11).
- Les **schema YAML** avec **tous les tests** : Tier A (dbt-expectations), Tier B (natifs), en `severity: warn` par défaut à l'export même pour les checks non enforced en live — le client repart avec **l'intégralité du contrat validé exprimé en tests**, rien n'est perdu.
- Les **tests singuliers** `.sql` (Tier C : cohérence intra-ligne, complétude conditionnelle, réconciliation — cette dernière avec la **valeur de baseline déclarée inlinée**).
- Un `README.md` généré : `dbt deps && dbt build` (ou `dbt test`), profil Postgres attendu, inventaire des tests par couche.
**Portée** : par **projet medallion** (aligné M15). Option de filtrer par couche.
 
**Propriétés** :
- **Déterministe** : `dbt_test_renderer` est rejoué pour garantir un projet à jour, puis l'arborescence est sérialisée en archive. Aucune IA.
- **Souveraineté** : le bundle ne contient que de la **config/métadonnée** — noms de colonnes, motifs, bornes, ensembles, prédicats, valeurs de baseline. **Jamais de lignes de données.** Par tenant, aucune fuite inter-tenant (l'export ne lit que le projet du tenant, gouverné par la propriété M9).
- **Portabilité prouvée** : le bundle doit passer `dbt deps` puis `dbt parse`/`dbt test` sur un Postgres vierge — c'est la DoD de l'étape (§9).
**Endpoint** : `GET /{pid}/quality/export/dbt` → archive `.zip` (streaming). Écriture/lecture gouvernées par la propriété (M9) ; 404 si non autorisé. Journal d'export optionnel (`who`, `when`, `checksum`) pour l'auditabilité — utile en contexte public/santé.
 
**Frontend** : bouton **« Exporter le projet dbt »** dans l'onglet Qualité (ou l'en-tête projet), avec un aperçu de l'inventaire (N tests par couche, familles couvertes) avant téléchargement.
 
---
 
## 7. Modèle de données (deltas uniquement)
 
- **`DataQualityCheck` (M16 — étendue)** : `+ materialize_as_dbt_test` (bool, défaut `false`) ; `+ dbt_test_severity` (enum `warn | error`, défaut `warn`). Défauts sûrs ⇒ zéro régression : un contrat M16 existant est intégralement « observation seule » après migration.
- **`DbtExportLog` (nouvelle — optionnelle)** : `id`, `project_id` (FK), `exported_by`, `exported_at`, `checksum`, `test_count` (JSONB par couche). Pour l'auditabilité ; non requise pour la fonction.
- **Aucune autre table.** `data_quality_metrics`, `data_quality_checks`, `data_quality_baselines`, `DataQualityAlert`, `DataQualityRule` : inchangés. Les résultats de tests dbt matérialisés transitent par le **signal « tests dbt » du M5**, pas par une table nouvelle.
- **Artefact code (hors base)** : `expectation_catalog` (§3), versionné avec le code, jamais en base.
---
 
## 8. Sécurité & souveraineté
 
- **Aucune ligne de données ne quitte le périmètre** : ni vers le LLM (hygiène M16 §2), ni dans l'export (config seule).
- **Frontière de sécurité SQL réutilisée** : tout prédicat/condition matérialisé en Tier C a franchi `sql_validator.py` (M14) à la validation du contrat — SELECT-only, lecture seule, colonnes ∈ lignée. Le renderer place, il ne fabrique pas de SQL neuf.
- **Isolation tenant** : export par tenant, gouverné par la propriété (M9). Journal d'export optionnel pour la traçabilité — pertinent pour tes références public/santé.
- **`.env` seul point de bascule modèle**, inchangé. Aucun secret nouveau.
- **Version épinglée chez tous les tenants** : `packages.yml` fige dbt-expectations ⇒ un `dbt deps` chez un client ne tire jamais une version dérivante.
---
 
## 9. Roadmap de construction
 
Construire **strictement dans cet ordre** — chaque étape a un incrément visible et une démo.
 
1. **Étape 1 — Socle dbt-expectations & catalogue.** Épingler dbt-expectations/dbt-utils dans `packages.yml`, `dbt deps`, **valider sur ton Postgres** le sous-ensemble d'expectations Tier A réellement fonctionnel (regex, between, in_set, row_count, value_lengths) ; écrire `expectation_catalog` (§3) restreint à ce sous-ensemble validé. *DoD* : un test dbt-expectations écrit à la main tourne vert sur un modèle du tenant ; le catalogue mappe chaque `check_type` M16 supporté à sa forme, avec dialectes déclarés.
2. **Étape 2 — Renderer déterministe.** `services/dbt_test_renderer.py` (Tier A/B/C), idempotent, autoritatif sur sa zone, réversible. *DoD* : activer un check `format_validity` écrit la propriété `data_tests:` correcte dans le schema YAML ; le désactiver la retire ; re-rendre un contrat inchangé ne modifie aucun fichier.
3. **Étape 3 — Sévérité par check & double chemin.** Colonnes `materialize_as_dbt_test` / `dbt_test_severity` (Alembic, défauts sûrs) ; contrôle tri-état dans l'écran « Contrôles » ; badge d'enforcement dans la matrice (M16 étape 2) sans doubler les nombres. *DoD* : un check en `error` fait échouer un `dbt build` sur donnée viciée ; le même en `warn` signale sans bloquer ; la matrice montre la métrique M16 comme référence + le badge d'enforcement ; un projet M16 pré-existant reste 100 % « observation seule », zéro régression.
4. **Étape 4 — Export autoportant.** `dbt_test_renderer` rejoué + sérialisation ; `GET /{pid}/quality/export/dbt` ; bouton + aperçu d'inventaire ; `README` généré ; journal optionnel. *DoD* : le `.zip` exporté passe `dbt deps` puis `dbt test` sur un **Postgres vierge hors plateforme** ; le bundle ne contient **aucune ligne de données** ; l'export est gouverné par la propriété (404 sinon).
---
 
## 10. Hors périmètre (v1 de l'extension)
 
- **Expectations statistiques** (distributions, quantiles, z-score dbt-expectations) : dépendantes de macros d'adaptateur, non validées sur Postgres en v1 — à ouvrir sur besoin mesuré.
- **Import inverse** (relire un projet dbt édité à la main pour reconstruire le contrat) : l'export est unidirectionnel en v1.
- **Matérialisation des tests métier gold en dbt sans baseline déclarée** : un check ⟨baseline⟩ non déclaré reste observation seule — pas de test singulier sans valeur de vérité terrain.
- **Génération de tests par l'IA** : exclue par construction (le catalogue est versionné en code). L'IA propose des *checks* (M16 §7), jamais leur forme dbt.
- **Réutilisation par le DataTrust Agent** : le contrat matérialisé + l'export deviennent une brique du futur module diagnostic (cohérent avec M16 §12).
---
 
## 11. Décisions prises seul (à valider)
 
- **Sévérité opt-in par check, `warn` par défaut** (validé en conversation) : préserve l'invariant M16 « ne bloque jamais un run » comme défaut sûr ; `error` = prévention explicite, check par check. La métrique M16 reste la référence de la matrice ; le test dbt ajoute un badge d'enforcement, pas un second nombre.
- **Une seule déclaration (contrat M16), deux chemins d'exécution** : pas de seconde saisie. La matérialisation dbt est un attribut du `DataQualityCheck`, pas une entité neuve.
- **Le savoir dbt vit dans `expectation_catalog` versionné, jamais dans l'IA** : même principe que `chart_catalog.json`. Le renderer est déterministe (jumeau `gold_builder.py`).
- **Export = sérialisation déterministe, config seule, jamais de données** : bundle autoportant (`packages.yml` épinglé + modèles + schema YAML + tests singuliers) validé par un `dbt test` sur Postgres vierge.
- **⚠️ Dépendance d'infrastructure à confirmer — la plus structurante :** cette spec suppose que la plateforme maintient, par tenant, un **projet dbt canonique sur disque** (modèles en `.sql`, sources en YAML) dans lequel le renderer injecte les tests et que l'export sérialise. Deux cas :
  - **(A)** un tel projet dbt runnable existe déjà (probable, puisque les tests dbt sont déjà un signal du M5, ce qui implique une chaîne dbt en place) → l'extension injecte les tests + exporte, périmètre tel que spécifié ;
  - **(B)** les transformations sont matérialisées autrement (SQL exécuté hors modèles dbt) → l'export doit **en plus** reconstruire les fichiers modèles dbt, ce qui élargit l'étape 4.
  À trancher **avant l'étape 2** : c'est ce qui décide de l'ampleur du renderer et de l'export. Apporte la structure réelle du projet dbt d'un tenant (arborescence sur disque) et j'ajuste la spec en conséquence.
 