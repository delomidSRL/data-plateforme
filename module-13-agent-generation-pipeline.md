# Module 13 — Agent de génération de pipeline (langage naturel → projet médaillon)

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et des Modules 2 (Sources & introspection), 3 (Médaillon), 9 (Propriété), 10 (Aperçu canvas), 11 (Restitution Superset) et **12 (Suggestion d'indicateurs & dashboard)**. Construis **strictement dans l'ordre des étapes** (§7), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** sur les modules existants (0-12).

---

## 0. Vision & ordre de dépendance

Aujourd'hui, construire un projet médaillon reste un travail manuel de bout en bout : l'engineer introspecte les sources, crée ses datasets bronze un à un, écrit ses SELECT silver, modélise son gold, déclare ses tests, publie, puis génère son tableau de bord (Module 12). Chaque brique est déterministe et solide — mais l'assemblage est répétitif, et le point de départ (« quelles tables correspondent à ce que le métier demande ? ») repose entièrement sur sa connaissance du schéma source.

Ce module ajoute la couche manquante : **un agent qui part de l'objectif métier exprimé en clair** — *« ce projet est connecté à la base de la pharmacie ; je veux un tableau de bord sur la consommation annuelle des médicaments par DCI »* — et qui **propose un projet médaillon complet** : les tables sources pertinentes, les datasets bronze, le SQL des modèles silver, les agrégats gold, les tests dbt par couche, et le tableau de bord final. L'engineer **valide et ajuste** ce plan ; ensuite seulement, la chaîne déterministe existante (build → run → publish → dashboard) s'exécute.

**Parti pris central : l'agent planifie, la plateforme construit. Un prompt → un plan → une validation → une exécution déterministe.** Mistral émet un **plan de projet contraint** (JSON fermé, validé contre le schéma réellement introspecté). Ce sont les endpoints existants des Modules 3, 11 et 12 qui exécutent — création de datasets, build dbt, dépôt de DAG, publication Superset, génération de dashboard. L'IA ne touche jamais un système externe ; elle remplit des structures que le code déterministe consomme. Aucun nouveau chemin d'écriture vers Airflow, dbt ou Superset n'est créé par ce module.

**Parti pris de risque différencié : la friction de validation est proportionnelle au risque réel de chaque couche.**
- **Bronze** : vocabulaire fermé du Module 3 (source, objet, mode, clé incrémentale). L'IA choisit parmi des tables réelles introspectées — hallucination impossible par construction. Validation **en bloc**.
- **Gold** : vocabulaire fermé du Module 12 (`metric_column`, `aggregation`, `dimension_columns`, `time_column`), compilé en `SELECT ... GROUP BY` par un builder à templates. Aucun SQL libre. Validation **en bloc**.
- **Tests dbt** : vocabulaire fermé (`not_null`, `unique`, `accepted_values`, `relationships`), colonnes validées contre le schéma réel. Validation **en bloc**.
- **Silver** : le seul endroit où l'IA écrit du **SQL libre** (jointures, filtres, normalisation). C'est le point de risque — et donc le point de contrôle : **chaque SQL silver doit être individuellement ouvert, prévisualisé et approuvé** avant que le build ne le franchisse.

**Parti pris de gate hybride : un plan global, un build séquentiel avec arrêts ciblés.** L'engineer voit **tout le plan sur un seul écran** (vue d'ensemble, ajustable), le valide **une fois**, et la chaîne démarre. Bronze, gold et tests passent sans arrêt. Dès qu'un modèle silver dont le SQL n'a pas encore été approuvé est atteint, la chaîne **s'arrête et attend** : l'engineer ouvre le SQL, consulte le preview dbt (Module 3) et l'aperçu de données (Module 10), puis clique « Approuver ce SQL ». Un SQL déjà approuvé depuis l'écran de plan ne provoque aucun arrêt. *Fluide partout où l'IA ne peut pas se tromper, arrêt obligatoire exactement là où elle peut.*

