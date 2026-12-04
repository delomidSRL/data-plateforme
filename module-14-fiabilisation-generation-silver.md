# Module 14 — Fiabilisation de la génération silver (relations, plan logique, réparation, validation AST, grain, evidence)

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et **du Module 13 (Agent de génération de pipeline)**, dont il étend directement le pipeline silver. Construis **strictement dans l'ordre des étapes** (§8), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien : ce module **étend** les services et le contrat du Module 13, il ne les duplique pas. Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** sur les modules existants (0-13) : un plan généré avant ce module reste rejouable à l'identique.

---

## 0. Vision & ordre de dépendance

Le Module 13 a posé la chaîne « intention → plan contraint → exécution gatée ». Il fonctionne, mais son maillon le plus fragile reste le seul endroit où l'IA écrit du **SQL libre** : la couche **silver** (jointures, filtres, normalisation). Aujourd'hui l'IA reçoit des profils de tables et produit directement un SELECT ; la validation se limite à un parsing léger des références et au preview humain. C'est suffisant pour démarrer, insuffisant pour une plateforme **commerciale déployée sur la machine du client**, où ce SQL s'exécute contre un entrepôt réel.

Ce module **fiabilise la production silver** sans jamais élargir l'autonomie de l'IA. Il ajoute six briques, toutes situées dans la **couche déterministe** ou dans les **contrats de sortie**, jamais dans « plus de liberté donnée au modèle » :

1. **Détection de relations** — le backend calcule les liens réels entre tables (taux de recouvrement) et les fournit à l'IA comme des **faits**, au lieu de la laisser deviner les jointures sur les noms.
2. **Contrat enrichi — evidence & grain** — chaque table mappée porte ses **preuves** (pas un score nu) ; chaque dataset déclare son **grain** (ce que représente une ligne), vérifié contre l'intention.
3. **Génération silver en deux temps** — l'IA produit d'abord un **plan logique** (JOIN / FILTER / NORMALIZATION / OUTPUT), puis le SQL ; l'engineer approuve une intention lisible avant une syntaxe.
4. **Validateur SQL déterministe (AST)** — le SQL silver passe un vrai analyseur syntaxique (SELECT-only, aucune écriture, tables ∈ lignée, colonnes existantes, pas de cross-join accidentel) avant tout affichage ou preview.
5. **Boucle de réparation bornée** — un SQL qui échoue au preview est renvoyé au modèle pour auto-correction (bornée, lecture seule), **avant** le gate humain.

**Parti pris central : on ne rend pas l'IA plus autonome, on rend le déterministe plus fort.** Chaque brique de ce module est soit un **calcul backend** (relations, validateur AST), soit une **contrainte de contrat** (evidence, grain, plan logique), soit une **boucle bornée sur du preview en lecture seule** (réparation). Le gate humain du Module 13 sur le SQL silver reste **exactement** le point de contrôle ; ce module lui donne de meilleurs éléments de décision, il ne le remplace pas.

**Parti pris d'indépendance au modèle.** Aucune de ces améliorations ne dépend du LLM branché. Le validateur AST et la détection de relations sont du déterministe pur ; le plan logique, l'evidence et le grain sont des **contrats de sortie** (schémas Pydantic v2 stricts) ; la réparation est une boucle d'orchestration. Le choix du fournisseur reste piloté par le seul `.env` (`*_BASE_URL`, `*_API_KEY`, `*_MODEL`) — changer Mistral ↔ Qwen ↔ autre n'affecte aucune de ces fonctionnalités. Corollaire à respecter : les prompts restent en **JSON-mode explicite**, jamais dépendants d'un format de function-call propriétaire, pour que le même prompt tienne d'un modèle à l'autre.

**Parti pris de dégradation gracieuse.** Un modèle faible bénéficie quand même de ce module : le validateur AST rattrape son SQL douteux, la détection de relations compense ses jointures approximatives, la réparation corrige ses premiers jets. Un bon modèle en profite davantage, mais aucune brique ne casse avec un modèle moyen.

