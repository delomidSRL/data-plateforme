# Module 14 — Extension : primitives gold (filtre, ratio, mesure dérivée)

> Spec d'extension à utiliser avec Claude Code. Elle ajoute **trois primitives déterministes** au compilateur gold (`gold_builder.py`), toutes en **vocabulaire fermé, zéro SQL libre**, pour débloquer une classe entière de KPI aujourd'hui inexprimables. Construis **strictement dans l'ordre** (§4) : le **filtre** en premier (socle), car le **ratio** le réutilise ; la **mesure dérivée** en parallèle. Par incréments visibles, une démo par « Définition du terminé ». **Rétrocompat absolue** : tout gold existant (contrat plat `metric_column` + `aggregation`) compile à l'identique — les nouveaux champs sont **additifs et optionnels**. Le validateur AST (§6.3 M14) reste le garde-fou final sur tout SQL émis. Pose une question si un choix est ambigu.

---

## 0. Constat & vision

Audit du plan hôpital (objectif « vision globale activité / patients / revenus / ressources »). Le mapping et les silver sont **corrects** ; toute la casse est dans le compilateur gold, qui ne sait exprimer que `AGG(colonne) [GROUP BY dims, temps]`. Trois plafonds structurels, prouvés sur trace réelle :

- **Nombre de décès / nombre de sorties** → absents. Exigent un `WHERE admission_status = 'Deceased'` / `'Discharged'`. Le compilateur ne fait que du `GROUP BY`, aucun filtre.
- **Montant encaissé** → dégradé en « facturé ». `SUM(total_amount)` au lieu de `SUM(...) WHERE payment_status='Paid'`. Même manque de filtre. Les colonnes (`payment_status`, `patient_payable_amount`) sont pourtant dans le silver.
- **Taux d'occupation** → `mart_bed_occupancy_rate` produit `COUNT(bed_id)` : **ce n'est pas un taux**, aucun dénominateur. Aucune primitive « ratio de deux agrégats » n'existe.
- **Durée moyenne de séjour** → absente. Exige `AVG(discharge_date − admission_date)`, une **mesure dérivée par différence de dates**. Le vocabulaire agrège une colonne existante, il ne calcule pas `col_b − col_a`.

**Aucun réglage de prompt ni changement de modèle ne peut produire ces KPI** tant que le compilateur ne sait pas les exprimer. Ce sont des plafonds de compilateur, pas des erreurs de la fonction bornée. Cette extension lève les trois. Le modèle continue de **remplir** un spec fermé ; il ne génère jamais de SQL.

**Parti pris central : tout ce qui touche le SQL est validé contre le profil.** Un filtre n'accepte qu'un `op` de la liste blanche et une **valeur vérifiée contre les valeurs réelles de la colonne** (`source_profile.py`) ; un ratio compose des agrégats fermés ; une mesure dérivée n'admet que des opérations whitelistées sur des colonnes en lignée. Déterminisme intégral, indépendance au modèle conservée.

---

## 1. Stack

- **Aucune dépendance nouvelle.** Extension de `gold_builder.py` (émission), lecture des stats existantes de `source_profile.py` (valeurs distinctes / rôle / type), prompt dans `pipeline_plan.py`, gardes dans `grain_check.py`, gate final `sql_validator.py` inchangé.
- **Contrat gold** : nouveaux slots optionnels sur l'entrée gold (§3). Additifs — compatibles avec la future migration `slots` (Module 12).

---

## 2. Conventions transverses (héritées)

- **Vocabulaire fermé** : chaque nouvelle brique introduit une **liste blanche** (`FILTER_OPS`, `RATIO`, `DERIVED_OPS`). Rien hors liste n'est compilable.
- **Validation contre le profil** : toute valeur littérale de filtre est vérifiée sur les distincts réels de la colonne (colonnes énumérables) ou par type/plage (numérique/date). Jamais de littéral libre injecté.
- **Lignée** : toute colonne référencée (filtre, ratio, mesure) ∈ colonnes de sortie du silver upstream. Sinon rejet.
- **Hygiène données** : les distincts servant à valider une valeur de filtre sont ceux déjà profilés (échantillonnés), jamais un nouveau scan de lignes brutes.
- **Erreurs lisibles**, jamais silencieuses. Un KPI inexprimable même après extension → `unresolved` explicite, pas un gold bidon.

