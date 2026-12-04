# Module 12 — Suggestion d'indicateurs & génération automatique de tableau de bord

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et des Modules 1 (Infrastructure), 3 (Médaillon), 9 (Propriété), 10 (Aperçu canvas) et **11 (Restitution — publication Superset)**. Construis **strictement dans l'ordre des étapes** (§6), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro régression** sur les modules existants (0-11).

---

## 0. Vision & ordre de dépendance

Le Module 11 amène la donnée gold jusqu'à Superset : un clic publie une table gold en **dataset**. Mais l'engineer arrive alors sur un dataset nu. Pour montrer quelque chose de lisible à un client, il doit encore ouvrir Superset, créer un graphique par indicateur à la main, régler l'agrégation, choisir le type de visualisation, composer un tableau de bord — le même travail répétitif, à refaire à chaque table.

Ce module **ferme cette dernière boucle**. Après la publication d'un dataset (Module 11 étape 2), l'engineer clique **« Proposer des indicateurs »**. Mistral lit le **schéma gold + les statistiques** de la table et propose, par indicateur, un graphique adapté. L'engineer **valide et ajuste** dans un panneau (retire, renomme, change l'agrégation ou le type). À la validation, **la plateforme génère elle-même** les graphiques `dp_` et les assemble en un tableau de bord `dp_<project>`, puis renvoie le lien. L'engineer ne met jamais les mains dans Superset : il valide, la plomberie fait le reste.

**Parti pris central : Mistral propose, la plateforme construit. L'IA n'écrit jamais dans Superset.** Le modèle produit un **plan d'indicateurs contraint** (JSON fermé) ; c'est la couche déterministe du Module 11 (`services/superset_publish.py`, objets `dp_`-préfixés, réconciliés via `superset_publications`) qui le traduit en objets Superset réels. L'IA décide *quoi* montrer ; la mécanique éprouvée décide *comment* le persister. Idempotence, frontière `dp_`, gouvernance par la propriété : rien de ce qui fait la solidité du Module 11 ne change.

**Parti pris de connaissance : le savoir Superset vit dans le code, pas dans le prompt.** Les champs `params` et `query_context` d'un graphique Superset sont non documentés et version-sensibles. On ne demande **jamais** à Mistral de les générer. On maintient une **bibliothèque de templates** de graphiques, capturée par reverse-engineering sur l'image Superset réellement provisionnée (Module 1), figée à `SUPERSET_MIN_VERSION`. Mistral travaille au niveau **sémantique** (quel type de graphique, quelle colonne mesure/dimension, quelle agrégation) ; le builder remplit les templates.

**Parti pris hybride : la machine dégrossit, l'humain tranche.** Mistral déduit une proposition complète depuis le schéma ; l'engineer la corrige avant validation. Aucune génération n'a lieu sans passage par le panneau de validation. C'est du human-in-the-loop, pas de l'automatisme aveugle.

**Parti pris de sortie fermée : on borne l'hallucination par construction.** La réponse de Mistral est validée contre un schéma strict : `viz_type` dans une **liste blanche**, colonnes référencées **existant réellement** dans le dataset (on lui passe le vrai schéma), agrégations dans une **liste blanche**. Toute proposition hors cadre est **rejetée**, jamais transmise au builder.

**Parti pris de non-régression & de repli en couches.** La suggestion est un **bonus non bloquant** : Mistral indisponible ou réponse invalide → repli sur l'heuristique déterministe du Module 11 §5 ; et de toute façon la publication du dataset (Module 11 étape 2) reste réussie. Un projet qui ne génère aucun tableau de bord tourne exactement comme avant.