**Parti pris de non-régression & contrat rétrocompatible.** Les champs ajoutés au `mapping` et au `plan` (evidence, grain, plan logique) sont **optionnels** : un `pipeline_plan` persisté avant ce module se relit et se rejoue sans eux. Les datasets produits restent des `MedallionDataset` ordinaires. Aucun chemin d'écriture existant n'est étendu.

**Positionnement.** Ce module reste dans le périmètre **génératif/scaffolding** du Module 13. Il ne recouvre pas le futur **DataTrust Agent** (diagnostic/remédiation), même si le validateur AST et la détection de relations lui seront réutilisables.

**Prérequis** : **Module 13 terminé** (annotations sémantiques, mapping, plan contraint, exécution gatée, table `pipeline_plans`) ; Modules 2 (introspection), 3 (médaillon, preview), 9 (propriété), 10 (aperçu) ; socle IA (`services/ai_client.py`, `get_ai_config()`). Ce module ajoute **une table applicative** (`source_relationships`, cache recalculable), **deux services** (`sql_validator.py`, `relationship_detect.py`), étend **trois services existants** (`source_profile.py`, `intent_mapping.py`, `pipeline_plan.py`) et la machine d'exécution (`pipeline_execute.py`), plus des ajouts frontend ciblés sur les écrans de mapping et de plan.

---

## 1. Stack technique (rappel & ajout)

- **Une seule dépendance nouvelle : `sqlglot`** (parseur/AST SQL Python, multi-dialecte, licence permissive, sans binaire natif). Justifiée : c'est le cœur du validateur déterministe §6 ; aucun autre composant de la plateforme ne sait analyser un AST SQL. Épinglée dans `requirements`, dialecte configurable par type de warehouse.
- **Client IA** : `services/ai_client.py` (socle) — `chat_completion(messages, ...)`. Consommé, pas recréé. **Aucune** variable `.env` nouvelle.
- **Introspection & profils** : `services/source_profile.py` (Module 13) étendu du calcul relationnel (§4) et de l'evidence déterministe (§5).
- **Preview & aperçu** : `preview` (Module 3, rendu dbt sans run) et aperçu lecture Module 10 (LIMIT, timeout) — réutilisés tels quels par la boucle de réparation (§7).
- **Migrations Alembic** : **une** table nouvelle (`source_relationships`) + colonnes JSONB déjà existantes de `pipeline_plans` enrichies (aucune migration structurelle sur `pipeline_plans` : les nouveaux champs vivent dans le JSONB `mapping` / `plan`).

---

## 2. Conventions transverses (héritées du Module 13)

- **Secrets** : clé LLM en `.env`, jamais en base, jamais renvoyée, jamais logguée. Credentials warehouse via `data_sources` / Fernet.
- **Sortie IA fermée** : chaque réponse (plan logique silver, evidence, grain) validée par un schéma Pydantic v2 strict ; tables/colonnes vérifiées contre l'introspection réelle ; jointures/fonctions/agrégations en **listes blanches**. Hors cadre → rejet + message lisible, jamais transmis au builder.
- **Hygiène de la donnée** : le prompt reçoit **schémas + statistiques agrégées + annotations + relations agrégées** — **jamais de lignes brutes**. La détection de relations (§4) n'envoie au LLM que des **taux de recouvrement agrégés**, jamais les valeurs comparées.
- **Le SQL silver n'est jamais exécuté en écriture sans approbation** : la réparation (§7) n'opère que sur `preview` (rendu dbt) et aperçu **en lecture** (LIMIT, timeout). Le build dbt ne compile que des SQL au statut `approved`.
- **Rôles & propriété** : toute génération/réparation est une **écriture gouvernée par la propriété** (`get_owned_project`, Module 9). Accès non autorisé → **404, pas 403**. La consultation suit la visibilité projet.
- **Idempotence** : rejouer un plan reprend où il s'était arrêté (statuts `pipeline_plans`) et **ne réappelle jamais le LLM**. La détection de relations est mise en cache (§4.4) ; recalcul explicite uniquement.
- **Erreurs** : messages lisibles, jamais de stack trace. Cas explicites — LLM injoignable/lent, réponse non parsable, plan logique invalide, SQL rejeté par l'AST, réparation épuisée, timeout d'aperçu, table disparue entre plan et build.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / `--text #1D252D` / `--text-muted #5B6774` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, SQL / colonnes / IDs en **JetBrains Mono**. Focus clavier visible, `prefers-reduced-motion` respecté.