**Parti pris de résolution d'intention en deux passes, avec annotation à la demande.** L'agent tente d'abord un mapping automatique intention → tables sur les schémas introspectés (noms de tables, colonnes, types, stats). S'il échoue ou doute, il **ne devine pas** : l'UI ouvre un **panneau d'annotation** listant les tables candidates et leurs colonnes, où l'engineer explique en clair ce que chaque élément signifie (ex. `T_DISP_01` = « dispensations de médicaments », `C_PROD` = « code produit »). Ces descriptions sont **persistées au niveau de la source** (`semantic_annotations`) et réinjectées au prompt — le mapping s'améliore avec l'usage, sans corvée d'annotation massive : **le corpus sémantique se construit par l'échec, jamais par obligation**.

**Parti pris de contrat persisté.** Le plan validé (mapping, datasets, SQL silver approuvés, gold, tests) est **persisté** dans `pipeline_plans`, sur le modèle de `dashboard_specs` (Module 12) et du `column_mapping` (Module 6). Rejouer / reprendre un plan interrompu est déterministe et **ne réappelle jamais Mistral**. Re-solliciter l'IA est une action explicite distincte.

**Parti pris d'hygiène de la donnée.** Le prompt de mapping et de planification reçoit **schémas + statistiques agrégées + annotations utilisateur** — **jamais de lignes brutes** (même règle que le Module 12). Les annotations sont du texte saisi par l'engineer, éditable et supprimable.

**Parti pris de non-régression.** Le module est purement additif : un projet créé à la main continue de fonctionner à l'identique ; l'agent produit des `MedallionDataset` **ordinaires** — une fois le plan exécuté, le projet est indiscernable d'un projet construit manuellement (même canvas, mêmes runs, même cycle de vie « à redéployer »).

**Positionnement** : ce module est un agent **génératif/scaffolding** (langage naturel → projet). Il est distinct du futur **DataTrust Agent** (diagnostic/remédiation : tests, logs, pannes). Les deux consommeront le même socle IA.

**Prérequis** : Modules 0, 1, 2, 3, 9, 10 terminés ; **Modules 11 et 12 requis** pour le chaînage jusqu'au dashboard (sans eux, l'agent s'arrête après le run gold) ; **socle IA requis** (`get_ai_config()`, `services/ai_client.py`, `GET /api/ai/health`). Ce module ajoute **deux tables applicatives** (`semantic_annotations`, `pipeline_plans`), trois services et un panneau frontend ; il **n'étend aucun chemin d'écriture existant** — il les appelle.

---

## 1. Stack technique (rappel & ajouts)

**Aucune dépendance nouvelle.** Tout est déjà présent (Python 3.12, FastAPI async, SQLAlchemy 2.x, Alembic, Pydantic v2).
- **Client IA** : `services/ai_client.py` (socle) — `chat_completion(messages, ...)`. Consommé, pas recréé.
- **Introspection & profils** : `services/connections.py` + l'introspection du Module 2 (tables, colonnes, types) enrichie des stats légères façon `gold_profile.py` (Module 12) appliquées aux **tables sources** : cardinalité, min/max, taux de null, échantillon de valeurs distinctes à faible cardinalité — jamais de lignes complètes.
- **Exécution** : endpoints existants `/api/medallion/projects` — création projet/datasets, `preview`, `build`, `run` (Module 3) ; `publish` (Module 11) ; `generate-dashboard` (Module 12). L'orchestrateur du §6 les appelle en interne (fonctions de service, pas de HTTP loopback).
- **Aperçu de données** : mécanique du Module 10 réutilisée pour l'aperçu du résultat d'un SQL silver avant approbation (exécution en lecture, LIMIT strict, timeout court).
- **Migrations Alembic** : deux tables nouvelles — voir §8.

---

## 2. Conventions transverses (héritées)

