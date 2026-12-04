# Module 13/14 — Raffinage : durcissement des prompts & garde déterministe viz

> Spec de raffinage à utiliser avec Claude Code, en complément du Module 13 (mapping/plan) et de l'extension primitives gold (§ précédent). Elle **ne change ni les endpoints, ni les températures, ni les timeouts, ni le contrat JSON strict**. Trois interventions **additives** : deux durcissements de prompt (mapping + `primitives_guidance`) et **une garde déterministe** de cohérence viz. **Zéro régression** : aucune sortie valide existante n'est invalidée. Construis dans l'ordre (§4). Pose une question si un choix est ambigu.

---

## 0. Constat & cadrage

Ces quatre points proviennent d'une revue externe des prompts. Ils sont retenus parce qu'ils sont **sûrs et gratuits** (raffinages de contraintes) ou parce qu'ils **remplacent une consigne molle par une garantie déterministe**. Le reste de la revue a été écarté (voir §5) — notamment une boucle de réparation LLM sur le gold, qui contredit le parti pris « gold = vocabulaire fermé déterministe ».

Cadre : ces raffinages **améliorent à la marge** le choix du modèle. Ils ne corrigent aucune cause structurelle (celles-ci sont traitées par le correctif relations et l'extension primitives). Ils réduisent le taux d'erreur de la fonction bornée là où elle avait une liberté inutile.

---

## 1. Stack

- **Aucune dépendance nouvelle.** Modifs de chaînes de prompt (`intent_mapping.py`, bloc `primitives_guidance` de `pipeline_plan.py`) + une validation déterministe dans `indicator_suggest.py` s'appuyant sur le **catalogue de viz existant** (`chart_catalog.json`, slots `rôle/required/min/max`) et le profil de colonnes du gold.

---

## 2. Conventions transverses (héritées)

- **Le prompt guide, le déterministe tranche.** Toute contrainte de prompt ajoutée ici est **doublée ou remplacée** par une vérification déterministe quand une garantie est possible. La cohérence viz (§4.3) est déterministe, pas déclarative.
- **JSON strict conservé.** Aucun champ de raisonnement libre ajouté (voir §5). Model-agnostic intact.
- **Additif** : les contraintes de typage négatif n'excluent que des classements erronés ; une sortie déjà correcte reste correcte.

---

## 3. Rappel du symptôme ciblé par chaque point

| Point | Symptôme observé | Nature du fix |
|---|---|---|
| Typage négatif `measure` | `experience_years` classé `measure` dans la trace mapping | contrainte de prompt |
| Contre-exemple RATIO | risque de confusion filtre-de-gold vs filtre-de-numérateur | contrainte de prompt |
| Exclusivité `date_diff` | ambiguïté `metric` vs `metric_column` | contrainte de prompt |
| Cohérence rôle ↔ viz_type | risque de viz temporelle sur gold sans colonne temporelle | **garde déterministe** |

---

## 4. Interventions

### 4.1 Mapping — typage négatif des colonnes `measure` (`intent_mapping.py`)

Dans les règles de typage de colonnes du prompt système, ajouter une contrainte **négative explicite** :

> `measure` : **uniquement** des grandeurs numériques cumulables/sommables (montants, quantités, durées). **Ne classe JAMAIS en `measure`** : un identifiant ou une clé (`*_id`, `*_key`), un numéro/rang (numéro d'étage, numéro de chambre), une année ou une durée d'ancienneté exprimée en années (`experience_years`, `age`), un code ou un statut numérique. En cas de doute, classe en `dimension`.

- Rationale : les LLM sur-classent en `measure` tout entier « qui a l'air quantitatif ». La contrainte négative est plus fiable qu'une définition positive.
- **Définition du terminé 4.1** : sur la source hôpital, `doctor.experience_years` n'est **plus** classé en `measure` (→ `dimension`) ; `floor_number` reste hors `measure`. Un gold ne peut plus proposer par erreur `SUM(experience_years)` comme métrique.

### 4.2 Plan — contre-exemples primitives (`primitives_guidance`)

Ajouter dans le bloc `primitives_guidance` deux contraintes, formulées en **interdit + exemple négatif/positif fermé** (pas de SQL libre) :

**RATIO — isolation des sous-agrégats :**
> Pour un `RATIO`, le filtre qui ne concerne QUE le numérateur (ex. `payment_status='Paid'`) se place **dans** `numerator.filter`, **jamais** en `filter` au niveau du gold. `numerator` et `denominator` sont des **sous-agrégations isolées**, chacune avec son propre `aggregation`, `metric_column` et `filter` optionnel.
> ❌ Incorrect : gold avec `filter: {payment_status='Paid'}` + `RATIO` → le dénominateur serait filtré lui aussi, le taux est faux.
> ✅ Correct : `numerator: {SUM(total_amount), filter: payment_status='Paid'}`, `denominator: {SUM(total_amount)}`, `scale: 100`.

**`date_diff` — exclusivité :**
> Si tu utilises `metric: {op:"date_diff", ...}`, le champ `metric_column` doit être **omis ou null**. Les deux sont exclusifs ; ne les fournis jamais ensemble.

- **Note** : ces consignes **complètent** la validation déterministe côté `gold_builder` (elles ne la remplacent pas). La validation de `value` contre `enum_values` reste **autoritaire au compilateur** (le prompt ne voit qu'une fenêtre ≤ 20 distincts) — cf. spec primitives. Le prompt réduit la fréquence d'erreur ; le compilateur garantit la correction.
- **Définition du terminé 4.2** : un gold « taux de paiement » place le filtre dans `numerator` seul, sans `filter` de gold ; un gold `date_diff` n'a pas de `metric_column`. Un plan violant l'une de ces formes est rejeté par la validation structurelle Pydantic du plan (pas seulement par le prompt).

### 4.3 Suggestion — garde déterministe de cohérence rôle ↔ viz_type (`indicator_suggest.py`)

> La revue proposait une **consigne de prompt** (« un Line Chart requiert une colonne temporelle »). On la **remplace par une garde déterministe**, car la cohérence géométrique est vérifiable sur tes slots de catalogue et ne doit pas dépendre du modèle.

- Après génération des indicateurs, pour chaque indicateur suggéré, valider ses slots contre `chart_catalog.json` **et** le profil de colonnes réel du gold :
  - Chaque slot du `viz_type` déclaré `required` doit être pourvu par une colonne du gold **du rôle attendu** (`temporal`/`measure`/`dimension`).
  - Cas cible : un `viz_type` exigeant un axe temporel (courbe d'évolution / série temporelle) sur un gold **sans colonne de rôle `temporal`** → indicateur **rejeté** (ou rétrogradé vers un `viz_type` compatible du catalogue), avec un motif visible.
  - Réutiliser le mécanisme d'avertissement existant (type `gold_warnings`/`check_gold_coverage`) plutôt qu'un rejet silencieux.
- Doubler d'une **consigne de prompt légère** (secondaire) : « ne propose une viz temporelle que si la table gold possède une colonne temporelle ». Mais la garde déterministe est le juge.
- **Définition du terminé 4.3** : un indicateur « courbe d'évolution » suggéré sur un gold sans colonne `temporal` est écarté déterministiquement (pas affiché comme valide), avec un motif ; la contrainte tient même si le modèle l'ignore.

---

## 5. Hors périmètre (écarté volontairement)

- **`repair_plan_golds.py` (boucle de réparation LLM sur le gold) — rejeté.** Le gold est du **vocabulaire fermé compilé déterministiquement** : un SQL gold invalide est un **bug de `gold_builder`**, corrigé dans le compilateur, **pas** réparé a posteriori par un LLM. L'exemple avancé (« SUM sur colonne TEXT ») se **prévient** déterministiquement (`_NUMERIC_ONLY_AGGREGATIONS`, déjà présent), il ne se répare pas par le modèle. Le pendant gold de la boucle silver est un **test de compilation déterministe** (le SQL émis passe l'AST §6.3 M14), pas un appel modèle. La réparation LLM reste **strictement au silver**.
- **Champ de raisonnement libre avant le JSON — différé.** Vrai phénomène (le JSON-strict force le modèle à structurer sans espace de raisonnement), mais casse le contrat JSON strict / model-agnostic. À tester seulement sur **signal mesuré** (un champ `reasoning` jetable, parsé puis ignoré), pas par principe.
- **Validation `enum_values` déplacée dans le prompt — non.** Elle reste autoritaire **au compilateur** (fenêtre de prompt aveugle au-delà de 20 distincts). Cf. spec primitives.
- **Diagnostic « Qwen sature cognitivement »** — non actionné comme cause. Les dérives observées à l'étape 1 venaient de bugs déterministes amont (fausses relations, shortlist tronqué), déjà corrigés. Ces raffinages sont un gain marginal, pas la cause.

---

## 6. Décisions d'architecture prises seul (à valider)

- **Cohérence viz en garde déterministe, pas en consigne** : la revue externe la mettait en prompt ; on utilise les slots `rôle/required` du catalogue déjà en place pour en faire une garantie. La consigne de prompt n'est que secondaire.
- **Typage négatif comme contrainte de prompt** (pas déterministe) : le rôle de colonne vient déjà d'amont (introspection/annotation) ; la contrainte négative ne fait que réduire les sur-classements du modèle, sans prétendre à une garantie — acceptable car un mauvais `measure` est ensuite attrapé par `_NUMERIC_ONLY_AGGREGATIONS` au gold.
- **Contre-exemples RATIO/date_diff en complément, pas en remplacement** de la validation Pydantic/compilateur : le prompt baisse la fréquence, le déterministe garantit.
- **Rejet net de la réparation LLM gold** : cohérent avec la ligne rouge ; ne pas répliquer le mécanisme silver là où le déterminisme est déjà acquis.
