# Module 12 — Annexe : Catalogue complet des `viz_type` — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en **extension du Module 12 — Suggestion d'indicateurs & génération automatique de tableau de bord**. Ce n'est pas un nouveau module : c'est un **enrichissement additif** du module existant. Construis **strictement dans l'ordre des étapes** (§9), par incréments visibles, commits clairs, démo par « Définition du terminé ». **Réutilise l'existant, ne recrée rien.** Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** sur les Modules 0–13.

## 0. Vision & ordre de dépendance

Le Module 12 sait déjà : profiler une table gold (`services/gold_profile.py`), demander à Mistral une proposition d'indicateurs contrainte (`services/indicator_suggest.py`), valider contre une **liste blanche de 6 `viz_type`** (§3.3), remplir des templates figés (`services/superset_templates/`), construire le payload (`build_chart_payload` dans `services/superset_publish.py`), assembler le dashboard `dp_<project>`. Tout cela reste vrai et **ne doit pas régresser**.

Cette annexe **élargit la palette** de 6 à l'ensemble des `viz_type` réellement suggérables, **sans changer le principe** : *l'IA propose au niveau sémantique, la plateforme construit de façon déterministe, le style vit dans les templates, jamais dans le prompt*. On ajoute un **catalogue de capacités** qui devient la source de vérité unique des types supportés, et on rend la validation **pilotée par ce catalogue** au lieu de listes blanches en dur.

**Parti pris central inchangé (rappel Module 12) :** l'IA ne reçoit et ne remplit **que** les *slots de données* (quelle colonne, quel rôle, quelle agrégation). Les paramètres de style (couleur, police, légende, labels, format) restent **figés dans le template capturé**, l'IA ne les voit jamais.

**Prérequis :** Module 12 terminé (étapes 1–3), Modules 1/3/9/11 terminés, socle IA (`services/ai_client.py`, `get_ai_config()`) configuré par `.env`. Ce document **étend** `gold_profile.py`, `indicator_suggest.py`, `superset_publish.py`, `superset_templates/`, la table `dashboard_specs` — **à enrichir, pas à recréer**.

## 1. Fichiers livrés (entrées de cette spec)

Deux fichiers accompagnent cette spec et sont **fournis** :

1. **`chart_catalog.json`** — la **source de vérité** des `viz_type` supportés. Pour chaque type : `intent` (métier), `tier`, `status` (`active | legacy | excluded`), `data_slots` (rôle, cardinalité, agrégation), `requires` (préconditions de données). À **déposer dans le repo** en tant que ressource versionnée : `backend/app/services/superset_templates/chart_catalog.json`.
2. **`catalog_contract.py`** — **implémentation de référence** du contrat (fiche de capacités, modèles Pydantic de sortie IA, validation, injection data-only dans le template). **Ne pas le déposer tel quel comme module parallèle.** Sa logique doit être **intégrée dans les services existants** (§4–§7). Il sert de spécification exécutable.

## 2. Conventions transverses (héritées, non négociables)

- **Frontière `dp_`** : le control plane ne crée/modifie que des objets `dp_`-préfixés dans Superset. Inchangé.
- **Idempotence** : `ensure_chart` / `ensure_dashboard` (Module 11/12) restent la seule voie d'écriture Superset. Cette annexe ne touche pas leur signature.
- **Gouvernance par la propriété** (Module 9) : générer/republier reste une écriture `get_owned_project`. Inchangé.
- **Sortie fermée, hallucination bornée par construction** : toute proposition IA est validée contre le catalogue + le profil réel ; l'invalide est **écartée** (log interne), jamais transmise au builder.
- **Model-agnostic** : le prompt reste en JSON-mode explicite via `ai_client.chat_completion`. Aucune dépendance function-call propriétaire. Compatible bascule Mistral → Qwen sans changement de code.
- **Hygiène donnée** : on envoie à l'IA le **schéma + statistiques agrégées + la fiche de capacités**, jamais de lignes brutes.
- **Version-pinning** : les templates et le catalogue sont figés à `SUPERSET_MIN_VERSION`. Les clés de `params` (`_v2`, `ag_grid`, `heatmap_v2`…) varient entre versions — **revalider à la capture**.

## 3. Décisions d'architecture / partis pris à valider

Ces choix sont faits par défaut ; **valide-les ou corrige-les avant implémentation** :