- **Secrets** : clé Mistral en `.env` (socle), jamais en base, jamais renvoyée, jamais logguée. Credentials warehouse résolus via `data_sources` / Fernet, comme partout.
- **Sortie IA fermée** : chaque réponse de Mistral (mapping, plan, SQL silver, tests) est validée par un schéma Pydantic v2 strict ; tables/colonnes vérifiées contre l'introspection réelle ; agrégations, modes bronze, types de tests en **listes blanches**. Hors cadre → rejet + message lisible, jamais transmis au builder.
- **Le SQL silver proposé n'est jamais exécuté en écriture sans approbation** : avant approbation, il ne sert qu'au `preview` (rendu dbt, sans run) et à l'aperçu **en lecture** (LIMIT, timeout). Le build dbt ne compile que des SQL au statut `approved`.
- **Idempotence** : reprendre un plan interrompu reprend exactement où il s'était arrêté (statuts par étape dans `pipeline_plans`) ; relancer une étape déjà faite ne duplique rien (les endpoints sous-jacents sont déjà idempotents).
- **Erreurs** : messages lisibles, jamais de stack trace. Cas explicites — Mistral injoignable/lent, réponse non parsable, mapping introuvable, table disparue entre plan et build, échec preview, échec build/run, timeout d'aperçu.
- **Rôles & propriété** : générer un plan et l'exécuter est une **écriture gouvernée par la propriété** (`get_owned_project`, Module 9). Accès non autorisé → 404, pas 403. La consultation d'un plan suit la visibilité projet.
- **Annotations** : rattachées à la `data_source`, éditables/supprimables par tout engineer ayant accès à la source ; texte libre, jamais interprété comme du code ; envoyées au prompt telles quelles.
- **Zéro régression** : aucun modèle existant modifié ; les datasets créés par l'agent sont des `MedallionDataset` ordinaires.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / `--text #1D252D` / `--text-muted #5B6774` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, IDs / noms d'objets / colonnes / SQL en **JetBrains Mono**. Focus clavier visible, `prefers-reduced-motion` respecté.

---

## 3. Étape 1 — Annotations sémantiques des sources (le socle de compréhension)