---

## 3. Vue d'ensemble du flux enrichi

```
Instruction
    │
    ▼
Profiling sources ──────────────► Détection de relations (#3, déterministe)
(schémas + stats + annotations)          │  taux de recouvrement agrégés
    │                                     ▼
    ▼                          relations candidates (faits)
Mapping d'intention ◄──────────────────────┘
    │  + evidence par table (#16)
    ▼
Plan contraint
    │  + grain par dataset (#8), vérifié vs intention
    ▼
Génération silver EN DEUX TEMPS (#9)
    │  1) plan logique (JOIN/FILTER/NORMALIZATION/OUTPUT)
    │  2) SQL
    ▼
Validateur SQL AST (#10, déterministe) ──rejet──► message lisible
    │  OK
    ▼
Preview dbt (lecture) ──erreur──► Boucle de réparation bornée (#11) ──(max N)──► échec lisible
    │  OK                                │ renvoie l'erreur au modèle, re-valide AST, re-preview
    ▼                                    ▼
Brouillon silver présenté à l'engineer  ◄┘
    │
    ▼
GATE HUMAIN (Module 13, inchangé) : plan logique + SQL + preview + aperçu → « Approuver »
```

Tout ce que ce module ajoute est **en amont** du gate humain du Module 13. Le gate lui-même — ouverture du SQL, preview, aperçu, bouton « Approuver ce SQL » — n'est pas modifié.

---

## 4. Étape 1 — Détection automatique de relations (#3)

### 4.1 Objectif
Fournir à l'IA les **liens réels** entre tables candidates (relations de type clé étrangère), calculés côté backend, pour qu'elle raisonne sur le modèle de données plutôt que sur la ressemblance des noms de colonnes.

### 4.2 Calcul (`services/relationship_detect.py`, nouveau)
Sur l'ensemble des tables candidates issues du pré-filtre/mapping (pas sur tout le schéma — coût maîtrisé) :
- Pour chaque **paire de colonnes** typologiquement compatibles (mêmes familles de types, cardinalités plausibles), estimer le **taux de recouvrement** : proportion des valeurs distinctes de la colonne « enfant » présentes dans la colonne « parent », **par échantillonnage** (`LIMIT` sur les distinctes, seuil de lignes configurable) — jamais de scan intégral, jamais de lignes complètes remontées.
- Un candidat de relation est retenu au-dessus d'un **seuil de recouvrement configurable** (`REL_MATCH_THRESHOLD`, défaut 0.90) et produit :
  ```json
  { "child": "public.dispensations.code_produit",
    "parent": "public.medicaments.code",
    "match_rate": 0.987,
    "distinct_child": 812, "distinct_parent": 840,
    "confidence": 0.96,
    "basis": "value_overlap_sampled" }
  ```
- **Garde-fous de coût** : plafond du nombre de paires testées (`REL_MAX_PAIRS`, défaut configurable) ; priorité aux paires suggérées par la similarité de noms/annotations ; timeout dur par requête ; exécution en lecture seule.

### 4.3 Injection au prompt
Les relations retenues sont ajoutées au contexte de `intent_mapping.py` et de `pipeline_plan.py` sous forme de **faits agrégés** (uniquement `child`, `parent`, `match_rate`, `confidence` — aucune valeur brute). Le prompt les présente comme des jointures **candidates vérifiées** que l'IA doit privilégier ; une jointure silver contredisant une relation à fort recouvrement est signalée (voir §6.3).

### 4.4 Persistance (cache recalculable — table `source_relationships`, §9)
Attachées à la **`data_source`** (comme `semantic_annotations`), les relations sont **mises en cache** : réutilisées entre projets sur la même source, recalculées uniquement à la demande (bouton « Recalculer les relations ») ou si l'introspection de la source change (empreinte de schéma). C'est un **cache**, pas une source de vérité : sa perte est sans conséquence (recalcul).