**Parti pris de contrat persisté.** Le jeu d'indicateurs validé par l'engineer est **persisté** (comme le `column_mapping` d'un `FileImport` au Module 6). « Republier le tableau de bord » rejoue ce contrat **sans réappeler Mistral** : régénération déterministe, pas de dérive. Re-solliciter Mistral est une action explicite distincte.

**Parti pris d'hygiène de la donnée.** On envoie à Mistral le **schéma + des statistiques agrégées** (types, cardinalité, min/max, taux de null), **jamais de lignes brutes** — cohérent avec le principe « scrub avant embedding » et le masquage PII flaggé au Module 11 §9.

**Prérequis** : Modules 0, 1, 3, 9 terminés ; **Module 11 étape 2 requis** (un dataset doit être publié pour être décoré) ; **socle IA requis** (`get_ai_config()`, `services/ai_client.py`, `GET /api/ai/health` configurés par `.env` — voir le socle Mistral). Ce module **étend** `services/superset_publish.py` et la table `superset_publications` ; il **n'ajoute qu'une table applicative** et une action sur les nœuds gold publiés.

---

## 1. Stack technique (rappel & ajouts)

**Aucune dépendance nouvelle.** Tout est déjà présent.
- **Client IA** : `services/ai_client.py` (socle) — `chat_completion(messages, ...)` vers un Mistral OpenAI-compatible, config résolue par `get_ai_config()` depuis `.env`. Ce module **consomme** ce client, il ne le recrée pas.
- **Client & publication Superset** : `services/superset_api.py` et `services/superset_publish.py` (Module 11) — auth JWT + CSRF, helpers idempotents. On **étend** `superset_publish.py` avec la création de graphiques et de dashboards.
- **Profilage** : réutilise la résolution `data_sources` de `services/connections.py` (secrets Fernet) pour introspecter la table gold et calculer les stats — même mécanique que le Module 10.
- **Migration Alembic** : une table nouvelle (`dashboard_specs`) — voir §7.

---

## 2. Conventions transverses (héritées)

- **Secrets** : la clé Mistral vit dans `.env` (socle), jamais en base applicative, jamais renvoyée au frontend, jamais logguée. Les creds warehouse restent gérés par le Module 11.
- **Jamais de saisie sensible côté utilisateur** : l'engineer ne tape ni URI, ni requête SQL, ni payload Superset. Il choisit/ajuste des indicateurs. Tout le reste est dérivé.
- **Idempotence stricte** : republier ne crée jamais de doublon ; graphiques `dp_<project>__<dataset>__<indicateur>` et dashboard `dp_<project>` réconciliés via `superset_publications` (champs déjà prévus).
- **Cohabitation** : le control plane n'écrit/modifie/supprime **que** ses objets `dp_`. Ce que le client a bâti dans son Superset n'est jamais touché.
- **Sortie IA fermée** : schéma Pydantic v2 strict en sortie de Mistral ; `viz_type` et `agrégation` en listes blanches ; colonnes validées contre le schéma réel. Hors cadre → rejet + repli.
- **Erreurs** : messages lisibles, jamais de stack trace. Cas explicites — Mistral injoignable/lent, réponse non parsable, colonne inexistante, Superset injoignable, échec de création côté Superset. Timeouts courts.
- **Zéro régression** : `superset_publications` n'est pas cassée ; l'action est purement additive sur les nœuds gold déjà publiés.
- **Rôles** : générer/republier un tableau de bord est une **écriture gouvernée par la propriété** (`get_owned_project`, Module 9). La consultation suit la visibilité projet du Module 9.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / `--text #1D252D` / `--text-muted #5B6774` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, IDs / noms d'objets / colonnes en **JetBrains Mono**. Focus clavier visible, `prefers-reduced-motion` respecté.

---

## 3. Étape 1 — Bibliothèque de templates de graphiques (le socle Superset)

### 3.1 Objectif
Pouvoir créer un graphique Superset de n'importe quel type supporté **sans jamais coder un `params` à la main ni le faire générer par l'IA**. On capture la forme exacte que produit *l'image provisionnée*, on la fige, on la remplit par programme.

### 3.2 Méthode de capture (travail de développement, une fois)
Dans le Superset provisionné (version = `SUPERSET_MIN_VERSION`), construire **à la main** un exemplaire de chaque `viz_type` supporté, puis `GET /api/v1/chart/{id}` pour récupérer son `params` et son `query_context` exacts. Transformer ces JSON en **templates à trous** (placeholders : `datasource_id`, colonne mesure, colonne dimension, colonne temporelle, agrégation, titre). Les exemplaires peuvent ensuite être supprimés — ils n'ont servi qu'à extraire la structure. Les templates sont **versionnés dans le code** (ex. `services/superset_templates/`), pas en base.

### 3.3 Liste blanche des types en v1
Catalogue volontairement restreint, chacun avec une intention métier claire :
- `big_number_total` — un **KPI unique** (une mesure agrégée, sans dimension).
- `echarts_timeseries_line` — une **tendance dans le temps** (mesure + colonne temporelle).
- `echarts_timeseries_bar` / `dist_bar` — **comparaison entre catégories** (mesure + dimension catégorielle).
- `pie` — **répartition** d'une mesure sur une dimension à faible cardinalité.
- `table` — **détail tabulaire** (dimensions + mesures brutes).

Agrégations en liste blanche : `SUM`, `AVG`, `COUNT`, `COUNT_DISTINCT`, `MIN`, `MAX`.

### 3.4 Builder — spec sémantique → payload Superset
Extension de `services/superset_publish.py` : `build_chart_payload(indicator_spec, dataset)` prend un indicateur sémantique (type, colonnes, agrégation, titre) + le `superset_dataset_id`, sélectionne le template par `viz_type`, remplit les trous, et renvoie le payload prêt pour `POST /api/v1/chart/` (`datasource_id`, `datasource_type="table"`, `slice_name`, `params`, `query_context`). **Aucune concaténation** : colonnes et agrégations validées contre le schéma réel et les listes blanches avant remplissage.

### 3.5 Helpers idempotents (étendent le Module 11)
- `ensure_chart(instance, dataset, indicator_spec)` — cherche le graphique géré `dp_<project>__<dataset>__<slug_indicateur>` (via `superset_publications` / `dashboard_specs`) ; s'il existe → `PUT /api/v1/chart/{id}` ; sinon → `POST /api/v1/chart/`. Renvoie `id` **et `uuid`** (l'`uuid` est requis pour le `position_json`).
- `ensure_dashboard(instance, project, chart_refs)` — cherche le dashboard géré `dp_<project>` ; construit le `position_json` (§5.3) ; crée (`POST`) ou met à jour (`PUT`) `/api/v1/dashboard/`. Renvoie l'`id` et l'URL.

