# Module 18 — Raffinage silver déterministe multi-étapes, piloté par contrat & registre de flags DQ (bronze → silver-ready)

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT », **du Module 6 + son extension payload/structuration** (dont il généralise le principe « texte d'abord → cast gardé → quarantaine »), **du Module 14** (dont il réutilise `sql_validator.py`) et **du Module 16** (dont il hérite l'invariant qualité et la fidélité bronze). Construis **strictement dans l'ordre des étapes** (§12), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** : un import déjà chargé en bronze, un silver M13/M14 déjà généré, un contrat M6 déjà rendu — tous restent rejouables à l'identique.
>
> **État à l'entrée de ce module** : le framework du data engineer est intégré partiellement. Les **étapes 01 (unpacked)** et **02 (typed)** ont déjà été implémentées par Claude Code à partir du code de référence (fichiers `01_unpacked_bm_organisation.sql`, `02_typed_bm_organisation.sql`). L'import écrit **directement dans la bronze** (`brz_bm_organisation`, payload JSONB) sans passer par un DAG Airflow dédié — c'est acquis. **Ce module spécifie le reste** : les étapes **03 (standardized)**, **04 (annotated)**, **05 (validated + quarantine)**, la **bibliothèque de macros** qu'elles consomment, le **seed `dq_flag_registry`**, et surtout la **généralisation** du pattern à toute table au-delà de `bm_organisation`.

---

## 0. Vision & ordre de dépendance

Le M6-extension a posé, pour un fichier importé en payload, une chaîne déterministe **texte d'abord → cast gardé → quarantaine récupérable**, comme un **compilateur** (au même titre que `gold_builder`), jamais du SQL IA libre. Le framework du data engineer **généralise et approfondit exactement ce principe** pour une source structurée connue (ici la table `organisation` du module métier « BM »), en le découpant en **une chaîne de modèles dbt numérotés**, chacun avec **une seule responsabilité**, et en ajoutant deux briques que le M6-ext n'avait pas :

1. une **étape de standardisation** (normalisation/canonicalisation métier des valeurs, dérivation de champs) ;
2. une **étape d'annotation qualité non destructive** — chaque ligne est **qualifiée** par un tableau de flags **sans jamais être filtrée** — suivie d'un **aiguillage** `validated`/`quarantine` piloté par un **registre de flags** (un seed dbt), pas par du code en dur.

**Parti pris central : le silver de raffinage est un compilateur déterministe, pas de l'IA.** Ce module ne recouvre pas le silver **génératif** du M13/M14 (SQL libre produit par le LLM pour les jointures/agrégations métier, avec gate humain et validateur AST). Il traite le problème **orthogonal et amont** : à partir d'une **bronze fidèle** (payload JSONB), produire une table **typée, normalisée, qualifiée et aiguillée** — par champ, par règle nommée, sans un seul appel LLM à l'exécution. Une valeur fautive **ne fait jamais échouer le build** : elle est **flaguée** (annotée) puis, si le flag est bloquant, la **ligne** part en quarantaine ; les autres passent. C'est la **table de rejet à traçabilité ligne-à-ligne** de la roadmap produit, matérialisée à l'échelle d'une source entière.

**Parti pris de séparation stricte des responsabilités (une étape = une question).** La force du framework est que chaque modèle répond à **exactement une** question, et jamais à celle du voisin :

| Étape | Modèle | Question unique | Détruit / filtre ? |
|---|---|---|---|
| 01 | `01_unpacked_<table>` | « quelle est la valeur texte propre de ce champ ? » (extraction + hygiène) | non |
| 02 | `02_typed_<table>` | « cette valeur ressemble-t-elle au type attendu ? » (cast défensif) | non (valeur invalide → `NULL` + tag `cast_issue`) |
| 03 | `03_standardized_<table>` | « quelle est la forme canonique/dérivée de ce champ ? » (normalisation métier) | non |
| 04 | `04_annotated_<table>` | « quels problèmes cette ligne porte-t-elle ? » (flags DQ, **tous**, sans trancher) | non |
| 05 | `05_validated_<table>` / `05_quarantine_<table>` | « cette ligne est-elle propre ou fautive ? » (aiguillage via registre) | **aiguille**, ne détruit pas : `validated ∪ quarantine = annotated`, exactement |

**Parti pris d'aiguillage délégué à la donnée, jamais au code.** L'étape 04 n'a **aucune autorité** sur ce qui est bloquant : elle empile **tous** les flags (informatifs *et* bloquants) dans un même tableau `data_quality_flags`. La décision « bloquant ou non » vit **exclusivement** dans le seed `dq_flag_registry` (§8). Changer une règle de routage = éditer une ligne de CSV + `dbt seed`, jamais toucher au SQL. Corollaire : un flag qui n'est **pas** déclaré `informative` dans le registre est **bloquant par construction** (défaut sûr), tout comme les tags de cast (`FIELD:absent` / `FIELD:invalid`, reconnus au motif `%:%`).