### 3.1 Objectif
Donner un endroit **persistant, rattaché à la source**, où décrire en clair ce que signifient tables et colonnes — alimenté à la demande (quand le mapping échoue) ou volontairement (depuis l'écran Sources).

### 3.2 Modèle `SemanticAnnotation`
`id`, `data_source_id` (FK), `table_name`, `column_name` (nullable — null = annotation de table), `description` (texte libre), `created_by` (FK `users`), `created_at`, `updated_at`. Contrainte d'unicité `(data_source_id, table_name, column_name)`.

### 3.3 Endpoints (`/api/sources/{id}/annotations`)
- `GET` — liste des annotations de la source (lecture selon visibilité source).
- `PUT` — upsert **en lot** : `[{ table_name, column_name?, description }]`. Écriture `engineer`.
- `DELETE /{annotation_id}` — suppression unitaire.

### 3.4 Frontend
- **Écran Sources (Module 2)** : dans la vue d'introspection d'une source, chaque table/colonne gagne un champ « Description » inline (icône crayon, saisie rapide, sauvegarde par lot). Une table/colonne annotée porte un badge discret.
- Le **panneau d'annotation du Module 13** (§4.5) réutilise ce même composant — une seule implémentation.

### 3.5 Définition du « terminé » (étape 1)
1. J'annote `T_DISP_01` = « dispensations de médicaments » et `C_PROD` = « code produit » depuis l'écran Sources ; les annotations sont persistées et rechargées.
2. L'upsert en lot met à jour sans dupliquer ; la suppression retire l'annotation.
3. Les annotations sont visibles sur l'introspection (badge) ; une source sans annotation s'affiche exactement comme avant.
4. Aucun secret manipulé ; visibilité/écriture conformes aux rôles.

---

## 4. Étape 2 — Résolution d'intention → tables (mapping en deux passes)

### 4.1 Objectif
Depuis une instruction en langage naturel et les sources connectées au projet, obtenir un **mapping validé** : quelles tables sont pertinentes, quel rôle joue chacune, quelles colonnes portent la mesure, les dimensions, le temps.

### 4.2 Profilage des sources (`services/source_profile.py`, nouveau)
Pour chaque source connectée au projet : introspection (Module 2) + stats légères par colonne (cardinalité, min/max, taux de null, valeurs distinctes si faible cardinalité) + **annotations existantes** (§3). Sortie : un profil compact par table. **Jamais de lignes brutes.** Si le nombre de tables est grand, un pré-filtre lexical côté code (score de similarité nom/annotation vs termes de l'instruction) réduit le profil envoyé au prompt (plafond configurable, ex. 40 tables).

### 4.3 Passe 1 — mapping automatique (`services/intent_mapping.py`, nouveau)
Prompt = instruction utilisateur + profils §4.2 + consigne de sortie JSON stricte. Sortie attendue :
```json
{ "status": "resolved" | "partial" | "unresolved",
  "tables": [
    { "table": "public.dispensations", "role": "fact",
      "confidence": 0.92,
      "columns": { "measure": ["quantite"], "temporal": ["date_disp"],
                   "dimension": [], "join_keys": ["code_produit"] } },
    { "table": "public.medicaments", "role": "reference",
      "confidence": 0.88,
      "columns": { "dimension": ["dci"], "join_keys": ["code"] } }
  ],
  "unresolved": [ { "need": "table des dispensations", "candidates": ["T_DISP_01", "T_MVT_02"] } ] }
```
**Validation immédiate** : chaque table/colonne citée **existe dans l'introspection** ; rôle et catégories en listes blanches ; sinon l'entrée est écartée (log interne). Seuil de confiance configurable (`PIPELINE_AGENT_MIN_CONFIDENCE`, défaut 0.7) : en dessous, la table bascule en `unresolved`.

### 4.4 Repli — panneau d'annotation ciblé
Si `status ≠ resolved` : l'UI ouvre le panneau (§4.5). À la sauvegarde des descriptions, **passe 2** : re-mapping avec les annotations réinjectées. Boucle bornée à **3 itérations** ; au-delà → état `mapping_failed` explicite (« je n'ai pas trouvé de tables correspondant à ton objectif — précise les descriptions ou reformule »), **jamais** de mapping silencieusement faux.

### 4.5 Frontend — panneau de mapping
- Zone d'instruction (texte libre, ex. *« tableau de bord sur la consommation annuelle des médicaments par DCI »*) + bouton **« Analyser les sources »**.
- Résultat : tables retenues avec rôle, confiance et colonnes clés, badgées `résolu` / `incertain` ; l'engineer peut **retirer** une table ou **forcer** l'ajout d'une table listée.
- Si incertain : liste des tables candidates avec leurs colonnes et un champ « ça veut dire quoi ? » par ligne (composant du §3.4). Annotations **existantes pré-remplies et badgées « existante »** — jamais injectées silencieusement. Bouton **« Relancer l'analyse »**.
- États : chargement (appel IA), `mapping_failed`, non-propriétaire (action masquée + 404 API).

### 4.6 Endpoints (`/api/medallion/projects/{pid}/agent`)
- `POST /map-intent` — corps `{ instruction }`. Profile, appelle Mistral, renvoie le mapping validé + les `unresolved`. Écriture propriétaire (crée/rafraîchit le `pipeline_plan` en statut `mapping`).
- `POST /remap` — relance avec les annotations à jour (itération bornée).

### 4.7 Définition du « terminé » (étape 2)
1. Sur une base aux noms parlants (`dispensations`, `medicaments.dci`), l'instruction pharma produit un mapping correct en une passe, chaque table/colonne citée existant réellement.
2. Sur une base aux noms cryptiques (`T_DISP_01.C_PROD`), la passe 1 renvoie `partial` ; le panneau liste les candidats ; j'annote deux tables ; le re-mapping aboutit.
3. Les annotations saisies sont persistées sur la **source** : un second projet sur la même base les retrouve pré-remplies, badgées « existante ».
4. Trois itérations sans succès → `mapping_failed` lisible, jamais de mapping inventé. Mistral injoignable → erreur claire, non bloquante pour le reste de la plateforme.
5. Aucune ligne brute envoyée à Mistral ; la clé n'apparaît nulle part.

---

## 5. Étape 3 — Plan de projet contraint (bronze / silver / gold / tests)

### 5.1 Objectif
Depuis le mapping validé, produire un **plan complet et éditable** du projet médaillon, affiché sur un seul écran.

### 5.2 Génération du plan (`services/pipeline_plan.py`, nouveau)
Prompt = instruction + mapping validé + profils des tables retenues + consigne de sortie JSON stricte, en **quatre sections au niveau de contrainte différencié** :

- **`bronze`** (vocabulaire fermé Module 3) : par table retenue — `source_object`, `mode` (`full | incremental`), `incremental_key` (doit exister et être temporelle/séquentielle). Validation : objet existe, mode en liste blanche, clé existe.
- **`silver`** (SQL libre, statut `draft`) : par modèle — `name`, `upstreams` (datasets bronze du plan), `sql` (le SELECT proposé : jointures, filtres, normalisation — ex. jointure dispensations × médicaments, normalisation de la casse DCI), `rationale` (une phrase : pourquoi ce modèle). Validation structurelle seulement à ce stade : upstreams cohérents (couche inférieure), tables référencées dans le SQL ∈ lignée déclarée (parsing léger des `ref()`/sources ; un SQL citant une table hors lignée est rejeté). **Aucun SQL silver n'est marqué `approved` à la génération.**
- **`gold`** (vocabulaire fermé Module 12) : par mart — `name`, `upstreams`, et l'agrégat en vocabulaire fermé : `metric_column`, `aggregation` (liste blanche), `dimension_columns`, `time_column`, `time_grain` (`year | month | day`). Un builder déterministe (`services/gold_builder.py`, nouveau) compile ce vocabulaire en `SELECT ... GROUP BY` — template, pas de SQL IA. Ex. : `SUM(quantite)` par `dci` par `year(date_disp)`.
- **`tests`** (vocabulaire fermé dbt) : par dataset — liste de `{ column, test }` avec `test ∈ { not_null, unique, accepted_values, relationships }` (+ paramètres fermés : `values` pour accepted_values, `to`/`field` pour relationships, cibles ∈ plan). Colonnes validées contre le schéma prévu de la couche. **Aucun test en SQL libre en v1.**
- **`dashboard`** : simple intention transmise au Module 12 (le contrat d'indicateurs reste produit et validé par le flux Module 12 existant, enrichi de l'instruction — voir §6.4).

Toute entrée invalide est écartée (log interne) ; un plan sans aucun gold valide → `plan_failed` + message.

### 5.3 Persistance (`pipeline_plans`, §8)
Le plan validé est écrit dans `pipeline_plans` avec un statut global et un statut par élément (notamment `draft | approved` pour chaque SQL silver). C'est **ce contrat** — pas la sortie brute de Mistral — qui est exécuté.

### 5.4 Frontend — écran de plan (vue d'ensemble)
Un panneau plein écran (ou latéral large) présentant le plan en quatre sections :
- **Bronze** : liste des datasets proposés (table, mode, clé incrémentale) — éditable inline, retirable.
- **Silver** : par modèle, le SQL en éditeur mono avec badge **`brouillon IA — approbation requise`** + le `rationale`. Boutons **« Prévisualiser »** (preview Module 3 sans run), **« Aperçu des données »** (Module 10, lecture LIMIT) et **« Approuver ce SQL »** (passe au statut `approved`, badge vert). Le SQL reste éditable ; toute édition après approbation repasse en `draft`.
- **Gold** : par mart, l'agrégat lisible en clair (« SUM(quantite) par dci par année ») + le SQL compilé par le builder en lecture seule (transparence).
- **Tests** : liste par dataset, cases à cocher inclure/exclure, paramètres éditables dans les listes fermées.
- Barre d'action : **« Valider le plan et construire »** (déclenche §6) — actif dès que le plan contient au moins bronze + gold valides (les silver peuvent rester `draft` : ils arrêteront le build à leur tour, §6.2).

### 5.5 Endpoints (`/api/medallion/projects/{pid}/agent`)
- `POST /plan` — génère le plan depuis le mapping (écriture propriétaire, statut `planned`).
- `GET /plan` — état courant du plan (lecture, visibilité Module 9).
- `PATCH /plan` — ajustements de l'engineer (retraits, éditions, approbations de SQL silver — chaque approbation trace `approved_by` + horodatage).
- `POST /replan` — re-sollicite Mistral (action explicite ; le plan courant est remplacé après confirmation).

### 5.6 Définition du « terminé » (étape 3)
1. Depuis le mapping pharma validé, « Générer le plan » produit : 2 bronze (dispensations, medicaments), 1 silver (jointure + normalisation DCI) badgé `brouillon IA`, 1 gold (« SUM(quantite) par dci par année ») dont le SQL compilé est visible, et des tests (`not_null` sur dci, `relationships` silver→référence, `unique` sur la clé du gold).
2. Un SQL silver citant une table hors lignée, un `viz`/agrégat/test hors liste blanche ou une colonne inexistante est écarté avant affichage ; l'engineer ne voit que du valide.
3. J'édite un SQL silver approuvé → il repasse en `draft`. J'approuve après preview + aperçu → badge vert, traçé (`approved_by`, date).
4. Le plan ajusté est persisté ; recharger la page restitue l'état exact. « Replan » demande confirmation avant d'écraser.
5. Le gold est compilé par le builder déterministe — aucun SQL gold généré par Mistral. Zéro régression sur un projet manuel.

---

## 6. Étape 4 — Exécution gatée (le build séquentiel à arrêts ciblés)

### 6.1 Objectif
Exécuter le plan validé par la **chaîne déterministe existante**, avec un arrêt obligatoire sur chaque SQL silver non approuvé, jusqu'au tableau de bord.

### 6.2 Orchestration (`services/pipeline_execute.py`, nouveau)
Machine à états persistée dans `pipeline_plans.execution_state`, étapes strictement ordonnées :
1. **`create_datasets`** — crée les `MedallionDataset` bronze/silver/gold + tests via la logique CRUD du Module 3 (fonctions de service internes). Les datasets créés sont **ordinaires** (canvas, lignée, panneau latéral : tout fonctionne).
2. **`gate_silver`** — pour chaque silver au statut `draft` : la machine passe en `waiting_approval` et **s'arrête**. L'UI amène l'engineer sur ce SQL (preview + aperçu + « Approuver »). À l'approbation, l'exécution **reprend automatiquement** au point exact. Les silver déjà `approved` sont franchis sans arrêt.
3. **`build`** — `build` du Module 3 (projet dbt + connexions + dépôt DAG). 
4. **`run`** — `run` du Module 3 ; échec de test dbt = run en échec (comportement standard), l'exécution s'arrête en `run_failed` avec lien vers les logs.
5. **`publish`** — publication du/des gold en datasets Superset (Module 11).
6. **`dashboard`** — suggestion d'indicateurs (Module 12) **enrichie de l'instruction initiale** (transmise au prompt du Module 12 comme contexte d'intention) ; le panneau de validation du Module 12 s'ouvre normalement — son gate existant reste inchangé ; à la validation, génération du dashboard `dp_<project>` et retour de l'URL.
Chaque étape trace début/fin/erreur ; une erreur met l'exécution en échec **à cette étape**, reprenable après correction (« Reprendre » relance l'étape échouée, les précédentes ne sont pas rejouées).

### 6.3 Endpoints (`/api/medallion/projects/{pid}/agent`)
- `POST /execute` — démarre/reprend l'exécution du plan (écriture propriétaire). Refus lisible si le plan n'est pas en statut exécutable.
- `GET /execution` — état de la machine (étape courante, arrêts en attente, erreurs, liens : runs, dataset publié, dashboard).
- `POST /silver/{dataset_id}/approve` — approuve un SQL silver **pendant** l'exécution (équivalent au PATCH du plan, mais relance la machine).

### 6.4 Frontend — stepper d'exécution
Un stepper vertical (comme le « Build & déployer » du Module 3) : Datasets → Silver (n à approuver) → Build → Run → Publication → Dashboard. Chaque étape : statut (à faire / en cours / arrêt-approbation / OK / échec), durée, lien contextuel (logs de run, SQL à approuver, URL dashboard). L'arrêt silver affiche le SQL, le preview, l'aperçu et le bouton d'approbation **dans le stepper** — pas de navigation. À la fin : **« Tableau de bord généré ✅ »** + « Ouvrir dans Superset ↗ ».

### 6.5 Définition du « terminé » (étape 4)
1. Plan pharma validé (silver en `draft`) → « Construire » crée les datasets, s'arrête sur le SQL silver ; j'ouvre preview + aperçu, j'approuve ; la chaîne repart seule : build, run (tests verts), publication, panneau d'indicateurs Module 12 pré-orienté « consommation annuelle par DCI », génération, URL du dashboard.
2. Si j'avais approuvé le SQL depuis l'écran de plan, l'exécution va de bout en bout **sans aucun arrêt** silver.
3. Un échec de test dbt arrête l'exécution en `run_failed` avec logs ; je corrige le SQL silver (repasse `draft` → approbation) ; « Reprendre » rejoue depuis le build, sans recréer les datasets.
4. Le projet résultant est indiscernable d'un projet manuel : canvas, lignée, runs, « à redéployer », tout le cycle Module 3 fonctionne. Le supprimer suit les règles existantes.
5. Aucun appel Mistral pendant l'exécution (le plan persisté suffit). Un non-propriétaire ne peut ni exécuter ni approuver (masqué + 404).

---

## 7. Roadmap de construction

1. **Étape 1 — Annotations sémantiques** : `SemanticAnnotation`, endpoints `/api/sources/{id}/annotations`, champs de description dans l'écran Sources. Démo = §3.5.
2. **Étape 2 — Mapping d'intention** : `source_profile.py`, `intent_mapping.py` (deux passes, itérations bornées), endpoints `map-intent` / `remap`, panneau de mapping + annotation ciblée. Démo = §4.7.
3. **Étape 3 — Plan contraint** : `pipeline_plan.py`, `gold_builder.py`, table `pipeline_plans`, écran de plan (4 sections, approbation SQL silver), endpoints `plan` / `replan` / PATCH. Démo = §5.6.
4. **Étape 4 — Exécution gatée** : `pipeline_execute.py` (machine à états, arrêts silver, reprise), endpoints `execute` / `execution` / `approve`, stepper, chaînage Modules 3 → 11 → 12. Démo = §6.5.

Construire strictement dans cet ordre : on ne mappe (2) pas sans pouvoir annoter (1) ; on ne planifie (3) pas sans mapping ; on n'exécute (4) qu'un plan persisté. À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 8. Modèle de données (récapitulatif)

- **`semantic_annotations`** (nouvelle) — `id`, `data_source_id` (FK), `table_name`, `column_name` (nullable), `description`, `created_by` (FK `users`), `created_at`, `updated_at`. Unicité `(data_source_id, table_name, column_name)`. Rattachée à la **source** : réutilisée entre projets et, à terme, par le Module 12.
- **`pipeline_plans`** (nouvelle) — le **contrat de projet validé** : `id`, `project_id` (FK, unicité — un plan actif par projet), `instruction` (texte), `mapping` (JSONB — sortie §4.3 validée), `plan` (JSONB — sections bronze/silver/gold/tests, avec par silver : `sql`, `status draft|approved`, `approved_by`, `approved_at`), `status` (`mapping | planned | executing | waiting_approval | done | mapping_failed | plan_failed | run_failed`), `execution_state` (JSONB — machine §6.2), `created_by`, `created_at`, `updated_at`.

Les modèles existants (`MedallionProject`, `MedallionDataset`, `MedallionRun`, `DataSource`, `superset_publications`, `dashboard_specs`) **ne changent pas** : ce module les lit et les alimente par les chemins existants.

---

## 9. Définition du « terminé » global

Un engineer ouvre son projet médaillon connecté à la base de la pharmacie et écrit : *« je veux un tableau de bord sur la consommation annuelle des médicaments par DCI »*. L'agent profile les sources (schémas + stats + annotations, jamais de lignes brutes), identifie les tables pertinentes — et si les noms sont cryptiques, demande à l'engineer ce qu'ils signifient, en persistant ses réponses sur la source pour tous les projets futurs. Il propose alors un plan complet sur un seul écran : datasets bronze en vocabulaire fermé, SQL silver brouillonnés et badgés « approbation requise », agrégats gold compilés par un builder déterministe, tests dbt en vocabulaire fermé. L'engineer ajuste, valide une fois ; la chaîne déterministe s'exécute — et s'arrête exactement sur chaque SQL silver non encore approuvé, preview et aperçu de données à l'appui, avant de reprendre seule jusqu'au run, à la publication Superset et au tableau de bord généré via le Module 12. Le projet obtenu est un projet médaillon ordinaire, indiscernable d'un projet manuel. Rejouer ou reprendre ne réappelle jamais Mistral ; l'IA n'a jamais écrit directement dans dbt, Airflow ou Superset ; aucun secret n'a circulé en clair ; et un projet construit à la main continue de tourner exactement comme avant.

---

## 10. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Tests custom SQL** : autoriser Mistral à brouillonner des tests singuliers (SQL libre) suivrait exactement le régime du silver — badge `draft` + approbation individuelle. Porte naturelle, à ouvrir sur demande réelle.
- **Annotations consommées par le Module 12** : injecter `semantic_annotations` dans le profil de suggestion d'indicateurs améliorerait titres et choix de dimensions — même table, deuxième consommateur, zéro migration.
- **Enrichissement du plan** : proposer aussi un nœud « Calcul ML » (Module 4) quand l'intention le suggère (prévision, anomalies) — le vocabulaire par objectif du Module 4 est déjà fermé.
- **Multi-instruction / itération conversationnelle** : « ajoute la répartition par région » sur un plan existant = diff de plan plutôt que replan complet. À construire après validation de l'usage réel.
- **DataTrust Agent** : le futur module diagnostic réutilisera le socle IA et pourra lire `pipeline_plans` (l'intention d'origine est un contexte précieux pour interpréter une panne).
- **Pré-filtre sémantique vectoriel** : si les schémas dépassent le plafond du §4.2, remplacer le pré-filtre lexical par pgvector (embeddings des noms + annotations). Ne pas commencer par là.

---

## 11. Décisions d'architecture prises seul (à valider)

- **Annotations rattachées à la source, pas au projet** : réutilisation entre projets et par de futurs modules ; coût = une table de plus, assumé. L'alternative (annotations jetables par plan) condamnerait l'engineer à re-saisir.
- **Boucle de re-mapping bornée à 3 itérations** puis échec explicite : évite les boucles IA coûteuses et les mappings dégradés « pour en finir ». Le chiffre est un défaut configurable.
- **Un plan actif par projet** (unicité `project_id`) : simplifie l'état et l'UX ; l'historique des plans remplacés est hors périmètre v1 (le `replan` écrase après confirmation).
- **Parsing léger des références du SQL silver** (tables citées ∈ lignée) plutôt qu'un parseur SQL complet : garde-fou proportionné ; la vraie validation reste le preview + aperçu + approbation humaine.
- **Le gate du Module 12 reste inchangé en bout de chaîne** : le panneau d'indicateurs s'ouvre normalement (enrichi de l'instruction) plutôt que d'être auto-validé — deux validations humaines distinctes (structure du projet, puis restitution), chacune à son niveau de risque.
- **Orchestration par fonctions de service internes**, pas de HTTP loopback : plus simple, transactionnel, et les permissions sont vérifiées une fois en tête d'exécution (propriétaire du projet).