---

## 3. Contrat gold étendu (additif)

L'entrée gold actuelle (plate) reste valide :
```json
{ "name": "mart_department_activity", "aggregation": "COUNT",
  "metric_column": "admission_id",
  "dimension_columns": ["department_name"], "time_column": "admission_date", "time_grain": "month" }
```
Trois slots optionnels s'ajoutent.

### 3.1 `filter` — prédicat déterministe
```json
{ "name": "mart_deaths", "aggregation": "COUNT",
  "metric_column": "admission_id",
  "filter": { "column": "admission_status", "op": "=", "value": "Deceased" },
  "time_column": "admission_date", "time_grain": "month" }
```
- `op` ∈ **`FILTER_OPS`** (liste blanche) : `=`, `!=`, `IN`, `IS_NULL`, `IS_NOT_NULL`. (Démarre avec `=`, `IN`, `IS_NOT_NULL` ; le reste ensuite.)
- `column` ∈ colonnes silver (lignée).
- `value` : **validée contre le profil**. Colonne énumérable (distinct count ≤ `FILTER_ENUM_MAX`, ex. 50) → la valeur **doit** appartenir aux distincts profilés, sinon **rejet** (message : valeurs admises = […]). Colonne numérique/date → validation de type (et de plage si dispo). `IS_NULL`/`IS_NOT_NULL` → pas de `value`.
- Plusieurs filtres = `filters: [...]`, combinés en **`AND`** uniquement (pas d'arbre `OR` dans cette version).
- **Émission** : `... WHERE <col> <op> <value> [AND ...]`. Débloque décès, sorties (`admission_status='Discharged'` ou `discharge_date IS_NOT_NULL`), encaissé (`payment_status='Paid'`).

### 3.2 `RATIO` — ratio de deux agrégats (décision de design centrale)

**Le ratio ne prend pas `numerator_column`/`denominator_column`.** Il compose **deux specs d'agrégat complets**, chacun `{aggregation, metric_column|metric, filter?}` — c'est la seule forme qui exprime un taux réel (numérateur et dénominateur **filtrés différemment**) :
```json
{ "name": "mart_payment_rate", "aggregation": "RATIO",
  "numerator":   { "aggregation": "SUM", "metric_column": "total_amount",
                   "filter": { "column": "payment_status", "op": "=", "value": "Paid" } },
  "denominator": { "aggregation": "SUM", "metric_column": "total_amount" },
  "scale": 100,
  "dimension_columns": [], "time_column": "bill_date", "time_grain": "month" }
```
- `numerator` / `denominator` : chacun un agrégat fermé, avec `filter` optionnel (§3.1).
- `scale` optionnel (`100` → pourcentage).
- **Émission par agrégation conditionnelle** (une seule passe, pas de sous-requête) :
  `SUM(CASE WHEN payment_status='Paid' THEN total_amount END)::float / NULLIF(SUM(total_amount), 0) * 100`
- **`NULLIF(dénominateur, 0)`** obligatoire : division par zéro → `NULL`, jamais d'erreur.
- **Note honnête sur le taux d'occupation** : la primitive rend le taux *exprimable* (`occupés / total`), mais le **choix des deux agrégats** reste une décision de mapping. `COUNT(DISTINCT bed_id WHERE bed_status='Occupied') / COUNT(DISTINCT bed_id)` sur le silver admissions n'est un vrai taux d'occupation que si la sémantique des lits le permet ; un dénominateur « capacité » (`ward.total_beds`) peut être plus correct. La primitive ne tranche pas la sémantique — elle la rend possible. À exposer clairement à l'engineer.

### 3.3 `metric` — mesure dérivée (remplace/enrichit `metric_column`)

`metric_column: "x"` devient le cas particulier `metric: {op: "column", column: "x"}`. Le slot `metric` admet des opérations dérivées fermées :
```json
{ "name": "mart_avg_length_of_stay", "aggregation": "AVG",
  "metric": { "op": "date_diff", "start": "admission_date", "end": "discharge_date", "unit": "day" },
  "time_column": "admission_date", "time_grain": "month" }
```
- `op` ∈ **`DERIVED_OPS`** : `column` (identité, rétrocompat) et `date_diff` (première op dérivée). `unit` ∈ `{day, month, year}`.
- `start`/`end` ∈ colonnes temporelles en lignée.
- **Émission** (Postgres) : `AVG((discharge_date - admission_date))` pour `unit=day` ; variantes `DATE_PART` pour month/year. Fermé sur `DERIVED_OPS`.
- **Lignes à date de fin nulle** (encore admis) : la soustraction rend `NULL`, exclu naturellement de `AVG`. Documenter ce comportement (le taux moyen porte sur les séjours **clos**).
- `metric_column` et `metric` sont **exclusifs** ; `metric_column` reste supporté tel quel (rétrocompat).

---

## 4. Étapes de build

### 4.1 Étape 1 — Primitive `filter` (socle)
- Liste blanche `FILTER_OPS` ; validation lignée + valeur-contre-profil ; émission `WHERE ... AND ...`.
- Prompt `pipeline_plan.py` : règle « **nombre de \<événement filtré\>** (décès, sorties, payé) → `filter` avec la colonne de statut et la valeur réelle ». Fournir les valeurs distinctes de la colonne de statut au modèle pour qu'il choisisse `'Deceased'`/`'Discharged'`/`'Paid'` sans deviner.
- **Définition du terminé 1** : sur la base hôpital, un gold « nombre de décès » compile en `COUNT ... WHERE admission_status='Deceased'` ; « montant encaissé » en `SUM(total_amount) WHERE payment_status='Paid'`, distinct de « chiffre d'affaires ». Une valeur de filtre absente des distincts est **rejetée** avec la liste des valeurs admises.

### 4.2 Étape 2 — Primitive `RATIO` (réutilise le filtre)
- `aggregation: "RATIO"` avec `numerator`/`denominator` (chacun un agrégat fermé + `filter?`) ; émission par agrégation conditionnelle + `NULLIF` ; `scale` optionnel.
- Prompt : règle « **taux / ratio / pourcentage** → `RATIO` de deux agrégats, le numérateur porte le filtre discriminant ».
- **Définition du terminé 2** : un gold « taux de paiement » compile en `SUM(CASE WHEN payment_status='Paid' …)/NULLIF(SUM(total_amount),0)*100`. Un dénominateur nul rend `NULL`, pas une erreur. Le taux d'occupation est **exprimable** (même si son dénominateur exact reste un choix de mapping exposé à l'engineer).