**Parti pris de valeurs réelles en colonnes, diagnostics dans les flags.** Une colonne ne porte **jamais** un marqueur-chaîne déguisé en valeur. `is_sme` contient un booléen ou `NULL`, `vat_country_prefix` un code à 2 lettres ou `NULL` — le diagnostic (« c'est un proxy », « pas de préfixe trouvé ») vit **uniquement** dans `data_quality_flags`. Cette discipline garde le silver métier (M13/M14) et le gold consommables sans avoir à re-parser des colonnes.

**Parti pris de généricité maximale, spécificité minimale et localisée.** Sur les 6 modèles, **4 sont entièrement génériques** (01, 02, 05-validated, 05-quarantine) : ils ne connaissent aucune table en particulier, ils sont pilotés par un **var de contrat de champs** + la **bibliothèque de macros** + le **registre**. Seuls **03 (standardisation)** et la **liste de flags de 04 (annotation)** sont **spécifiques à la table**, parce qu'ils encodent les **règles de nommage/métier** de la source (les `ORG-NR-xxx` du data engineer). C'est là — et là seulement — que l'onboarding d'une nouvelle table demande de l'écriture. §9 décrit ce découpage et comment l'outiller.

**Parti pris de non-destruction & réconciliation prouvable.** À aucun moment une ligne n'est perdue : 01→04 conservent le cardinal exact des lignes bronze ; 05 partitionne. Un test dbt de réconciliation (`validated + quarantine = annotated`, disjoints) est un livrable, pas une option (§7.4).

**Prérequis** :
- **Bronze fidèle en place** : la source dbt `bronze.brz_<table>` existe (payload JSONB + colonnes d'audit `load_id, source_module, source_table, source_pk, loaded_at, source_file, row_number`), alimentée par l'import direct (acquis).
- **Étapes 01 & 02 déjà livrées** pour au moins une table (`bm_organisation`), avec leurs macros (`clean_string`, `safe_cast`, `cast_pattern`, `cast_issue`, `lacks_tz`) et le var de contrat `<table>_fields`.
- **dbt-postgres** opérationnel dans le projet médaillon (M3), **`sql_validator.py`** (M14) pour valider toute expression rendue, **M16** pour l'invariant qualité et la surface de quarantaine (réutilisée, cf. §10).

---

## 1. Stack technique (rappel & ajout)

**Aucune dépendance nouvelle.** Tout est du dbt-postgres + Jinja + un seed CSV.

- **dbt-postgres** : les 6 modèles sont des modèles dbt ordinaires (`{{ config(materialized=...) }}`), reliés par `{{ ref() }}` et `{{ source() }}`. Matérialisations reprises du code de référence : **01/02/03/04 = `table`**, **05-validated/05-quarantine = `view`** (dérivés bon marché d'`annotated`, recalculés à la lecture).
- **Macros Jinja** : une bibliothèque `macros/` partagée entre toutes les tables (§5.3, §6.3) — c'est le cœur réutilisable.
- **Seed dbt** : `seeds/dq_flag_registry.csv` (§8) — la table de routage, versionnée dans le repo, chargée par `dbt seed`.
- **Var de contrat** : `<table>_fields` dans `dbt_project.yml` (exemple fourni pour `bm_organisation` — 62 champs `{name, type, NOT_NULL}`).
- **Contrat dbt (optionnel mais recommandé)** : `contracts/brz_<table>.yml` déclarant les colonnes attendues du payload (référencé par la docstring d'01).
- **`sql_validator.py` (M14)** : toute expression de cast/normalisation **générée** (pas les macros figées, mais tout ce qui serait produit par un futur amorçage IA §9.3) passe le validateur AST avant d'être rendue. Les macros écrites à la main par le data engineer sont hors de cette boucle (revue humaine standard).

---

## 2. Conventions transverses (héritées M6-ext / M14 / M16)

- **Fidélité bronze intangible** : rien n'est nettoyé dans la bronze. `payload` JSONB est l'audit trail. Aucune colonne `*_raw` n'est réintroduite en silver (ORG-NR-000) : si un diagnostic a besoin de la valeur pré-cast, il se calcule **là où elle existe encore** (cf. `tz_assumed` en 02, §4.2).
- **La quarantaine ne fait jamais échouer un run** (invariant M16) : une quarantaine non vide est un **signal**, pas une erreur. Le silver métier (M13/M14) et le gold s'alimentent par défaut de `05_validated_<table>`. Bloquer au-delà d'un seuil est **opt-in** (cohérent avec le défaut « Observer seulement » du M16).
- **Déterminisme pur & idempotence** : `sortie = f(payload × contrat × macros × registre)`. Rejouer un `dbt run` sur une bronze inchangée produit un résultat identique bit à bit. **Aucun LLM à l'exécution.**
- **Aiguillage piloté par la donnée** : la logique bloquant/informatif n'est **jamais** en dur dans un modèle — elle est dans `dq_flag_registry`.
- **Lignée & propriété** : les 6 modèles apparaissent dans le canvas de lignée médaillon (M10) comme des nœuds silver rattachés au dataset ; l'écriture reste gouvernée par la propriété projet (M9). Accès non autorisé → **404, pas 403**.
- **Erreurs lisibles** : un cast raté ne lève jamais d'exception (safe-cast → `NULL` + tag) ; un `dbt run` ne casse que sur une vraie erreur de compilation (colonne absente du contrat, macro inexistante). Messages explicites, jamais de stack trace remontée à l'UI.
- **Thème & vocabulaire** : conventions projet inchangées (médaillon, partis pris, définition du terminé, `dp_`-prefix pour les objets gérés par la plateforme si un objet applicatif est créé — ici quasi aucun, tout est dbt).

---

## 3. Vue d'ensemble : la chaîne 6 étapes

```
                       IMPORT DIRECT (M6, acquis — pas d'Airflow)
                                     │
                                     ▼
              bronze.brz_<table>  (payload JSONB + audit)         ← source() dbt, fidèle
                                     │
         ┌───────────────────────── 01 ─────────────────────────┐
         │ 01_unpacked_<table>  (table)                          │  GÉNÉRIQUE
         │  payload->>'KEY' + clean_string, pour chaque champ    │  (var + macro)
         └───────────────────────────────────────────────────────┘
                                     │
         ┌───────────────────────── 02 ─────────────────────────┐
         │ 02_typed_<table>  (table)                             │  GÉNÉRIQUE
         │  safe_cast par type ; text passe brut ;               │  (var + macros)
         │  → cast_issues[] (FIELD:absent|FIELD:invalid)         │
         │  + tz_assumed (diagnostic cross-champ, calc. ICI)     │
         └───────────────────────────────────────────────────────┘
                                     │
         ┌───────────────────────── 03 ─────────────────────────┐
         │ 03_standardized_<table>  (table)                      │  SPÉCIFIQUE TABLE
         │  normalisation en place (12 champs) +                 │  (règles ORG-NR)
         │  dérivations nouvelles (legal_name_normalized, vat_*, │
         │  is_sme, tz_assumed passthrough)                      │
         └───────────────────────────────────────────────────────┘
                                     │
         ┌───────────────────────── 04 ─────────────────────────┐
         │ 04_annotated_<table>  (table)                         │  SPÉCIFIQUE (liste)
         │  data_quality_flags[] = cast_issues || tous les flags │  sur macros
         │  métier (informatifs ET bloquants, sans trancher)     │  GÉNÉRIQUES
         └───────────────────────────────────────────────────────┘
                                     │
                    ┌────────────────┴────────────────┐
                    ▼                                  ▼
   05_validated_<table> (view)          05_quarantine_<table> (view)   GÉNÉRIQUES
   tous les flags ∈ registre            au moins un flag bloquant       (registre)
   'informative' (ou aucun flag)        (motif '%:%' OU ∉ informative)
                    │                                  │
                    ▼                                  ▼
     ALIMENTE le silver métier         SURFACE quarantaine (M6-ext / M16 UI)
     (M13/M14, gold, Superset)         inspection + boucle de correction
```

**Le contrat qui lie les étapes** (invariants qu'aucun modèle ne doit casser) :
1. Chaque étape 01→04 **conserve toutes les colonnes d'audit** et **tous les champs** du contrat, plus les colonnes qu'elle ajoute. Le cardinal des lignes est constant.
2. `cast_issues` (créé en 02) est **immuable** en aval ; 04 le **préfixe** à `data_quality_flags`, il ne le remplace pas.
3. Une valeur invalide n'est **jamais** détruite : 02 la met à `NULL` **et** émet un tag ; 03/04 ne suppriment jamais une valeur pour cause d'invalidité (03 normalise la forme, 04 flague — cf. `dq_invalid_email` qui, à dessein, **ne nulle pas** l'email contrairement à la lettre de la règle, pour rester cohérent avec toute la pipeline).
4. `05_validated ∪ 05_quarantine = 04_annotated`, disjoints — testé (§7.4).

---

## 4. Contrat des étapes déjà livrées (01 & 02) — à figer avant de continuer

> Ces deux étapes existent déjà (Claude Code, à partir du code de référence). Cette section **fige leur contrat** parce que 03/04/05 en dépendent. Ne pas les modifier ; les documenter comme socle.

### 4.1 `01_unpacked_<table>` — extraction + hygiène (générique)
- Lit `{{ source('bronze', 'brz_<table>') }}`.
- Pour **chaque** champ du var `{{ var('<table>_fields') }}` : `{{ clean_string("payload->>'" ~ f.name ~ "'") }} as {{ f.name.lower() }}`. **Aucun** cast, **aucune** variation par champ (même traitement pour tous — un simple `for`). L'alias est toujours le `lower()` de la clé payload.
- Passe les 7 colonnes d'audit telles quelles.
- **Macro consommée** : `clean_string(expr)` — trim, collapse des espaces internes, chaîne vide → `NULL` (ORG-NR-010/011/012). C'est de l'hygiène générique, pas une règle métier.

### 4.2 `02_typed_<table>` — cast défensif uniquement (générique)
- Lit `01_unpacked_<table>`. Pour chaque champ : `{{ safe_cast(f.type, col) }} as {{ col }}`. Un texte qui ne matche pas la forme du type → `NULL` (jamais de crash).
- **Les champs `text` passent totalement bruts** ici — leur normalisation métier est le travail de 03, pas de 02.
- Émet `cast_issues` : `array_remove(array[ ... cast_issue(...) pour chaque champ non-text ... ], null)` — un tag `'FIELD:absent'` (requis et `NULL`) ou `'FIELD:invalid'` (présent mais non castable) par champ non-text qui n'a pas survécu.
- **Exception délibérée `tz_assumed`** (ORG-NR-092) : diagnostic cross-champ « au moins une des 4 dates/timestamps n'avait pas de fuseau ». Il **doit** être calculé ici parce qu'il a besoin du **texte pré-cast** (`lacks_tz`, lecture des colonnes d'unpacked) qui n'existe plus une fois le cast fait. 03 ne verra jamais que la sortie de 02 : il ne peut structurellement pas le recalculer sans re-joindre unpacked ou réintroduire des `*_raw` (interdit par ORG-NR-000). Kept here = moindre complexité.
- **Macros consommées** : `safe_cast(type, col)`, `cast_pattern(type)`, `cast_issue(col, FIELD, pattern, required)`, `lacks_tz(col)`.

**Note d'implémentation figée** : `is_sme` n'est **pas** casté en 02 (ce n'est pas un cast d'un texte brut, c'est un **alias métier** de `has_nr_empl_lt_250` — ORG-NR-046). Il naît en 03.

---

## 5. Étape 03 — Standardisation (normalisation & dérivation) — **À CONSTRUIRE**

### 5.1 Objectif (la seule question de 03)
« Quelle est la **forme canonique** de ce champ, et quels **faits dérivés** en découlent ? » — **rien** sur la validité (c'est 04), **rien** sur le type (c'est 02). Aucune ligne filtrée, aucune valeur détruite : on **réécrit** la forme.

### 5.2 Structure du modèle
`{{ config(materialized='table') }}`, lit `02_typed_<table>`. Postgres n'a pas de « `select *` sauf cette colonne » : **toutes** les colonnes sont listées explicitement — les N champs normalisés *en place* (même nom, valeur canonique) et tous les autres en passthrough, plus les colonnes d'audit, plus `cast_issues`.

Deux natures de transformation :
- **Normalisation en place** (~12 champs sur `bm_organisation`) : même colonne, valeur canonique. La bronze/payload reste l'audit (ORG-NR-000), donc **pas** de colonne `*_raw`.
- **Dérivations nouvelles** (5 sur `bm_organisation`) : `legal_name_normalized` (forme de matching, ORG-NR-021/022), `vat_country_prefix` (ORG-NR-051), `vat_number`, `is_sme` (alias de `has_nr_empl_lt_250`, ORG-NR-046), `tz_assumed` (passthrough depuis 02, ORG-NR-092).

**Discipline valeurs réelles** (rappel §0) : `is_sme` = booléen/`NULL` ; `vat_country_prefix` = 2 lettres/`NULL`. Le « c'est un proxy » / « pas de préfixe » n'existe **pas** ici — il naîtra comme flag en 04.

### 5.3 Macros à livrer pour 03 (génériques, réutilisables)
| Macro | Rôle | Exemple de règle (bm_organisation) |
|---|---|---|
| `normalize_for_matching(col)` | forme de rapprochement (minuscules, accents/ponctuation neutralisés, espaces collapsés) — **pas** pour affichage | `legal_name_normalized` (ORG-NR-021/022) |
| `clean_vat(col)` | majuscules, retrait espaces/points/traits d'union internes | `vat` (ORG-NR-050) |
| `clean_phone(col)` | nettoyage téléphone (garder `+` et chiffres, retirer le reste) | `telephone_1` (ORG-NR-080/082) |

Les normalisations restantes de `bm_organisation` n'ont **pas** besoin de macro dédiée (un `regexp_replace`/`initcap`/`upper`/`lower` inline suffit, cf. code de référence : `oid`, `national_id`, `post_code`, `city` (initcap), `email` (lower), `website` (ajout `https://`), `erasmus_code`/`acronym`/`consortium_accreditation_no`/`project_code` (upper), `vat_country_prefix`/`vat_number` (substring conditionnel)). **Règle de décision** : une transformation devient une macro **seulement** si elle est réutilisée sur ≥ 2 champs ou ≥ 2 tables ; sinon, inline commenté par sa règle `ORG-NR-xxx`. Ne pas macro-ifier prématurément.

### 5.4 Définition du « terminé » (étape 03)
1. `dbt run --select 03_standardized_bm_organisation` produit une table où : `vat` est en majuscules sans séparateurs, `email` en minuscules, `city` en Title Case, `website` porte un schéma, `legal_name_normalized`/`vat_country_prefix`/`vat_number`/`is_sme`/`tz_assumed` existent et portent des **valeurs réelles** (aucun marqueur-chaîne).
2. `legal_name` d'origine garde **sa casse** (nom propre) : seule `legal_name_normalized` est neutralisée.
3. Le cardinal des lignes = celui de 02 (aucune perte). `cast_issues` traverse inchangé.
4. Re-run idempotent : sortie identique.

---

## 6. Étape 04 — Annotation qualité non destructive — **À CONSTRUIRE**

### 6.1 Objectif (la seule question de 04)
« Quels **problèmes** cette ligne porte-t-elle ? » — les empiler **tous**, sans jamais décider lesquels sont bloquants (c'est 05), sans jamais filtrer une ligne. La seule colonne nouvelle est `data_quality_flags`.

### 6.2 Structure du modèle
`{{ config(materialized='table') }}`, lit `03_standardized_<table>`. `select *,` puis :

```
cast_issues || array_remove(array[
    <un flag métier par ligne, via macro ou case ... end>
], null) as data_quality_flags
```

- `cast_issues` (de 02) est **préfixé** — jamais perdu.
- Chaque entrée est soit une macro qui renvoie le nom du flag ou `NULL`, soit un `case when <règle> then '<dq_flag_name>' end`.
- `data_quality_flags` mélange **informatifs et bloquants** dans le même tableau : 04 **ne route pas**. La responsabilité de routage est **déléguée** à 05 via `dq_flag_registry` (documenter ce point dans la docstring, comme le fait le code de référence).

### 6.3 Macros à livrer pour 04 (génériques, réutilisables)
| Macro | Signature | Renvoie le flag si… |
|---|---|---|
| `format_flag(col, flag, regex)` | `(col, flag_name, regex)` | `col` non `NULL` et ne matche pas `regex` |
| `placeholder_name_flag(col, flag)` | `(col, flag_name)` | `col` ressemble à un placeholder (liste/motif de valeurs bidon) — ORG-NR-023 |
| `unmapped_boolean_flag(cast_issues, boolean_fields, flag)` | `(cast_issues, [fields], flag_name)` | un champ booléen n'a pas su se mapper (ORG-NR-044) |
| `garbage_flag(col, flag)` | `(col, flag_name)` | placeholder à caractère répété (`"11111"`, ORG-NR-054) |
| `date_range_flag(col, flag)` | `(col, flag_name)` | date/timestamp hors plage plausible (ORG-NR-094) |

Les règles restantes de `bm_organisation` sont des `case ... end` inline (voir code de référence, §04 docstring), chacune tracée par son `ORG-NR-xxx` : `dq_sme_proxy` (informatif), `dq_vat_no_prefix` (informatif), `dq_country_region_mismatch`, `dq_phone_no_country_code`, `dq_timestamp_order` (ORG-NR-095), `dq_date_range_invalid` (ORG-NR-096), `dq_missing_supporting_type` (ORG-NR-103), etc.

**Faux positif documenté à conserver tel quel** (ne pas « corriger » silencieusement) : `dq_country_region_mismatch` sur les territoires d'outre-mer (ex. `FR`/`PFZZ`) — la vraie correction est une table de référence NUTS/pays (section CCM2), hors v1. Documenter le gap dans la docstring, comme le code de référence.

### 6.4 Définition du « terminé » (étape 04)
1. `dbt run --select 04_annotated_bm_organisation` produit `data_quality_flags` sur chaque ligne ; une ligne propre a `[]` (ou seulement des flags informatifs), une ligne fautive porte ses flags **plus** ses éventuels `FIELD:invalid`.
2. Le cardinal = celui de 03. Aucune ligne filtrée.
3. `is_sme`/`vat_country_prefix` portent toujours des **valeurs réelles** ; leur diagnostic (`dq_sme_proxy`, `dq_vat_no_prefix`) est **dans le tableau de flags**, pas dans la colonne.
4. Chaque flag présent dans les données existe soit dans `dq_flag_registry`, soit est un tag de cast (`%:%`) — aucun flag « orphelin » non prévu par 05.

---

## 7. Étape 05 — Aiguillage `validated` / `quarantine` (registre) — **À CONSTRUIRE**

### 7.1 Objectif
Partitionner `04_annotated_<table>` en deux vues **complémentaires et disjointes**, **sans logique de routage en dur** : la décision vient du seed `dq_flag_registry`.

### 7.2 `05_quarantine_<table>` (view)
`{{ config(materialized='view') }}` — reprend le code de référence :
```
select t.*
from {{ ref('04_annotated_<table>') }} t
where exists (
    select 1
    from unnest(t.data_quality_flags) as flag
    where flag like '%:%'                              -- tag de cast → toujours bloquant
       or flag not in (                                -- OU non déclaré informatif
            select flag_name from {{ ref('dq_flag_registry') }}
            where category = 'informative'
       )
)
```

### 7.3 `05_validated_<table>` (view) — le miroir exact
Même corps avec `not exists` : une ligne est validée **ssi tous ses flags** (s'il y en a) sont des flags **déclarés `informative`** au registre (et aucun tag de cast). C'est le **complément strict** de quarantine.

### 7.4 Réconciliation (livrable, pas option)
Un test dbt (schema test custom ou `dbt-utils`/singular test) qui **échoue** si :
- `count(validated) + count(quarantine) != count(annotated)`, ou
- une même clé apparaît dans les deux.
C'est la preuve « aucune ligne silencieusement perdue, aucune comptée deux fois ».

### 7.5 Branchement aval
- Le **silver métier** (M13/M14) et le **gold** s'alimentent par défaut de `05_validated_<table>`, jamais de `04_annotated` ni de la bronze directement.
- `05_quarantine_<table>` est **surfacé** dans l'UI de quarantaine existante (M6-ext §6 : inspection paginée `row_number/source_file/colonnes fautives/motif`, résumé par colonne, badge orange non bloquant). Réutiliser cette surface — **ne pas** en recréer une (§10).

### 7.6 Définition du « terminé » (étape 05)
1. `dbt seed` charge `dq_flag_registry`, puis `dbt run --select 05_validated_bm_organisation 05_quarantine_bm_organisation` produit les deux vues.
2. Une ligne à `dq_sme_proxy` seul (informatif) est dans **validated** ; une ligne à `dq_invalid_email` (non informatif) est dans **quarantine** ; une ligne à `EMAIL:invalid` (cast) est dans **quarantine**.
3. Je bascule un flag de `elimination` à `informative` dans le CSV → `dbt seed` + `dbt run` → la ligne migre de quarantine à validated **sans toucher au SQL**.
4. Le test de réconciliation §7.4 passe (somme exacte, disjonction).

---

## 8. Le registre `dq_flag_registry` (seed) — **À CONSTRUIRE**

Un seul CSV, source de vérité du routage, versionné dans le repo.

**Schéma** : `seeds/dq_flag_registry.csv`
| colonne | valeurs | rôle |
|---|---|---|
| `flag_name` | ex. `dq_invalid_email`, `dq_sme_proxy` | identifiant du flag (matché par 05) |
| `category` | `informative` \| `elimination` | **seule** colonne lue par le routage 05 |
| `source_rule` | ex. `ORG-NR-083` | traçabilité vers la règle de nommage |
| `issue_type` | `MISSING` \| `FORMAT_MISMATCH` \| `SUSPECT_VALUE` \| `BUSINESS_RULE_VIOLATION` \| `PROXY_VALUE` | **descriptif seulement**, non lu par 05 |

Notes de gouvernance :
- `issue_type` est un axe **descriptif** (reporting, futur alignement avec la taxonomie d'issues du design MDM cible — `MISSING`/`FORMAT_MISMATCH` s'y alignent ; `SUSPECT_VALUE`/`BUSINESS_RULE_VIOLATION`/`PROXY_VALUE` sont des catégories single-source que la taxonomie MDM ne couvre pas). Il **n'influence pas** le routage.
- Les tags de cast (`FIELD:absent`/`FIELD:invalid`) ne sont **pas** dans le registre : ils sont bloquants **par construction**, reconnus au motif `%:%`.
- Un flag émis par 04 mais **absent** du registre est **bloquant** (défaut sûr) — c'est intentionnel, mais lever un warning de lint (§13) aide à repérer un flag oublié au registre.
- Sur `bm_organisation`, les seuls informatifs à ce stade sont `dq_sme_proxy` et `dq_vat_no_prefix`.

---

## 9. Généralisation : onboarder une nouvelle table

C'est **le** livrable qui transforme « le silver d'une table » en « framework de la plateforme ». Le découpage générique/spécifique de §0 se traduit ainsi :

### 9.1 Ce qui est fourni une fois, réutilisé partout (générique)
- Les modèles **01, 02** (loops sur le var), **05-validated, 05-quarantine** (registre) : des **templates** paramétrés par `<table>`.
- La **bibliothèque de macros** (`clean_string`, `safe_cast`, `cast_pattern`, `cast_issue`, `lacks_tz`, `normalize_for_matching`, `clean_vat`, `clean_phone`, `format_flag`, `placeholder_name_flag`, `unmapped_boolean_flag`, `garbage_flag`, `date_range_flag`).
- Le **seed** `dq_flag_registry` (une ligne par flag, quelle que soit la table — `source_rule` porte le préfixe de la table).

### 9.2 Ce qui est écrit par table (spécifique — inévitable et assumé)
1. **Le var de contrat** `<table>_fields` dans `dbt_project.yml` : `{name, type, NOT_NULL}` par champ. (Fourni pour `bm_organisation` — 62 champs.)
2. **Le modèle 03** : les règles de **normalisation/dérivation** propres à la table (ses `xxx-NR-yyy`). C'est de la connaissance métier ; elle ne peut pas être devinée génériquement.
3. **La liste de flags de 04** : les `case`/macros qui encodent les règles de validité de la table.
4. **Les lignes de registre** pour les flags de cette table.

**Convention de nommage à figer** : `NN_<stage>_<table>.sql` (`01_unpacked_`, `02_typed_`, `03_standardized_`, `04_annotated_`, `05_validated_`, `05_quarantine_`). Préfixe source `<module>_<table>` (ex. `bm_organisation`). Les `ref()` incluent le préfixe numérique (cohérent avec le code de référence).

### 9.3 Amorçage de 03/04 (optionnel, borné — cohérent M13/M16)
La partie spécifique (03/04) **peut** être pré-remplie par l'IA, **jamais** imposée, **toujours** déterministe une fois écrite — exactement le pattern « IA en amorçage, jamais en gate » du M13/M16 :
- réutiliser le profiling de source (M13/`source_profile.py`) et les annotations sémantiques pour **proposer** des règles de normalisation candidates et des flags candidats ;
- toute expression générée passe **`sql_validator.py` (M14)** avant d'être rendue ; l'engineer révise, ajuste, valide ;
- une fois validées, les règles sont du **SQL/macro figé** — plus aucun LLM à l'exécution.
- **Défaut sûr** : l'engineer atteint le même résultat **100 % à la main** (comme M16 `source = engineer`). L'IA est une commodité d'onboarding, jamais un passage obligé.

### 9.4 Définition du « terminé » (généralisation)
1. Onboarder une **seconde** table (autre que `bm_organisation`) ne demande que : le var, 03, la liste de flags 04, les lignes de registre — **aucune** ligne de 01/02/05 ni de macro n'est réécrite.
2. Un `dbt build --select +05_validated_<table2> +05_quarantine_<table2>` produit la chaîne complète pour la table 2.
3. Le test de réconciliation §7.4 est génériquement dérivable par table (macro de test paramétrée).

---

## 10. Intégration plateforme (médaillon, lignée, orchestration, quarantaine)

- **Emplacement des modèles** : dans le projet dbt médaillon existant (M3), dossier `models/silver/<table>/` (ou la convention de dossiers déjà en place). Pas de projet dbt parallèle.
- **Orchestration** : l'exécution est un `dbt build` silver ordinaire, déclenché par la mécanique existante (run médaillon M3, ou DAG silver si la table est planifiée). **L'import → bronze reste hors Airflow** (acquis) ; le raffinage bronze→silver suit le chemin dbt normal. Ne pas créer de DAG dédié à ce module.
- **Lignée / canvas (M10)** : les 6 nœuds apparaissent en chaîne (`bronze → 01 → 02 → 03 → 04 → {validated, quarantine}`). Le nœud `04`/`quarantine` porte un **badge quarantaine** (« N lignes ») orange, non bloquant — réutiliser le composant de badge du M6-ext.
- **Surface de quarantaine (réutilisation stricte, M6-ext §6 / M16)** : brancher `05_quarantine_<table>` sur le panneau d'inspection existant (résumé par colonne/motif, table paginée, valeurs en mono). La « boucle de correction » du M6-ext s'applique par transposition : ici on ne corrige pas un contrat de cast mais **le registre** (flag `elimination`→`informative`) ou **une règle 03/04** → `dbt seed`/`dbt run` → la quarantaine se recalcule. **Ne pas** recréer d'UI.
- **Qualité (M16)** : les flags DQ sont un signal de fidélité/qualité intrinsèque naturel ; possibilité (hors v1, §13) d'exposer un agrégat de flags dans l'onglet Qualité M16 et d'alimenter ses notifications (M5).

---

## 11. Modèle de données / artefacts

Aucune table applicative Postgres nouvelle. Les artefacts sont **du repo dbt** :

- **Modèles** (par table) : `01_unpacked_<t>.sql`, `02_typed_<t>.sql` *(livrés)* ; `03_standardized_<t>.sql`, `04_annotated_<t>.sql`, `05_validated_<t>.sql`, `05_quarantine_<t>.sql` *(à construire)*.
- **Macros** (`macros/`, partagées) : livrées (01/02) — `clean_string`, `safe_cast`, `cast_pattern`, `cast_issue`, `lacks_tz` ; à construire (03/04) — `normalize_for_matching`, `clean_vat`, `clean_phone`, `format_flag`, `placeholder_name_flag`, `unmapped_boolean_flag`, `garbage_flag`, `date_range_flag`.
- **Seed** : `seeds/dq_flag_registry.csv` *(à construire)* + `seeds/*.yml` optionnel typant les colonnes.
- **Var** : `<table>_fields` dans `dbt_project.yml` *(fourni pour bm_organisation)*.
- **Contrat** : `contracts/brz_<table>.yml` (recommandé).
- **Tests** : réconciliation `validated ∪ quarantine = annotated` (singular ou macro de test), + tests de non-régression cardinal 01→04.

Les modèles/tables existants de la plateforme (`pipeline_plans`, `MedallionDataset`, `dashboard_specs`, `source_relationships`…) **ne changent pas** : ce module lit la bronze et écrit des modèles silver par les chemins dbt existants.

---

## 12. Roadmap de construction (ordre strict)

Chaque étape s'appuie sur la précédente, démo par « Définition du terminé ».

1. **Étape 1 — Bibliothèque de macros 03/04 + seed registre.** Livrer les 8 macros manquantes (§5.3, §6.3) avec tests unitaires Jinja minimalistes (chaque macro sur 2-3 valeurs témoins), et `dq_flag_registry.csv` peuplé pour `bm_organisation`. Démo = macros compilables + `dbt seed` OK.
2. **Étape 2 — `03_standardized_bm_organisation`.** Démo = §5.4.
3. **Étape 3 — `04_annotated_bm_organisation`.** Démo = §6.4.
4. **Étape 4 — `05_validated` + `05_quarantine` + test de réconciliation.** Démo = §7.6 (dont la bascule registre sans toucher au SQL).
5. **Étape 5 — Généralisation.** Extraire 01/02/05 en templates paramétrés `<table>`, documenter le playbook d'onboarding (§9), et **onboarder une seconde table** de bout en bout pour prouver la réutilisation. Démo = §9.4.
6. **Étape 6 — Intégration plateforme.** Nœuds de lignée (M10), badge + branchement quarantaine sur l'UI M6-ext, branchement du silver métier sur `05_validated`. Démo = §10.

On ne construit pas 04 sans 03, ni 05 sans le registre (étape 1), ni la généralisation avant qu'une table complète fonctionne. À chaque étape : incréments visibles, commits clairs, non-régression vérifiée (un silver M13/M14 pré-existant reste rejouable).

---

## 13. Hors périmètre v1

- **Tables de référence CCM2 (NUTS/pays, enums canoniques)** : ORG-NR-064/065/066/100/102 restent en `format_flag`/gap documenté ; le vrai lookup référentiel (dont le faux positif outre-mer `FR`/`PFZZ`) est un lot séparé, sur signal réel.
- **Rules ORG-NR-100/102 (enums canoniques `status`, `role_code`, `supporting_type_code`)** : à traiter **en lot** (traitement homogène des règles enum-shaped), pas ad hoc — comme le note le code de référence.
- **Modèle silver accréditation** (`brz_bm_organisation_accreditation`) : la règle de plage de dates niveau accréditation (ORG-NR-096) y vivra ; en v1, `entry_date`/`withdrawn_date` sur `organisation` sont l'équivalent le plus proche.
- **Couverture `telephone_2`/`fax`** (ORG-NR-080/081/082 seulement sur `telephone_1` en v1), **listes curées de placeholders** (au-delà des caractères répétés).
- **Amorçage IA de 03/04** (§9.3) : cadré ici comme optionnel, à activer sur usage réel — pas un livrable v1.
- **Agrégat de flags dans l'onglet Qualité M16 + notifications M5** : porte naturelle, hors v1.
- **Lint « flag orphelin »** (flag émis par 04 mais absent du registre) : utile, non bloquant, v1.1.

---

## 14. Décisions d'architecture prises seul (à valider par Moatez)

- **Positionnement : nouveau module vs extension.** Proposé comme **Module 18** distinct (framework autonome du data engineer, 6 modèles + macros + registre), mais **réutilisant** strictement la quarantaine/UI du M6-ext, l'invariant qualité M16 et le validateur M14. Alternative : le fondre comme une extension du M6-ext. Recommandation : module distinct (périmètre et paternité distincts), à confirmer — y compris le **numéro**.
- **Coexistence, pas remplacement, du silver M13/M14.** Ce raffinage déterministe **précède et alimente** le silver génératif : il produit une table typée/normalisée/aiguillée que l'IA M13/M14 consomme ensuite pour les transformations cross-tables (jointures, agrégations). Il ne **remplace** le silver IA que pour les sources gouvernées par un contrat de règles de nommage explicite. À confirmer que c'est bien le rôle voulu (et non un remplacement généralisé).
- **`05_validated` comme unique source du silver métier & du gold.** Défaut : rien ne consomme `04_annotated` ni la bronze directement en aval. À valider comme invariant.
- **Défaut « non-informatif = bloquant ».** Un flag absent du registre quarantine la ligne. Sûr, mais peut surprendre ; alternative (« absent = informatif ») rejetée car elle ferait passer des défauts silencieusement. À confirmer.
- **Numérotation de l'aiguillage `05_validated`/`05_quarantine`** (le code de référence a `05_quarantine` numéroté mais `validated` sans numéro). Proposé : **les deux en `05_`** pour la symétrie de lignée. À confirmer.
- **`issue_type` descriptif, jamais routant.** Le routage ne lit que `category`. À confirmer que `issue_type` n'aura pas, plus tard, un rôle de sévérité (auquel cas il rejoindrait la logique 05).
- **Règle « macro seulement si réutilisée ≥ 2× »** (sinon inline tracé par `ORG-NR-xxx`), pour éviter la sur-abstraction. À valider comme convention.
- **Faux positifs documentés conservés tels quels** (ex. `dq_country_region_mismatch` outre-mer) plutôt que corrigés par un hack : transparence > faux vert. À confirmer.