1. **Le catalogue remplace les listes blanches en dur (§3.3).** `viz_type` autorisés, agrégations, cardinalités : tout est lu depuis `chart_catalog.json`. Plus aucune liste blanche codée en dur ailleurs.
2. **Catalogue complet mais auto-limitant.** Les ~23 types Tier 3 (géo, graphe, hiérarchie) et les `legacy`/`excluded` restent dans le catalogue mais ne sont **jamais proposés** tant que le profil ne satisfait pas leurs `requires`. En v1, aucun détecteur géo/graphe n'existe → seuls Tier 1+2 actifs (~35 types) sont réellement proposables. C'est voulu.
3. **Évolution du contrat d'indicateur : passage de champs plats à `slots`.** Le Module 12 persiste aujourd'hui `{title, viz_type, metric_column, aggregation, dimension_columns, time_column}`. Les types multi-slots (bubble x/y/size, gantt début/fin, graph source/cible) ne rentrent pas dans ce schéma plat. On introduit `slots: {slot_name: {columns, aggregation}}` comme forme canonique. **Rétrocompatibilité obligatoire** (§6) : les `dashboard_specs` déjà persistés en format plat doivent continuer à se régénérer sans réappeler Mistral.
4. **`catalog_contract.py` est intégré, pas déposé.** Sa logique va dans les services existants ; on ne crée pas de module concurrent.

## 4. Étape 1 — Catalogue + fiche de capacités filtrée

**Objectif** : rendre la liste des types supportés pilotée par le catalogue, et n'exposer à l'IA que les types satisfaisables par la table.

- Déposer `chart_catalog.json` (§1). Charger une fois au démarrage (`load_catalog()` → `{viz_type: entry}`), figer en constante.
- Étendre `services/gold_profile.py` : le profil expose désormais, par colonne, le `role` (`measure | dimension | temporal`, déjà présent §4.2) **plus** des drapeaux géo/relationnels **optionnels** (`is_geo_lat`, `is_geo_lon`, `is_geo_region_code`, `is_geo_polygon`, `is_node_id`, `is_hierarchy_id`, `is_hierarchy_parent`), tous `False` par défaut. Ajouter une méthode `satisfies(precondition)` évaluant le vocabulaire `requires` du catalogue.
- Créer `build_capability_sheet(profile)` (logique de `catalog_contract.py`) : filtre le catalogue aux `status=active` dont **tous** les `requires` sont satisfaits, et n'expose que `viz_type` + `intent` + `data_slots`. **Aucun paramètre de style ne fuit.**

**Définition du « terminé » (étape 1)** : sur une table gold typique (mesures/dimensions/temps, sans géo), `build_capability_sheet` renvoie ~35 types Tier 1+2 et **zéro** type géo/graphe. Un test unitaire vérifie qu'un profil sans temporel exclut `echarts_timeseries_*`, et qu'un profil sans ≥3 mesures exclut `bubble_v2`/`radar`.

## 5. Étape 2 — Contrat de sortie IA élargi + validation catalogue

**Objectif** : l'IA propose sur toute la palette proposable, chaque proposition est validée contre le catalogue + le profil.

- Modèles Pydantic v2 (de `catalog_contract.py`) : `SlotFill {columns, aggregation}`, `IndicatorSuggestion {title, viz_type, slots}`. **Aucun champ de style.** `aggregation` validé contre la liste blanche du catalogue.
- Étendre `services/indicator_suggest.py` : le prompt est construit à partir de `build_capability_sheet(profile)` + le profil. Consigne JSON strict. L'appel reste `ai_client.chat_completion`.
- `validate_indicator(ind, profile)` : viz_type connu et `active`, `requires` satisfaits, chaque slot requis présent, colonnes existantes, **rôle compatible** avec le slot, agrégation obligatoire/interdite selon le slot, cardinalité `min/max` respectée. Renvoie la liste d'erreurs ; non-vide → indicateur **écarté** (log interne). Repli heuristique Module 11 §5 conservé si zéro indicateur valide.

**Définition du « terminé » (étape 2)** : Mistral propose un `pie`, un `echarts_timeseries_line` et un `bubble_v2` (si ≥3 mesures) ; tous trois passent la validation et citent des colonnes réelles. Une proposition inventant une colonne, un `viz_type` géo, ou une agrégation hors liste est **rejetée avant** tout appel Superset, avec log lisible.

## 6. Étape 3 — Rétrocompatibilité des specs persistées

**Objectif** : ne casser aucun `dashboard_specs` existant.

- Adaptateur `flat_to_slots(indicator_dict)` : convertit l'ancien format plat vers `slots` — `metric_column`+`aggregation` → slot `metric`/`metrics` ; `dimension_columns` → `groupby`/`columns` ; `time_column` → `x_axis`. Appliqué **à la lecture** des `dashboard_specs` dont `indicators[*]` est encore au format plat.
- À l'écriture (nouvelle validation), on persiste désormais au format `slots`. Un champ `contract_version` (`"flat" | "slots"`) sur chaque indicateur, ou au niveau `dashboard_specs`, distingue les deux à la lecture. **Pas de migration destructive** : les anciens specs restent lisibles via l'adaptateur ; ils sont réécrits en `slots` seulement à la prochaine (re)validation.

