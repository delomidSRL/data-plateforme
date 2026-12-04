# Module 14 — Correctif : fiabilisation de la détection de relations (§4)

> Spec correctrice à utiliser avec Claude Code, en complément du **Module 14 (§4 — Détection automatique de relations)** qu'elle durcit directement, et du Module 13 (mapping d'intention). Construis **strictement dans l'ordre des étapes** (§3), par incréments visibles, avec commits clairs et une démo par « Définition du terminé ». **Ce correctif n'ajoute aucune liberté à l'IA** : il renforce le calcul déterministe qui alimente le prompt. Réutilise l'existant (`relationship_detect.py`, `source_profile.py`, `source_relationships`), ne recrée rien. **Zéro régression** : un plan persisté avant ce correctif reste rejouable à l'identique (les relations sont un cache recalculable). Pose une question si un choix est ambigu plutôt que de deviner.

---

## 0. Constat & vision

Le §4 actuel produit des **fausses relations à fort recouvrement** qui sont injectées au prompt de mapping comme des *faits vérifiés*, puis converties en `join_keys` par l'instruction système. Résultat observé sur une source réelle (hôpital) : cinq relations retenues à `match_rate = 1.0` entre `imports.drug_inventory` et `imports.patient_diagnostic`, dont :

```
drug_inventory.current_stock  → patient_diagnostic.patient_diagnostic_id   1.0
drug_inventory.reorder_level  → patient_diagnostic.patient_diagnostic_id   1.0
drug_inventory.inventory_id   → patient_diagnostic.patient_diagnostic_id   1.0
drug_inventory.drug_id        → patient_diagnostic.patient_diagnostic_id   1.0
```

Ces deux tables n'ont **aucun lien métier**. Le mécanisme du faux positif est connu : des colonnes à **petits entiers** (niveaux de stock, seuils, ID surrogate étroits) sont **trivialement incluses** dans la plage d'un ID surrogate large → containment ≈ 100 % → « relation vérifiée ». `current_stock` et `reorder_level` sont des **mesures**, pas des clés. La vraie relation du lot (`patient_diagnostic.doctor_id → doctor.doctor_id`) est correcte, mais noyée dans le bruit.

**Conséquence en aval :** ce ne sont pas les « jointures hallucinées » de l'IA — c'est le déterministe qui **impose** de fausses jointures comme des faits. Le modèle, dans la trace observée, a d'ailleurs **refusé** de les propager (`join_keys` vides), ce qui confirme que la source du problème est le §4, pas le modèle branché.

**Parti pris central : une relation n'est injectée comme fait que si elle est structurellement une clé, pas seulement un recouvrement de valeurs.** Le recouvrement (`match_rate`) devient une **condition nécessaire mais non suffisante**. On lui ajoute quatre gardes déterministes, toutes calculables à partir des stats déjà produites (`from_profile`, §5.2) et de l'introspection (Module 2), **sans lignes brutes** et **sans appel LLM**.

---

## 1. Stack (rappel & ajout)

- **Aucune dépendance nouvelle.** Tout se calcule sur les stats existantes de `source_profile.py` (row count, distinct count, rôle de colonne, contraintes introspectées) et sur du matching de chaîne standard.
- **Fichier principal touché** : `services/relationship_detect.py` (§4.2) — durcissement du filtre de candidats et recalibrage de `confidence`.
- **Fichiers lus** : `source_profile.py` (stats de colonne, contraintes), catalogue de rôles du mapping (`measure|temporal|dimension|join_keys`).
- **Injection** : `intent_mapping.py` / `pipeline_plan.py` (§4.3) — n'injecter que les relations **vérifiées**.
- **Cache** : table `source_relationships` (§4.4) — enrichie de champs d'observabilité (recalculable, aucune migration structurelle risquée).
- **Config `.env`** : nouveaux seuils, tous avec défauts sûrs (§3.6). Aucune variable de modèle touchée.

---

## 2. Conventions transverses (héritées M13/M14)

- **Hygiène données** : les gardes ne consomment que **stats agrégées** (distinct, row count, rôle, nom de colonne). Jamais de valeurs brutes remontées ni logguées.
- **Déterministe pur** : aucune de ces gardes n'appelle le LLM. Indépendance au modèle intégrale (le correctif améliore autant Mistral que Qwen).
- **Rétrocompat** : `source_relationships` est un cache ; les champs ajoutés sont optionnels ; un recalcul régénère tout. Un plan M13/M14 persisté se relit sans ces champs.
- **Erreurs lisibles**, jamais de stack trace. Cas explicites : stats manquantes pour une colonne (garde en mode dégradé = relation non vérifiée), contrainte d'introspection indisponible.

---

## 3. Le correctif (étape par étape)

Une relation candidate `(child, parent)` issue du recouvrement (§4.2 actuel) n'est promue **`verified: true`** — donc injectée au prompt comme fait — que si elle passe **toutes** les gardes A→D. Sinon elle est conservée en `verified: false` (candidat faible : visible en UI grisé, **jamais** injectée au raisonnement).