### 4.3 Étape 3 — Mesure dérivée `date_diff` (parallèle à 1)
- Slot `metric` avec `DERIVED_OPS = {column, date_diff}` ; émission fermée ; exclusivité avec `metric_column`.
- Prompt : règle « **durée / temps / délai entre deux dates** → `metric: date_diff(start, end, unit)`, agrégé par `AVG`/`MIN`/`MAX` ».
- **Définition du terminé 3** : « durée moyenne de séjour » compile en `AVG(discharge_date - admission_date)` en jours ; les séjours non clos (date de sortie nulle) sont exclus de la moyenne, comportement affiché.

### 4.4 Étape 4 — Gardes déterministes (`grain_check.py`)
- **`COUNT` sur clé de dimension/join_key** (ex. `COUNT(patient_id)` où l'intention dit « nombre de patients ») → **avertissement non silencieux** suggérant `COUNT_DISTINCT` (même mécanisme que `_NUMERIC_ONLY_AGGREGATIONS`). L'engineer tranche ; pas d'auto-correction magique.
- **Mot-clé de ratio dans l'instruction** (`taux`, `ratio`, `pourcentage`, `%`) sans aucun gold `RATIO` → avertissement de couverture (même mécanisme que `check_gold_coverage`).
- **Correctif du faux positif `grain_check` §5.3** : le lexique de granularité (`annuel/mensuel/…`) doit être évalué sur l'**intention locale de l'analyse concernée**, pas sur l'instruction globale. Aujourd'hui « comparaison année N/N-1 » (légitimement annuelle) déclenche à tort « intention mensuelle » parce que le mot « mensuelle » figure ailleurs dans l'instruction. Rattacher la détection au gold, pas au texte entier.
- **Définition du terminé 4** : `mart_patient_statistics` en `COUNT(patient_id)` lève l'avertissement `COUNT_DISTINCT` ; `mart_yearly_activity_comparison` ne lève **plus** de faux avertissement de granularité.

---

## 5. Hors périmètre (lots séparés, sur signal)

- **Ranking / évolution comme métadonnée de présentation** : les golds dupliqués observés (`mart_top_departments_by_activity` ≡ `mart_department_activity`, `mart_revenue_evolution` ≡ `mart_revenue_analysis`) ne se règlent **pas** par une primitive de compilateur — le ranking et l'« évolution » sont des propriétés de **restitution**. Lot dédié : propager `ranking_intent` (pré-détecté par lexique, calqué sur `_NEED_LEXICON`) `instruction → plan → chart`, élargir `RANKING_CAPABLE_VIZ_TYPES` **template par template** (capture, pas génération), et émettre un `gold_warning` si mot-clé de classement sans chart appliquant le ranking. Ne pas fabriquer de gold séparé pour un top-N.
- **Couverture généralisée pilotée LLM** (passe d'auto-critique « pour chaque KPI, quel gold, sinon pourquoi », en warning-only) : sort le biais retail de `check_gold_coverage`. Lot séparé.
- **Tables manquantes** (consultations, coût médicaments) : aucune table `consultation`/`prescription`/`drug` dans le bronze. Vérifier d'abord si elles **existent** dans la source (mapping) avant toute conclusion — problème de couverture, pas de génération.
- **Ops de filtre étendues** (`>`, `<`, `BETWEEN`, arbres `OR`), fonctions fenêtre, `HAVING`, ratios multi-tables : différés jusqu'à signal réel.

---

## 6. Décisions d'architecture prises seul (à valider)

- **`RATIO` = deux specs d'agrégat, pas deux colonnes** : seule forme exprimant un taux réel (numérateur/dénominateur filtrés différemment). La forme naïve `numerator_column/denominator_column` est rejetée d'emblée — elle rendrait la moitié des taux inexprimables et devrait être refaite.
- **Filtre validé contre le profil** : valeur littérale obligatoirement dans les distincts pour une colonne énumérable ; c'est le garde-fou anti-`WHERE`-libre. Choix : **rejet** (pas warning) pour une valeur enum absente, avec la liste des valeurs admises.
- **Agrégation conditionnelle (`CASE WHEN`) plutôt que sous-requêtes** pour les agrégats filtrés du ratio : une seule passe, plus simple à valider en AST.
- **`NULLIF` systématique** sur le dénominateur : division par zéro → `NULL`, jamais d'erreur d'exécution.
- **`date_diff` comme première op dérivée** ; `metric_column` conservé comme cas particulier `metric: column` (rétrocompat totale).
- **Gardes en avertissement, pas en correction** (COUNT→COUNT_DISTINCT, ratio manquant) : l'engineer garde la décision, cohérent avec le gate humain silver.
- **Ordre imposé filtre → ratio** : le ratio consomme la primitive de filtre ; l'inverse obligerait à refaire le ratio.