### 4.5 Frontend
Dans le panneau de mapping (Module 13, §4.5), sous les tables retenues : une section **« Relations détectées »** listant les jointures candidates (`enfant → parent`, badge `98,7 %`), en lecture. Bouton **« Recalculer les relations »** (propriétaire). Aucune saisie requise — purement informatif et injecté au raisonnement.

### 4.6 Endpoints (`/api/medallion/projects/{pid}/agent`)
- `POST /relationships/recompute` — recalcule et met en cache les relations pour les sources du projet (écriture propriétaire ; 404 sinon).
- `GET /relationships` — relations en cache (lecture, visibilité projet).

### 4.7 Définition du « terminé » (étape 1)
1. Sur la base pharma, le calcul détecte `dispensations.code_produit → medicaments.code` à ~99 % et l'affiche dans le mapping.
2. Le mapping cite cette jointure comme candidate ; un second projet sur la même source la retrouve en cache sans recalcul.
3. Aucune valeur brute ne transite : les logs et le prompt ne contiennent que des taux agrégés. Le calcul respecte le plafond de paires et les timeouts (démontré sur une source à nombreuses tables).
4. Recalcul déclenché à la main et à la détection d'un changement de schéma ; sans changement, le cache sert.

---

## 5. Étape 2 — Contrat enrichi : evidence & grain (#16 + #8)

### 5.1 Objectif
Rendre le plan **décidable et auditable** pour l'engineer : chaque table mappée porte ses **preuves** (pas un score nu) ; chaque dataset déclare son **grain**, dont la cohérence avec l'intention est **vérifiée par le déterministe**.

### 5.2 Evidence par table mappée (#16)
Le schéma de sortie du mapping (Module 13, §4.3) gagne un champ **`evidence`** par table, moitié IA / moitié déterministe :
```json
{ "table": "public.dispensations", "role": "fact", "confidence": 0.94,
  "evidence": {
    "from_model": ["annotation: 'dispensations de médicaments'",
                   "colonne mesure: quantite", "colonne temporelle: date_disp"],
    "from_profile": { "row_count": 1200000, "temporal_range": ["2022-01-03","2026-05-30"],
                      "null_rate_key": 0.0 } } }
```
- **`from_profile`** est **calculé** par `source_profile.py` (row count, plage temporelle réelle, taux de null de la clé) — c'est l'ancre non falsifiable. **`from_model`** est l'argumentaire de l'IA, validé structurellement (chaque colonne citée existe).
- Règle anti-boucle : la confiance affichée à l'engineer est toujours accompagnée d'au moins une preuve `from_profile` ; une table sans ancre déterministe ne peut pas être présentée comme « résolue ».

### 5.3 Grain par dataset (#8)
Le schéma du plan (Module 13, §5.2) gagne un champ **`grain`** par dataset (bronze/silver/gold) — la liste des colonnes qui définissent l'unicité d'une ligne :
```json
{ "layer": "gold", "name": "conso_dci_annuelle",
  "grain": ["dci", "year"],
  "metric_column": "quantite", "aggregation": "SUM",
  "dimension_columns": ["dci"], "time_column": "date_disp", "time_grain": "year" }
```
- **Contrôle de cohérence déterministe (`services/grain_check.py`, nouveau ou intégré à `pipeline_plan.py`)** : le `grain` du gold doit être cohérent avec (`dimension_columns` ∪ dérivé de `time_grain`) ; le `time_grain` doit correspondre à la granularité temporelle **exprimée dans l'instruction** quand elle est explicite (heuristique fermée : « annuel/annuelle » → `year`, « mensuel » → `month`, « quotidien/journalier » → `day`). Divergence → **avertissement bloquant non silencieux** sur l'écran de plan, à lever par l'engineer (ajuster le grain ou confirmer).
- Aucune inférence LLM dans ce contrôle : simple comparaison entre le grain déclaré, l'agrégat gold et un lexique fermé de granularité.