### 3.6 Définition du « terminé » (étape 1)
1. Un appel `build_chart_payload` + `ensure_chart` crée dans Superset un graphique cohérent (ex. un `big_number_total` sur une mesure), visible et fonctionnel dans l'UI.
2. Rappeler `ensure_chart` sur le même indicateur **met à jour** le graphique, ne le duplique pas.
3. Une colonne ou une agrégation hors liste blanche est **refusée avant** tout appel Superset, avec un message lisible.
4. Les templates sont figés à `SUPERSET_MIN_VERSION`. Zéro régression sur la publication de dataset du Module 11.

---

## 4. Étape 2 — Suggestion hybride (Mistral propose, l'engineer ajuste)

### 4.1 Objectif
À partir d'un dataset gold publié, produire une **proposition d'indicateurs** que l'engineer valide et ajuste, puis persister le contrat validé.

### 4.2 Profilage de la table gold (`services/gold_profile.py`, nouveau)
Introspecte la table gold (via `connections.py`, comme le Module 10) et calcule, **par colonne**, un profil léger : nom, type SQL, rôle inféré (`measure` si numérique, `dimension` si catégoriel/texte, `temporal` si date/timestamp), cardinalité (distinct count), min/max, taux de null, et pour les faibles cardinalités un échantillon **de valeurs distinctes** (jamais de lignes complètes). **Aucune donnée sensible/ligne brute** ne sort de ce profil.

### 4.3 Appel à Mistral (`services/indicator_suggest.py`, nouveau)
Construit un prompt qui contient : (a) une **fiche de capacités** = le catalogue §3.3 avec l'intention de chaque type ; (b) le **profil §4.2** ; (c) une consigne de **sortie JSON stricte**. Appelle `ai_client.chat_completion(...)`. Attend une liste d'indicateurs, chacun :
```json
{ "title": "Chiffre d'affaires par région",
  "viz_type": "dist_bar",
  "metric_column": "ca_net",
  "aggregation": "SUM",
  "dimension_columns": ["region"],
  "time_column": null }
```
**Validation immédiate** (Pydantic v2 + contrôles) : `viz_type` ∈ liste blanche, `aggregation` ∈ liste blanche, `metric_column` / `dimension_columns` / `time_column` **existent dans le profil**. Un indicateur invalide est **écarté** (log interne), les valides sont conservés. Si zéro indicateur valide → statut `suggestion_failed` → l'UI propose le repli heuristique (Module 11 §5).