**Définition du « terminé » (étape 3)** : un `dashboard_specs` créé avant cette annexe (format plat) se **régénère** sans réappeler Mistral et produit le même dashboard qu'avant. Un nouveau spec est persisté en `slots`.

## 7. Étape 4 — Capture des templates & mapping slot→clé param

**Objectif** : chaque nouveau `viz_type` proposable a son template figé et son mapping de slots.

- Pour chaque `viz_type` ajouté à la palette (au-delà des 6 d'origine) : appliquer la **méthode §3.2 du Module 12** sur l'image `SUPERSET_MIN_VERSION` — construire un exemplaire à la main, l'ouvrir/sauver dans l'UI (pour peupler `query_context`), `GET /api/v1/chart/{id}`, transformer `params`+`query_context` en template à trous (placeholders **uniquement sur les contrôles de données**). Déposer dans `services/superset_templates/`.
- Renseigner `SLOT_TO_PARAM_KEY[viz_type]` : mapping slot logique → clé réelle du `params`/`query_context` (ex. `pie: {metric: "metric", groupby: "groupby"}`). **Confirmé à la capture**, pas deviné.
- `build_chart_payload` (étendu, `superset_publish.py`) : part du template figé (**copie profonde**), n'injecte que les slots via `SLOT_TO_PARAM_KEY`, laisse **tout le reste intact** (style figé). Un slot non mappé est ignoré (garde-fou, pas d'écriture aveugle). Miroir minimal des colonnes/metrics dans `query_context.queries`.

**Définition du « terminé » (étape 4)** : générer un `bubble_v2` et un `funnel` (types nouveaux) produit dans Superset des graphiques corrects, correctement stylés (le style provient du template), pilotés uniquement par les colonnes choisies. Regénérer met à jour sans dupliquer. Les 6 types d'origine produisent un résultat identique à avant (non-régression).

## 8. Modèle de données

- **`dashboard_specs`** (Module 12, **étendue de façon additive**) : le JSONB `indicators` accepte désormais soit l'ancien format plat, soit `{title, viz_type, slots}`. Ajouter `contract_version`. **Aucune colonne supprimée, aucune migration destructive.** Migration Alembic = ajout de `contract_version` avec défaut `"flat"`.
- Aucun autre modèle modifié. `superset_publications`, `MedallionDataset`, `SupersetInstance` : **lus**, pas touchés.

## 9. Roadmap de construction

1. **Étape 1** — Dépôt `chart_catalog.json`, extension `gold_profile.py` (drapeaux + `satisfies`), `build_capability_sheet`. Démo = §4.
2. **Étape 2** — Modèles `slots`, prompt piloté par la fiche, `validate_indicator`. Démo = §5.
3. **Étape 3** — Adaptateur `flat_to_slots`, `contract_version`, non-régression des specs persistés. Démo = §6.
4. **Étape 4** — Capture templates + `SLOT_TO_PARAM_KEY` + `build_chart_payload` data-only. Démo = §7.

Ordre strict : on ne valide (2) que ce que le catalogue expose (1) ; on ne construit (4) que ce qui est validé (2) et rétrocompatible (3). À chaque étape : incréments visibles, commits clairs, démo.

## 10. Hors périmètre (assumé)

- **Détecteurs géo/graphe/hiérarchie** (`is_geo_*`, `is_node_id`, `is_hierarchy_*`) : non implémentés en v1 → Tier 3 hors jeu automatiquement. À ouvrir **sur cas d'usage client réel**, type par type.
- **Types `legacy`/`excluded`** (`mapbox`, `bubble`, `handlebars`, `compare`) : jamais proposés.
- **Génération de style par l'IA** : hors périmètre par principe. Le style reste dans les templates.
- **Multi-agrégation avancée, filtres adhoc, post-processing** dans les slots : non couverts en v1 (agrégation simple de la liste blanche uniquement).

## 11. Ce que tu ne dois PAS faire

- Ne recrée pas `gold_profile.py`, `indicator_suggest.py`, `superset_publish.py` : **étends-les**.
- Ne dépose pas `catalog_contract.py` comme module actif : intègre sa logique.
- Ne supprime aucune colonne de `dashboard_specs`, ne réécris aucun spec existant en masse.
- Ne laisse aucune liste blanche de `viz_type`/agrégation en dur hors du catalogue.
- N'envoie jamais de paramètre de style dans le prompt IA.