### 5.4 Frontend
- Panneau de mapping : sous chaque table, des **puces d'evidence** (annotation, colonnes clés, `1,2M lignes`, `2022–2026`) plutôt qu'un `0,94` seul.
- Écran de plan : chaque dataset affiche son **grain** en clair (« une ligne par DCI × année ») ; un **badge d'alerte orange** (`--accent`) si le contrôle §5.3 détecte une divergence intention ↔ grain, avec le texte de l'écart (« l'intention est annuelle, le gold agrège par mois »).

### 5.5 Définition du « terminé » (étape 2)
1. Le mapping pharma affiche pour `dispensations` : confiance 0,94 **avec** ses preuves (annotation, `quantite`, `date_disp`, 1,2M lignes, plage 2022–2026), dont au moins une ancre `from_profile`.
2. Le plan déclare le grain de chaque couche ; « SUM(quantite) par dci par année » porte `grain: [dci, year]`.
3. Je force le `time_grain` du gold à `month` : l'écran de plan lève un **avertissement** « intention annuelle, gold mensuel » que je dois résoudre avant de construire.
4. Un plan persisté sans `evidence`/`grain` (créé sous M13) se relit et se rejoue sans erreur (rétrocompat).

---

## 6. Étape 3 — Génération silver en deux temps (#9) & validateur AST (#10)

> Ces deux briques se construisent ensemble : la génération plus riche (#9) **exige** le garde-fou renforcé (#10). Le validateur est livré d'abord (socle), la génération deux-temps ensuite.

### 6.1 Objectif
Faire produire à l'IA un **plan logique** avant le SQL, et soumettre tout SQL silver à un **analyseur syntaxique déterministe** avant tout affichage ou preview.

### 6.2 Plan logique silver (#9) — `services/pipeline_plan.py` étendu
Pour chaque modèle silver, la sortie IA gagne un champ **`logical_plan`** (vocabulaire fermé), produit **avant** le `sql` :
```json
{ "name": "silver_dispensations_dci", "upstreams": ["bronze_dispensations","bronze_medicaments"],
  "logical_plan": {
    "joins": [ { "left": "bronze_dispensations.code_produit",
                 "right": "bronze_medicaments.code", "type": "inner" } ],
    "filters": [ "date_disp IS NOT NULL" ],
    "normalizations": [ "UPPER(TRIM(dci))" ],
    "output": ["date_disp","code_produit","dci","quantite"] },
  "sql": "SELECT ...",
  "grain": ["dispensation_id"],
  "status": "draft" }
```
- **Validation structurelle du plan logique** (Pydantic v2 strict) : `joins.left/right` référencent des colonnes de datasets ∈ lignée ; `type` ∈ liste blanche (`inner|left`) ; `output` ⊂ colonnes disponibles. Une jointure du plan logique **contredisant** une relation détectée à fort recouvrement (§4) est **signalée** (avertissement non bloquant : l'engineer tranche).
- Le `sql` est **cohérent** avec le `logical_plan` : le validateur AST (§6.3) vérifie que les tables/colonnes du SQL correspondent aux datasets/colonnes déclarés dans le plan logique et la lignée. Divergence forte → rejet.

### 6.3 Validateur SQL déterministe (#10) — `services/sql_validator.py` (nouveau, `sqlglot`)
Tout SQL silver passe l'AST **avant affichage et avant preview** :
- **Sécurité** : un seul `SELECT` racine ; **aucune** instruction d'écriture ou DDL (`INSERT/UPDATE/DELETE/MERGE/DROP/ALTER/TRUNCATE/CREATE/GRANT/…`) ; pas de sous-requête d'écriture ; pas de CTE masquant une écriture.
- **Lignée** : toutes les tables/sources référencées ∈ lignée déclarée du modèle (upstreams du plan). Une table hors lignée → rejet (remplace le « parsing léger » du M13 §5.2 par une vérification AST fiable).
- **Schéma** : toutes les colonnes référencées existent dans le schéma prévu des upstreams (introspection). Colonne inexistante → rejet lisible (« colonne `xxx` absente de `bronze_yyy` »).
- **Structure** : détection du **cross-join accidentel** (produit cartésien sans condition de jointure) → rejet ; `GROUP BY` cohérent avec les colonnes non agrégées ; fonctions ∈ liste blanche configurable par dialecte.
- **Résultat** : `{ valid, errors[], referenced_tables[], referenced_columns[] }`. Un SQL invalide n'est **jamais** affiché à l'engineer ni envoyé au preview : il part en réparation (§7) ou remonte un message lisible.
- **Dialecte** : choisi selon le type de warehouse de la source (`sqlglot` multi-dialecte).

### 6.4 Frontend
Écran de plan et stepper d'exécution (Module 13), pour chaque silver :
- Le **plan logique** affiché **au-dessus** de l'éditeur SQL, en clair (« Jointure `dispensations.code_produit = medicaments.code` (inner) · Filtre `date_disp IS NOT NULL` · Normalisation `UPPER(TRIM(dci))` · Sortie : date, code, dci, quantité »).
- Le badge existant `brouillon IA — approbation requise` (M13) est conservé. Les rejets AST éventuels sont déjà résorbés par la réparation (§7) ; si un rejet subsiste, il s'affiche en message lisible dans l'éditeur.

### 6.5 Définition du « terminé » (étape 3)
1. Pour le silver pharma, l'IA produit d'abord le plan logique (jointure + filtre + normalisation DCI + sortie) **puis** le SQL ; l'engineer voit l'intention avant la syntaxe.
2. Un SQL silver contenant un `UPDATE` déguisé, une table hors lignée, une colonne inexistante ou un cross-join sans condition est **rejeté par l'AST** avant affichage, avec message précis.
3. La jointure du plan logique correspond à la relation détectée §4 ; si je la remplace par une jointure improbable, un avertissement apparaît.
4. Le validateur tourne sur le dialecte du warehouse cible ; un `SELECT` légitime complexe (CTE, agrégats) passe sans faux positif.

---

## 7. Étape 4 — Boucle de réparation bornée (#11)

### 7.1 Objectif
Faire corriger au modèle ses propres erreurs de SQL silver **avant** le gate humain, sans jamais exécuter d'écriture ni contourner l'approbation.

### 7.2 Boucle (`services/pipeline_plan.py` / `pipeline_execute.py` étendus)
À la génération (ou re-génération) d'un SQL silver :
```
SQL généré ──► Validateur AST (§6.3) ──invalide──► erreur structurée
   │ valide                                             │
   ▼                                                    ▼
Preview dbt (rendu sans run) ──erreur──►  RÉPARATION : renvoyer au modèle
   │ OK                                    (erreur AST/preview + plan logique + schéma)
   ▼                                              │
Aperçu lecture (Module 10, LIMIT) ──erreur──►     │  nouvelle proposition SQL
   │ OK                                            │  ► re-Validateur AST ► re-Preview
   ▼                                               ▼
Brouillon prêt pour le gate               (max REPAIR_MAX_ATTEMPTS, défaut 3)
```
- **Bornée** : `REPAIR_MAX_ATTEMPTS` (défaut 3, configurable) — au-delà, statut `silver_repair_failed` lisible (« je n'ai pas réussi à produire un SQL valide après 3 corrections — édite-le ou reformule »), **jamais** de SQL faux présenté comme bon. La borne reprend l'esprit de la boucle de re-mapping bornée du M13 (§4.4).
- **Lecture seule stricte** : la réparation n'utilise que le validateur AST, le `preview` (rendu dbt, sans run) et l'aperçu Module 10 (LIMIT, timeout). Aucune écriture, aucune compilation `approved`.
- **Traçabilité** : chaque tentative est journalisée (numéro, type d'erreur, sans jamais logguer de secret ni de ligne brute). Le nombre de tentatives est exposé à l'UI.
- **Le gate humain reste intact** : la réparation améliore le **brouillon** ; l'engineer approuve toujours manuellement le SQL silver résultant (preview + aperçu + « Approuver »).

### 7.3 Frontend
Sur le brouillon silver : un discret indicateur **« corrigé automatiquement (n tentative·s) »** quand la réparation a agi ; en cas d'épuisement, l'éditeur affiche la dernière erreur et invite à l'édition manuelle. Aucun changement au bouton « Approuver ».

### 7.4 Endpoints (`/api/medallion/projects/{pid}/agent`)
- La réparation est **interne** aux services de génération/plan (pas d'endpoint dédié) ; elle s'exécute lors de `POST /plan`, `POST /replan` et lors d'une ré-édition assistée d'un SQL silver. Un `POST /silver/{dataset_id}/repair` **optionnel** (relance bornée à la demande sur un silver donné) peut être exposé pour l'UX, écriture propriétaire, 404 sinon.

### 7.5 Définition du « terminé » (étape 4)
1. Un premier jet de SQL silver avec un `GROUP BY` incomplet est **auto-corrigé** avant que je le voie ; l'indicateur « corrigé automatiquement (1) » s'affiche.
2. Un cas insoluble s'arrête après 3 tentatives en `silver_repair_failed` lisible ; aucun SQL faux n'est présenté comme valide.
3. La réparation n'a produit aucune écriture (aucun run, aucune compilation `approved`) ; seuls preview et aperçu lecture ont servi.
4. Après réparation, le gate humain du M13 fonctionne à l'identique : j'ouvre preview + aperçu et j'approuve.

---

## 8. Roadmap de construction

Construire **strictement dans cet ordre** — chaque étape s'appuie sur la précédente, démo par « Définition du terminé » :

1. **Étape 1 — Détection de relations** : `relationship_detect.py`, table `source_relationships`, extension `source_profile.py`, endpoints `relationships/recompute` & `relationships`, section « Relations détectées » dans le mapping. Démo = §4.7.
2. **Étape 2 — Contrat enrichi (evidence & grain)** : extension des schémas Pydantic du mapping et du plan, calcul `from_profile`, `grain_check`, puces d'evidence et badge d'alerte de grain. Démo = §5.5.
3. **Étape 3 — Plan logique + validateur AST** : `sql_validator.py` (livré d'abord, socle), extension `pipeline_plan.py` pour `logical_plan`, affichage du plan logique au-dessus du SQL. Démo = §6.5.
4. **Étape 4 — Boucle de réparation bornée** : boucle dans les services de génération, indicateur UI, endpoint optionnel `silver/{id}/repair`. Démo = §7.5.

On ne répare (4) pas sans validateur (3) ; on ne génère de plan logique (3) sans le contrat enrichi et les relations (1-2) qui le nourrissent ; les relations (1) sont le socle de raisonnement. À chaque étape : incréments visibles, commits clairs, rétrocompat vérifiée sur un plan M13 pré-existant.

---

## 9. Modèle de données (récapitulatif)

- **`source_relationships`** (nouvelle — **cache recalculable**) — `id`, `data_source_id` (FK), `child_table`, `child_column`, `parent_table`, `parent_column`, `match_rate` (float), `distinct_child` (int), `distinct_parent` (int), `confidence` (float), `basis` (str), `schema_fingerprint` (str — pour invalidation), `computed_at`. Unicité `(data_source_id, child_table, child_column, parent_table, parent_column)`. Rattachée à la **source** (réutilisée entre projets, comme `semantic_annotations`). Sa perte est sans conséquence (recalcul).

- **`pipeline_plans`** (Module 13 — **inchangée structurellement**) : les nouveaux champs vivent dans les JSONB existants —
  - `mapping` (JSONB) : ajout de `evidence` par table (§5.2).
  - `plan` (JSONB) : ajout de `grain` par dataset (§5.3) et de `logical_plan` par silver (§6.2).
  - Ces ajouts sont **optionnels** : un plan antérieur (sans eux) reste valide, relisible et rejouable.

Les modèles existants (`MedallionProject`, `MedallionDataset`, `MedallionRun`, `DataSource`, `SemanticAnnotation`, `superset_publications`, `dashboard_specs`) **ne changent pas** : ce module les lit et les alimente par les chemins existants.

---

## 10. Définition du « terminé » global

Sur le projet pharma, l'engineer écrit *« je veux un tableau de bord sur la consommation annuelle des médicaments par DCI »*. La plateforme profile les sources, **calcule les relations réelles** (`code_produit → medicaments.code` à ~99 %) et les présente. Le mapping affiche chaque table **avec ses preuves** — pas un score nu — dont des ancres calculées (1,2M lignes, plage 2022–2026). Le plan déclare le **grain** de chaque couche et **alerte** si la granularité temporelle du gold s'écarte de l'intention annuelle. Pour le silver, l'IA produit d'abord un **plan logique lisible** (jointure guidée par la relation détectée, filtre, normalisation DCI, sortie) puis le SQL ; ce SQL passe un **validateur AST déterministe** (SELECT-only, tables ∈ lignée, colonnes existantes, pas de cross-join) et, s'il échoue au preview, est **auto-réparé** de façon bornée (max 3, lecture seule) avant d'être présenté. L'engineer retrouve alors le **gate du Module 13 inchangé** : plan logique + SQL + preview + aperçu → « Approuver ». La chaîne déterministe s'exécute ensuite comme avant, jusqu'au dashboard.

Aucune de ces briques n'a rendu l'IA plus autonome : relations et validateur sont déterministes, evidence/grain/plan logique sont des contrats fermés, la réparation est bornée et en lecture seule. Aucune ne dépend du modèle branché — le `.env` reste le seul point de bascule Mistral ↔ Qwen ↔ autre. Aucun secret n'a circulé en clair, aucune ligne brute n'a été envoyée au LLM, et un projet — ou un plan — construit avant ce module continue de fonctionner exactement comme avant.

---

## 11. Complémentarité & évolutions (hors périmètre v1)

- **Réparation guidée par l'aperçu de résultat** : au-delà des erreurs de preview, injecter des signaux de l'aperçu (colonnes vides, cardinalités aberrantes) pour corriger des SQL syntaxiquement valides mais sémantiquement douteux. Porte naturelle, à ouvrir sur usage réel.
- **Relations multi-sources** : détecter des relations entre tables de **sources différentes** (fédération) — même mécanique, coût supérieur, à cadrer.
- **Estimation de coût/complexité SQL** : le validateur AST peut être étendu d'un score de complexité et d'un coût estimé (garde-fou perf), non bloquant en v1.
- **Réutilisation par le DataTrust Agent** : `sql_validator.py` et `source_relationships` seront des socles du futur module diagnostic (analyse de pannes, remédiation).
- **Grain propagé aux tests** : dériver automatiquement des tests `unique` sur le grain déclaré de chaque dataset — cohérent avec le vocabulaire fermé de tests du M13.
- **Plan logique éditable** : laisser l'engineer ajuster le plan logique (et régénérer le SQL) plutôt que d'éditer le SQL directement — à évaluer après validation de l'usage.

---

## 12. Décisions d'architecture prises seul (à valider)

- **`source_relationships` comme cache recalculable, rattaché à la source** : réutilisation entre projets, invalidation par empreinte de schéma ; coût = une table de plus, assumé. L'alternative (recalcul systématique) serait coûteuse sur les sources à nombreuses tables.
- **Détection de relations par échantillonnage, jamais scan intégral** : seuils et plafonds configurables (`REL_MATCH_THRESHOLD`, `REL_MAX_PAIRS`) ; le compromis privilégie le coût maîtrisé à l'exhaustivité. Les relations sont des **candidates**, pas des vérités — l'engineer et le gate restent souverains.
- **`sqlglot` comme unique dépendance nouvelle** : nécessaire au validateur AST ; choisi pour son support multi-dialecte et l'absence de binaire natif. Le M13 n'ajoutait aucune dépendance ; celle-ci est justifiée par la frontière de sécurité qu'elle protège.
- **Contrôle de grain déterministe, jamais LLM** : lexique fermé de granularité (annuel/mensuel/quotidien → year/month/day) ; en cas d'intention temporelle non explicite, pas d'avertissement (on ne bloque pas sur une inférence incertaine).
- **Avertissements non silencieux mais non bloquants** (jointure improbable, grain divergent) : l'engineer tranche ; on privilégie la transparence à l'automatisme. Seuls les rejets de sécurité (AST) sont durs.
- **Réparation sans endpoint dédié obligatoire** (interne à la génération) + un `repair` optionnel pour l'UX : garde le flux simple, la borne (3) reprend le paramètre d'itération du M13.
- **Champs de contrat optionnels dans le JSONB** plutôt que colonnes dédiées : rétrocompatibilité immédiate des plans antérieurs, zéro migration structurelle sur `pipeline_plans`.