### 4.4 Endpoint (réutilise `/api/medallion/projects`)
- `POST /{pid}/datasets/{did}/suggest-indicators` — **lecture** (visibilité Module 9). Profile la table, appelle Mistral, renvoie `{ indicators: [...], source: "ai" | "heuristic" }`. Non bloquant : sur échec IA, renvoie la proposition heuristique avec `source: "heuristic"`.

### 4.5 Frontend — panneau de validation hybride (écran `/medallion`)
Sur un nœud gold **déjà publié** (Module 11), un bouton **« Proposer des indicateurs »** ouvre un panneau listant les indicateurs proposés. Pour chacun, l'engineer peut : **inclure/exclure**, **renommer** le titre, **changer le type** (menu limité à la liste blanche), **changer l'agrégation**, **changer la colonne** mesure/dimension (menus alimentés par le profil). Un badge indique `source: IA` ou `heuristique`. Bouton **« Générer le tableau de bord »** (déclenche l'étape 3). États : chargement (l'appel IA peut prendre quelques secondes), `suggestion_failed` (« proposition automatique indisponible, voici une base simple »), non-propriétaire (action masquée + refus API 404/403, Module 9).

### 4.6 Persistance du contrat
À la validation, le jeu d'indicateurs **final** (après ajustements) est écrit dans `dashboard_specs` (§7), lié au `(project, dataset)`. C'est ce contrat — pas la sortie brute de Mistral — qui sera rejoué à la republication.

### 4.7 Définition du « terminé » (étape 2)
1. Sur un dataset gold publié, « Proposer des indicateurs » renvoie une liste cohérente issue de Mistral, chaque indicateur ne référençant que des colonnes réelles.
2. Une proposition de Mistral citant une colonne inexistante ou un type inconnu est **écartée silencieusement** ; l'engineer ne voit que des indicateurs valides.
3. Mistral injoignable → le panneau s'ouvre quand même avec une proposition **heuristique** badgée, sans erreur bloquante.
4. L'engineer retire/renomme/change un indicateur ; à la validation, le contrat ajusté est persisté. Aucune ligne brute n'a été envoyée à Mistral. La clé Mistral n'apparaît nulle part.

---

## 5. Étape 3 — Génération du tableau de bord (l'actionnement)

### 5.1 Objectif
À partir du contrat validé (`dashboard_specs`), créer/mettre à jour les graphiques `dp_` et les assembler en un dashboard `dp_<project>` **en une opération**, puis renvoyer l'URL. Idempotent, propriété-gouverné, sans jamais toucher aux objets du client.

### 5.2 Orchestration (`services/superset_publish.py`, étendu)
Ordre **strict** (une seule transaction logique côté service) :
1. **Graphiques d'abord.** Pour chaque indicateur du contrat : `ensure_chart(...)` → collecte `(chart_id, uuid, width, height)`. On renseigne aussi le champ `dashboards: [dashboard_id]` sur chaque graphique (mitige le bug connu de dashboard non fonctionnel quand la liaison n'est faite que dans le `position_json`).
2. **Dashboard ensuite.** `ensure_dashboard(...)` construit le `position_json` référençant les `chart_id` **et** `uuid` obtenus, puis crée/met à jour le dashboard.
3. **Persistance.** Écrit/actualise `superset_publications` (`superset_chart_id`, `superset_dashboard_id`, `published_url`) et l'état de `dashboard_specs` (`last_generated_at`).
4. **Retour.** `{ status, dashboard_url, charts_count }`.

Un `chartId` ne peut être référencé dans le `position_json` qu'après création du graphique (il n'a d'`id`/`uuid` qu'ensuite) — d'où l'ordre « charts d'abord ». Cet ordre est garanti par le code, pas par l'utilisateur.

### 5.3 Construction du `position_json` (helper `build_position_json`)
Pose les N graphiques en **grille simple** : 2 par ligne, largeur 6 sur 12, hauteur 50. Génère l'arbre attendu par Superset — `ROOT_ID` → `GRID_ID` → `ROW-*` → nœuds `CHART` (chacun avec `meta.chartId`, `meta.uuid`, `meta.width`, `meta.height`, `meta.sliceName`), plus `HEADER_ID` et la clé de version de layout. Aucune saisie utilisateur ; la mise en page est déterministe.