### 3.1 Garde A — exclusion par rôle (tueur principal)

- Rejet immédiat si `child.role == "measure"` **ou** `parent.role == "measure"`. Une mesure (quantité, seuil, montant, durée) n'est **jamais** une clé, ni enfant ni parent.
- Rejet si `parent.role == "temporal"` (une date n'est pas la PK d'une entité). Un `temporal` reste admissible **en enfant** uniquement (FK vers une éventuelle dimension date), et seulement s'il passe l'affinité de nom (garde C).
- **Définition du terminé A** : sur la trace observée, `current_stock → …`, `reorder_level → …` et `doctor.experience_years` disparaissent (mesures).

### 3.2 Garde B — parent PK-like obligatoire

- Le parent doit être **quasi-unique** : `distinct_parent / row_count_parent ≥ REL_PARENT_UNIQUE_RATIO` (défaut **0.98**), calculé sur les stats `from_profile` existantes.
- Si l'introspection (Module 2) expose une **contrainte PK/UNIQUE** sur la colonne parente, elle satisfait B directement (chemin prioritaire, plus fiable que le ratio échantillonné).
- Un parent non quasi-unique → rejet (tue les recouvrements dimension↔dimension et mesure↔mesure symétriques).
- **Définition du terminé B** : une paire de colonnes descriptives à valeurs qui se recoupent (ex. deux `status`) n'est plus retenue faute de parent unique.

### 3.3 Garde C — affinité de nom minimale (le discriminant)