### 5.4 Endpoints (réutilise `/api/medallion/projects`)
- `POST /{pid}/datasets/{did}/generate-dashboard` — **écriture, `get_owned_project`**. Corps : le contrat validé (indicateurs). Persiste `dashboard_specs`, exécute §5.2, renvoie `{ status, dashboard_url, charts_count }`. `status` ∈ `ok | not_published | unreachable | superset_error`.
- `POST /{pid}/datasets/{did}/regenerate-dashboard` — **écriture, propriétaire**. Rejoue le contrat **persisté** (`dashboard_specs`) **sans réappeler Mistral** : régénération déterministe.
- `GET /{pid}/datasets/{did}/dashboard` — état (lecture, Module 9) : `{ generated: bool, dashboard_url, charts_count, last_generated_at }`.
- `DELETE /{pid}/datasets/{did}/dashboard` — **écriture, propriétaire** : supprime les graphiques `dp_` et le dashboard `dp_` gérés (jamais un objet non `dp_`), efface `dashboard_specs`.

### 5.5 Frontend (écran `/medallion`)
Après « Générer le tableau de bord », le panneau affiche **« Tableau de bord généré ✅ — N indicateurs »** + bouton **« Ouvrir dans Superset ↗ »** (l'URL du dashboard). Une **pastille « Dashboard »** sur les nœuds gold dotés d'un tableau de bord, avec date de dernière génération (mono). Boutons **« Régénérer »** (rejoue le contrat), **« Re-suggérer »** (rappelle Mistral → rouvre le panneau de validation) et **« Supprimer le tableau de bord »**.

### 5.6 Définition du « terminé » (étape 3)
1. Depuis un contrat validé, « Générer » crée les graphiques `dp_` puis un dashboard `dp_<project>` consultable en un lien, en une opération.
2. « Régénérer » rejoue le contrat persisté **sans appeler Mistral** ; ni graphique ni dashboard n'est dupliqué (mise à jour).
3. Modifier le contrat puis régénérer met à jour graphiques et layout sans doublon.
4. Un dataset **non publié** renvoie `not_published` (« publiez le dataset avant de générer »), sans erreur brute.
5. Un **non-propriétaire** ne peut pas générer (action masquée **et** refus API — Module 9).
6. Le control plane ne touche **aucun** objet Superset créé par le client. Aucun secret en clair. Zéro régression sur un projet qui ne génère aucun tableau de bord.

---

## 6. Roadmap de construction

1. **Étape 1 — Bibliothèque de templates & builder** : capture des templates par `viz_type` (figés à `SUPERSET_MIN_VERSION`), `build_chart_payload`, `ensure_chart` / `ensure_dashboard` idempotents. Démo = §3.6.
2. **Étape 2 — Suggestion hybride** : `gold_profile.py`, `indicator_suggest.py` (appel Mistral + validation stricte + repli heuristique), endpoint `suggest-indicators`, panneau de validation, persistance `dashboard_specs`. Démo = §4.7.
3. **Étape 3 — Génération du dashboard** : orchestration `charts d'abord → dashboard`, `build_position_json`, endpoints `generate` / `regenerate` / `dashboard` / delete, pastille + boutons canvas. Démo = §5.6.

Construire strictement dans cet ordre : on ne suggère (2) rien sans savoir créer un graphique (1) ; on ne génère (3) un dashboard qu'à partir d'un contrat validé (2). À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 7. Modèle de données (récapitulatif)

- **`dashboard_specs`** (nouvelle table) — le **contrat d'indicateurs validé**, rejoué à la régénération : `id`, `project_id` (FK), `medallion_dataset_id` (FK), `superset_instance_id` (FK), `indicators` (JSONB — liste des indicateurs validés : `title`, `viz_type`, `metric_column`, `aggregation`, `dimension_columns`, `time_column`), `source` (`ai | heuristic | manual`), `validated_by` (FK `users`), `last_generated_at`, `created_at`. Contrainte d'unicité `(medallion_dataset_id, superset_instance_id)`.
- **`superset_publications`** (Module 11, **inchangée**) — les champs `superset_chart_id` et `superset_dashboard_id`, déjà prévus au Module 11 §7, portent désormais les objets générés par ce module. Aucun changement de schéma.

Les modèles existants (`MedallionProject`, `MedallionDataset`, `SupersetInstance`, `DataSource`) **ne changent pas** : ce module les lit.

---

## 8. Définition du « terminé » global

Après avoir publié une table gold en dataset Superset (Module 11), l'engineer clique « Proposer des indicateurs » depuis le canvas `/medallion`. La plateforme profile la table (schéma + statistiques, jamais de lignes brutes), interroge le Mistral externe configuré dans `.env`, et propose une liste d'indicateurs — chacun ne citant que des colonnes réelles, chaque type et agrégation issus d'une liste blanche. L'engineer inclut, retire, renomme, ajuste, puis valide ; le contrat est persisté. À la génération, la plateforme crée elle-même les graphiques `dp_` puis les assemble en un tableau de bord `dp_<project>`, et renvoie un lien direct — sans que l'engineer ait ouvert Superset une seule fois. Republier rejoue le contrat persisté **sans réappeler Mistral**, met à jour sans dupliquer, et le control plane n'agit **que** sur ses objets `dp_`. Si Mistral est injoignable, une proposition heuristique prend le relais ; si la génération échoue, la publication du dataset reste intacte. Un projet qui ne génère aucun tableau de bord tourne exactement comme avant : `superset_publications` n'est pas modifiée, une seule table applicative est ajoutée, aucun secret n'est manipulé en clair.

---

## 9. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Mistral en instance `external` de premier rang** : le jour où il faut tester la joignabilité depuis l'UI, gérer plusieurs providers ou une clé par tenant, promouvoir la config `.env` en entité `external` (CRUD admin, « Tester la connexion ») — remplacement de l'implémentation derrière `get_ai_config()`, sans réécrire ce module. Porte déjà préparée par le socle.
- **Catalogue de types enrichi** : ajouter des `viz_type` (aires empilées, heatmap, funnel) = ajouter des templates §3.2, sans toucher à la logique de suggestion.
- **Layout plus riche** : filtres pré-câblés au niveau dashboard, sections thématiques, thème Delomid appliqué. À construire après validation de l'usage réel.
- **Rafraîchissement post-run** : régénérer/rafraîchir automatiquement les datasets et graphiques publiés en fin de run (même point d'accroche que le Module 5), pour que le tableau de bord suive le schéma sans action manuelle.
- **Annotation sémantique des colonnes gold** : marquer explicitement mesures/dimensions/agrégations par défaut sur `MedallionDataset` améliorerait la pertinence des suggestions et alimenterait une future couche sémantique / métriques. Découpage produit à envisager, pas à anticiper.
- **Masquage PII à la suggestion** : exclure du profil (et donc des indicateurs) les colonnes marquées sensibles, en lien avec un futur module de gouvernance.

---

## 10. Décisions d'architecture prises seul (à valider)

- **Bibliothèque de templates figée à la version** plutôt que génération de `params` par l'IA : seul moyen fiable (les `params`/`query_context` sont non documentés et version-sensibles). Coût : une capture manuelle par type à la construction, à refaire lors d'une montée de version majeure de Superset.
- **`dashboard_specs` persistée** (contrat validé) plutôt que régénération par réappel de Mistral : garantit une régénération déterministe et stable, découple « re-suggérer » (IA) de « régénérer » (déterministe). Coût : une table de plus (assumé — le déterminisme le justifie), sur le modèle du contrat persisté du Module 6.
- **Profil = schéma + stats agrégées, zéro ligne brute** : choix de sûreté/PII par défaut. Alternative (échantillon de lignes) écartée : gain marginal pour le choix des graphiques, risque net supérieur.
- **Repli heuristique = Module 11 §5** plutôt qu'un second moteur : réutilise l'existant, garde la suggestion non bloquante.
- **Grille de layout déterministe (2 colonnes)** en v1 : simple et prévisible ; une mise en page pilotée par l'IA est explicitement hors périmètre (l'IA choisit les indicateurs, pas la géométrie).