- Calculer un **score d'affinité** entre `child` et le couple `(parent_table, parent_column)` : normalisation (minuscules, retrait des suffixes `_id`/`_key`/`_code`, singulier/pluriel, séparateurs), puis correspondance de radical/token entre le nom enfant et le nom de la table ou colonne parente.
- Retenir `verified: true` si `affinity ≥ REL_NAME_AFFINITY_MIN` (défaut : correspondance de radical non nulle) **ou** si une **contrainte FK introspectée** existe déjà (preuve dure, court-circuite l'affinité).
- Affinité nulle → `verified: false` même à `match_rate = 1.0`.
- **Définition du terminé C** :
  - `drug_inventory.inventory_id → patient_diagnostic.patient_diagnostic_id` : affinité nulle (`inventory` ≠ `patient_diagnostic`) → **rejeté**.
  - `drug_inventory.drug_id → patient_diagnostic.patient_diagnostic_id` : affinité nulle (`drug` ≠ `patient_diagnostic`) → **rejeté**.
  - `patient_diagnostic.doctor_id → doctor.doctor_id` : radical `doctor` commun → **conservé et vérifié**.
- **Note multi-FK légitime** : deux FK réelles vers la même table (ex. `ship_address_id` et `bill_address_id` → `address`) passent chacune C par leur radical `address` — l'affinité, pas un plafond aveugle, est le juge.

### 3.4 Garde D — direction & cardinalité, + red flag par paire

- **Direction** : containment `child ⊆ parent` avec `distinct_child ≤ distinct_parent`. Le sens inverse est rejeté.
- **Red flag d'observabilité** : si une paire `(child_table, parent_table)` produit plus de `REL_MAX_PER_PAIR` candidats *avant* filtrage (défaut **2**), logguer un avertissement « recouvrement de plage surrogate probable ». C'est un **signal de diagnostic**, pas un rejet indépendant (C fait déjà le tri) — mais il rend le phénomène visible.
- **Définition du terminé D** : les 5 candidats `drug_inventory ↔ patient_diagnostic` lèvent le red flag ; après A+C, il en reste **zéro** vérifié.

### 3.5 Recalibrage de `confidence`

- `confidence` ne doit plus suivre `match_rate` seul. Nouvelle formule bornée `[0,1]` combinant : `match_rate`, `name_affinity`, `parent_unique_ratio`, présence d'une contrainte FK introspectée (bonus fort).
- Une relation à `match_rate = 1.0` mais affinité nulle sort avec une confiance basse **et** `verified: false` — jamais présentée comme jointure candidate au modèle.

### 3.6 Config `.env` (défauts sûrs)

```
REL_MATCH_THRESHOLD=0.90          # existant, inchangé
REL_PARENT_UNIQUE_RATIO=0.98      # garde B
REL_NAME_AFFINITY_MIN=<radical>   # garde C : correspondance de radical non nulle
REL_MAX_PER_PAIR=2                # garde D : seuil de red flag (diagnostic)
```

---

## 4. Injection au prompt (§4.3) & instruction système

- `intent_mapping.py` / `pipeline_plan.py` n'injectent que les relations **`verified: true`** comme « jointures candidates vérifiées ». Les candidats faibles ne sont **pas** transmis au modèle.
- Corollaire sur l'**instruction système du mapping** : la consigne « classe systématiquement les colonnes des relations en `join_keys` » ne s'applique qu'aux **relations vérifiées fournies** (désormais propres). Reformuler pour lever toute ambiguïté : *« classe en `join_keys` les colonnes des relations vérifiées listées dans `detected_relationships` ; n'invente aucune jointure hors de cette liste »*.
- **Définition du terminé §4** : sur la trace observée, le bloc `detected_relationships` transmis au modèle ne contient plus que `doctor_id → doctor.doctor_id` ; le mapping ne peut plus être poussé vers de fausses `join_keys`.

---

## 5. Investigation shortlist (rapport, **pas** d'implémentation)

> Cette étape **diagnostique** un second symptôme observé (KPIs admissions / patients / facturation / décès non couverts) sans rien migrer. Elle produit un **rapport**, pas un changement de comportement. Le choix d'ajouter un pré-filtre pgvector (M13 §10) sera décidé **après** ce rapport, sur signal réel.

- Sur la trace observée, le métier demande admissions, patients, consultations, CA, facturation, durée de séjour, décès — mais le shortlist transmis au modèle ne contenait que `drug_inventory, department, disease, patient_diagnostic, doctor`. Le modèle ne peut pas mapper des tables qu'il ne reçoit pas ; son `status: partial` est donc **correct**.
- Ajouter un **log de diagnostic** dans le pré-filtre (M13 §4.2) : à chaque mapping, journaliser (niveau debug) la liste des tables **introspectées mais exclues** du shortlist, avec le motif (score lexical sous le seuil, plafond de tables atteint).
- **Livrable = réponse à une question factuelle** : est-ce que des tables du type `admission`, `patient`, `billing`, `drug` **existent dans l'introspection** de cette source et ont été **droppées** par le pré-filtre lexical ? Ou sont-elles **absentes** de la base ?
  - Si **droppées** → signal réel pour le pré-filtre sémantique pgvector (lot séparé). L'instruction est en français, les tables en anglais : le lexical rate `revenus`↔`billing`, `patients`↔`patient`.
  - Si **absentes** → le besoin est partiellement irréalisable sur cette source ; `partial` est la bonne réponse, rien à corriger côté plateforme.
- **Hors périmètre de ce correctif** : toute implémentation du pré-filtre vectoriel. On collecte le signal, on ne construit pas.

---

## 6. Modèle de données (`source_relationships`, enrichissement)

Cache recalculable — ajout de champs optionnels (aucune migration structurelle risquée ; régénérés au recalcul) :

| champ | type | rôle |
|---|---|---|
| `verified` | bool | passe toutes les gardes A→D → injectable comme fait |
| `name_affinity` | float | score garde C (observabilité + UI) |
| `parent_unique_ratio` | float | garde B (observabilité) |
| `from_introspected_fk` | bool | contrainte FK réelle trouvée (preuve dure) |
| `rejected_reason` | text\|null | `measure_role` \| `parent_not_unique` \| `no_name_affinity` \| `wrong_direction` \| null |

L'UI « Relations détectées » (§4.5) affiche les `verified` normalement et les candidats faibles **grisés avec leur `rejected_reason`** en survol — l'engineer voit *pourquoi* une relation a été écartée.

---

## 7. Hors périmètre

- Détection de **FK composites** (multi-colonnes) — non couvert, à scoper si signal réel.
- Pré-filtre **sémantique pgvector** (§5) — lot séparé, conditionné au rapport §5.
- Changement de **modèle LLM** — sans objet : ce correctif est déterministe et indépendant du modèle. La réévaluation Mistral↔Qwen se fait **après** que le mapping reçoit des relations et un shortlist propres.

---

## 8. Décisions d'architecture prises seul (à valider)

- **Affinité de nom lexicale** (radical/token) plutôt qu'embeddings : suffisant pour discriminer `doctor_id↔doctor` de `current_stock↔patient_diagnostic_id`, sans dépendance nouvelle. Passer aux embeddings seulement si des schémas à noms opaques le justifient (signal réel).
- **`verified` comme porte d'injection unique** : seuls les faits vérifiés atteignent le prompt ; les candidats faibles restent visibles en UI mais hors raisonnement. Alternative (tout injecter avec un score) rejetée — c'est précisément ce qui a causé le bug.
- **`REL_PARENT_UNIQUE_RATIO = 0.98`** (quasi-unique, pas 1.0 strict) : tolère l'échantillonnage et de rares doublons sans laisser passer une dimension. Configurable.
- **Red flag par paire = diagnostic, pas rejet** : éviter de casser les multi-FK légitimes (deux adresses → `address`) ; c'est l'affinité (C) qui tranche, le plafond ne fait qu'alerter.
- **Investigation shortlist en lecture/log seule** : aucun changement de comportement du pré-filtre dans ce correctif ; on décide le pgvector sur données, pas sur hypothèse.
