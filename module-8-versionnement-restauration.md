# Module 8 — Versionnement & restauration des pipelines médaillon — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et du Module 3 (Médaillon). Construis **strictement dans l'ordre des deux étapes** (§6), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner.

---

## 0. Vision & ordre de dépendance

Le cas qui justifie ce module, mot pour mot le scénario métier : un engineer modifie le SQL d'un modèle **gold** pour ajouter un filtre demandé par le métier, il déploie, le run de la nuit passe **au vert** — et le lendemain la table est passée de **12 000 à 400 lignes** : le filtre était trop restrictif. Aujourd'hui, il doit *retrouver* ce qu'il a changé, le défaire à la main, redéployer, et espérer. Ce module lui donne une seule action : **revenir à la version d'hier**.

C'est le pendant naturel du Module 5. Le Module 5 **détecte** la chute (`gold_admissions : −97 % (12 000 → 400)`) ; ce module **répare** — il rend le retour arrière trivial. Deux faces d'un même incident : voir le problème, puis l'annuler.

**Parti pris central : on historise ce qu'on génère déjà.** À chaque `POST /{pid}/build` (spec principale §8.5), la plateforme génère **déjà** le projet dbt complet, le DAG `.py`, et lit la définition de tous les datasets — puis **jette** ces artefacts une fois le déploiement fait. Ce module arrête de les jeter : il en enregistre un **instantané immuable** à chaque déploiement. On ne construit presque aucune collecte neuve — exactement l'esprit du Module 5 (« on historise ce qu'on mesure déjà »), appliqué ici au déploiement.

**Deux artefacts capturés, pour deux raisons distinctes** — la distinction est le cœur de la fiabilité du module :
1. **Les artefacts générés** (fichiers du projet dbt + DAG `.py`) → **fidélité du redéploiement** : restaurer redéploie *exactement* ce qui a tourné, on ne **re-génère pas** (une régénération pourrait différer si le générateur a évolué entre-temps).
2. **La définition des datasets** (JSON) → **remise en phase de l'écran éditable** : pour que le canvas de lignée et l'édition ultérieure reflètent la version restaurée, pas seulement le pipeline déployé.

Conséquence directe : **le pipeline redéployé est fidèle par construction** (on redépose des artefacts figés, pas une régénération) ; la réconciliation des définitions ne sert qu'à remettre l'écran et l'édition en phase — elle ne peut jamais compromettre ce qui tourne sur Airflow.

**Parti pris de non-destruction : restaurer ne touche qu'aux définitions.** Une restauration dépose le projet dbt + le DAG de la version N et remet les définitions à jour — elle **ne supprime aucune table** du warehouse, **ne relance aucun run**, ne touche pas au Parquet brut de MinIO. La donnée est **reconstruite au prochain run** (matérialisation dbt `table` = create-or-replace). L'engineer relance quand il est prêt.

**Portée assumée : on versionne la définition du pipeline, pas les liaisons d'infrastructure.** Une version capture datasets + projet dbt + DAG. Elle **ne capture pas** les liaisons du projet (source MinIO, warehouse Postgres, instance Airflow) : restaurer redéploie la définition N **sur les liaisons actuelles** du projet. Frontière nette et défendable — le versionnement porte sur *ce que fait* le pipeline, pas sur *où* il tourne.

**Module optionnel et non régressif.** Un projet **jamais déployé n'a pas d'historique** : l'onglet Versions est vide, le bouton de restauration n'est pas proposé. Rien n'est imposé à un projet qui ne l'utilise pas ; la capture tourne en arrière-plan à la fin d'un build réussi et n'ajoute aucune étape bloquante.

**Parti pris d'emplacement** : le module vit **entièrement dans le control plane**. Les instantanés sont stockés dans la base applicative (PostgreSQL du control plane). **Aucun conteneur** n'est déployé chez le tenant ; la restauration réutilise le chemin de dépôt existant (`services/airflow_api.py` / `services/deploy.py`).

**Prérequis** : Modules 0, 1, 2, 3 terminés. Les Modules 4, 5, 6, 7 ne sont **pas requis** mais sont **compatibles par construction** : l'instantané des datasets capture aussi les nœuds Python (Module 4 : `transform_type`, `ml_objective`, `python_code`, `output_table`) et les datasets bronze issus d'un import (Module 6) ; la restauration redéploie à l'identique que la cible soit une stack `platform` ou une instance `external` (Module 7), via le même chemin de dépôt. Ce module s'appuie sur `services/dbt_project.py`, `services/dag_render.py`, `services/airflow_api.py`, `services/deploy.py`, les modèles `MedallionProject`, `MedallionDataset`, `MedallionRun` et l'écran `/medallion` — **à étendre, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

**Aucune dépendance nouvelle.** Tout est déjà présent (Python 3.12, FastAPI async, SQLAlchemy 2.x, Alembic, Pydantic v2, PostgreSQL applicatif).
- **Capture** : réutilise les artefacts déjà produits par `services/dbt_project.py` et `services/dag_render.py` au moment du build — aucun nouveau générateur.
- **Stockage** : instantanés en **JSONB / texte** dans la base applicative (projet dbt = dict `{chemin: contenu}`, DAG = texte, datasets = JSON). Petits volumes (du texte) : pas de blob binaire, pas de compression en v1 (évolution possible si l'historique grossit).
- **Redéploiement** : `services/airflow_api.py` / `services/deploy.py` existants (dépôt SFTP du projet dbt + du DAG, reparse). Le même chemin que `build`, rien de neuf.

---

## 2. Conventions transverses (héritées & spécifiques)

- **Immuabilité** : une version n'est **jamais modifiée** après création. Aucun endpoint d'édition ; pas de suppression individuelle (seule la suppression du projet purge son historique, en cascade). La règle est appliquée **côté API** (pas seulement en UI).
- **Aucun secret dans un instantané** (spécifique, non négociable) : le projet dbt généré ne doit **jamais** être capturé avec des identifiants en clair. Le `profiles.yml` est stocké **avec des références** (connexion Airflow / variables d'environnement), **jamais** avec host/user/password inline. Les credentials sont **réinjectés au déploiement** depuis les `data_sources` (exactement comme au build) — l'instantané est **credential-free par construction**. Un instantané qui contiendrait un secret est un bug bloquant.
- **Idempotence** : restaurer deux fois la même version, ou rejouer une capture pour un build déjà versionné, est rejouable sans effet de bord ni doublon (contrainte d'unicité `(project_id, version_number)`).
- **Zéro régression** : un projet sans déploiement n'a pas d'historique et ne voit aucune différence ; toutes les nouvelles colonnes ont des défauts sûrs ; le chemin de build existant n'échoue jamais à cause de la capture (best-effort loggué — une capture ratée n'annule pas un déploiement réussi, elle se signale).
- **Schémas Pydantic v2** en entrée/sortie ; migration **Alembic** dédiée par table ; `.env.example` mis à jour.
- **Erreurs** : messages lisibles, jamais de stack trace brute. Timeouts courts sur les appels réseau (dépôt SFTP, reparse).
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, numéros de version / horodatages / diffs SQL en **JetBrains Mono**.
- **Rôles** : consultation de l'onglet Versions et de la comparaison ouverte à `engineer` ; **restaurer** (c'est un redéploiement) ouvert à `engineer`, comme `build`.

---

## 3. Étape 1 — Snapshot & historique (le socle)

### 3.1 Objectif
À chaque déploiement réussi, capturer un **instantané immuable** de la version déployée (projet dbt généré, DAG généré, définition des datasets), horodaté, avec l'auteur et un numéro incrémental. Sans comparaison ni restauration à ce stade — juste un historique fiable et consultable. **Socle indispensable** : on ne restaure pas sans passé enregistré.

### 3.2 Modèle (nouvelle table, base applicative PostgreSQL)

`MedallionVersion` (SQLAlchemy 2.x + migration Alembic) :
- `id`, `project_id` (FK `medallion_projects`), `version_number` (int, **incrémental par projet**), `created_at`, `created_by` (FK `users`).
- **artefacts** : `dbt_project_snapshot` (JSONB — `{chemin: contenu}`, **sans secret**), `dag_snapshot` (texte — le `.py` généré), `datasets_snapshot` (JSONB — définition complète des datasets, cf. §3.3).
- **redéploiement** : `dag_id`, `dag_file_path` (capturés pour redéposer au bon endroit).
- **restauration** : `is_restore_of` (FK `medallion_versions`, **nullable** — renseigné uniquement si cette version est née d'une restauration, cf. étape 2 ; `null` pour un déploiement normal).
- Contrainte d'unicité **(project_id, version_number)** → numérotation monotone, idempotence.

**Sur `MedallionProject`** : ajouter `active_version_id` (FK `medallion_versions`, **nullable**, défaut `null`) — la version actuellement **déployée**. Mise à jour à chaque build et à chaque restauration. `null` = jamais déployé → pas d'historique, pas de bouton de restauration. Migration Alembic avec défaut sûr (les projets existants restent à `null` jusqu'à leur prochain déploiement).

> ⚠️ `active_version_id` pointe la **dernière version déployée**, indépendamment de `has_pending_changes` : si l'engineer édite après un déploiement, `has_pending_changes=true` signale que l'édition en cours diffère de la version active — mais l'édition non déployée **n'est pas** une version tant qu'elle n'a pas été buildée. L'onglet Versions ne montre que du **déployé**.

### 3.3 Contenu de `datasets_snapshot` (la remise en phase de l'écran)
Pour chaque dataset du projet, la définition complète telle qu'elle existait au déploiement : `layer`, `name`, config bronze (`source_id`, `source_object`, `load_mode`, `incremental_key`, `partition_by`, `bronze_location`), config silver/gold (`dbt_model_name`, `materialization`, `sql`), `upstream_dataset_ids`, `tests`, `description`, et les champs Module 4 s'ils existent (`transform_type`, `ml_objective`, `python_code`, `output_table`).

> ⚠️ **Lignée capturée par clé stable, pas par ID.** `upstream_dataset_ids` référence des IDs de lignes. Pour que la restauration puisse reconstruire le graphe même si les clés primaires diffèrent après réconciliation (§4.3), le snapshot enregistre **aussi** la lignée résolue par **nom de dataset** (clé stable au sein du projet). L'ID reste indicatif ; le nom fait foi à la restauration.

### 3.4 Services
- `services/version_snapshot.py` (nouveau) : `capture(project, generated_artifacts, user)` — assemble un `MedallionVersion` à partir des artefacts **déjà générés par le build** (ne **rien** régénérer), **strippe tout secret** du `profiles.yml` (§2), calcule le prochain `version_number`, écrit la ligne, met à jour `project.active_version_id`.
- **Déclencheur** : brancher la capture sur la **fin réussie** de `POST /{pid}/build` (spec principale §8.5), à l'endroit où le projet passe `status=deployed`, `has_pending_changes=false`. Réutiliser ce point, ne pas créer de nouveau mécanisme. La capture est **best-effort** : si elle échoue, le build reste réussi (déploiement déjà fait) et l'échec se logue proprement.

### 3.5 Endpoints (réutiliser `/api/medallion/projects`)
- `GET /{pid}/versions` : liste **antéchronologique** (numéro, horodatage, auteur, `is_restore_of`), avec la version **active clairement identifiée** (`active_version_id`).
- `GET /{pid}/versions/{vid}` : détail d'une version (métadonnées + artefacts + `datasets_snapshot`).

### 3.6 Définition du « terminé » (étape 1) — couvre CA1, CA2
1. Un clic sur « Build & déployer » enregistre une version **immuable** : projet dbt généré, DAG généré, définition des datasets — horodatée, avec l'auteur et un **numéro incrémental**. *(CA1)*
2. Un projet déployé au moins deux fois montre **plusieurs versions** dans l'onglet, en ordre **antéchronologique**, la version active clairement identifiée. *(CA2)*
3. Une version n'est jamais modifiable après création (aucun endpoint d'édition ; règle côté API).
4. Aucun instantané ne contient de secret en clair (`profiles.yml` référencé, pas inline).
5. Un projet **jamais déployé** n'a **pas d'historique** — liste vide, aucune erreur, aucun bouton de restauration. *(règle de gestion)*

---

## 4. Étape 2 — Comparaison & restauration

### 4.1 Objectif
Passer de « je consulte » à « je reviens ». Comparer une version antérieure à la version active **avant de décider**, puis **restaurer en une action** : redéployer le projet dbt et le DAG de cette version, remettre le projet conforme à cette version — la restauration étant **elle-même une nouvelle version**, sans perte de donnée.

### 4.2 Comparaison (calculée depuis les instantanés)
`services/version_diff.py` (nouveau) : `diff(version_a, version_b)` calculé depuis les deux `datasets_snapshot` :
- **datasets ajoutés / supprimés** (par `name`),
- **SQL modifié** (comparaison de `sql` par dataset silver/gold ; diff lisible ligne à ligne),
- **tests modifiés** (comparaison de `tests`),
- (extensible : matérialisation, mode de chargement, lignée, `python_code` — mêmes instantanés, même mécanique).

### 4.3 Restauration
`services/version_restore.py` (nouveau) : `restore(project, target_version, user)` —
1. **Redéploiement fidèle** : reprend `dbt_project_snapshot` + `dag_snapshot` de la version N, **réinjecte les credentials** depuis les `data_sources` (`profiles.yml` / connexions), et dépose via le **chemin de build existant** (`services/airflow_api.py` / `services/deploy.py` : créer/assurer les connexions Airflow, déposer le projet dbt, déposer le DAG, reparse). **On redépose des artefacts figés, on ne régénère pas.**
2. **Réconciliation des définitions** (remise en phase de l'écran, §0) : aligner les `MedallionDataset` vivants sur `datasets_snapshot` — les datasets présents des deux côtés (**par nom**) sont **mis à jour en place** (IDs conservés → lignée intacte), ceux absents du snapshot sont **retirés**, ceux uniquement dans le snapshot sont **recréés** ; la lignée est **re-résolue par nom** (§3.3).
3. **Traçage** : crée une **nouvelle** `MedallionVersion` en tête, `is_restore_of = N`, met `active_version_id` sur cette nouvelle version, `has_pending_changes=false`.
4. **Ne relance rien** : aucun run n'est déclenché (règle de gestion). Aucune table du warehouse n'est supprimée ; la donnée sera **reconstruite au prochain run** lancé par l'engineer.

> ⚠️ Le pipeline redéployé est **fidèle par construction** (artefacts figés) ; la réconciliation des définitions ne fait que remettre le canvas et l'édition en phase — elle ne peut pas altérer ce qui vient d'être déposé sur Airflow.

### 4.4 Endpoints
- `GET /{pid}/versions/{vid}/diff?against={active|autre_vid}` : comparaison (datasets ajoutés/supprimés, SQL modifié, tests modifiés). Défaut `against=active`.
- `POST /{pid}/versions/{vid}/restore` : **exige une confirmation explicite** (corps `{confirm: true}`) indiquant quelle version deviendra active ; redéploie, crée la version de restauration, met à jour `active_version_id`. **Ne déclenche pas de run.** Refusé (message explicite) si le projet n'a pas d'historique.

### 4.5 Frontend (dans l'écran `/medallion` existant)
- Nouvel **onglet « Versions »** au niveau du projet, à côté du canvas, de l'onglet Runs et (Module 5) de l'onglet Qualité.
- **Liste antéchronologique** : numéro (mono), horodatage (mono), auteur, badge **« Active »** sur la version déployée, badge **« Restauration de vN »** le cas échéant.
- **Comparaison** : sélectionner une version antérieure → panneau de **diff vs active** — datasets ajoutés (vert) / supprimés (rouge), **SQL modifié** en diff ligne à ligne (mono), tests modifiés. On voit **avant de décider**.
- **Restaurer** : bouton **« Restaurer cette version »** → **modal de confirmation** nommant explicitement *quelle version deviendra active* → redéploiement (réutilise le stepper de build si pertinent) → la nouvelle version **apparaît en tête**, marquée « Restauration de vN », la version restaurée **reste présente** dans l'historique.
- Après restauration : bandeau discret rappelant que **rien n'a été relancé** — « pipeline restauré depuis vN — relancez quand vous êtes prêt » (bouton « Exécuter » habituel).
- Le bouton de restauration **n'est pas proposé** sur un projet sans historique. Zone claire, sidebar sombre, accent `#E57200`. Accessible à `engineer`.

### 4.6 Définition du « terminé » (étape 2) — couvre CA3, CA4, CA5, CA6
1. Sur une version antérieure sélectionnée, la comparaison avec la version active montre **datasets ajoutés/supprimés, SQL modifié, tests modifiés**. *(CA3)*
2. « Restaurer cette version » + confirmation → le projet dbt et le DAG de cette version sont **effectivement redéployés** sur Airflow, et le projet redevient **conforme** à cette version. *(CA4)*
3. Après restauration, l'historique montre une **nouvelle version en tête**, marquée **« restauration de vN »**, et la version restaurée **reste présente**. *(CA5)*
4. Après restauration, **aucune table du warehouse n'est supprimée** : seules les définitions ont changé, la donnée est **reconstruite au prochain run**. *(CA6)*
5. La restauration **exige une confirmation** indiquant quelle version deviendra active, et **ne déclenche pas de run**. *(règles de gestion)*
6. Aucun secret en clair à aucun moment. Thème respecté.

---

## 5. Modèle de données (récapitulatif)

- `medallion_versions` — instantané **immuable** par déploiement : `version_number` (incrémental par projet, unique), artefacts (`dbt_project_snapshot`, `dag_snapshot`, `datasets_snapshot`), `created_by`, `created_at`, `is_restore_of` (nullable).
- `medallion_projects.active_version_id` — FK nullable vers la version déployée ; `null` = jamais déployé (pas d'historique, pas de restauration).

Liens clés : une `MedallionVersion` appartient à un `MedallionProject` et fige sa **définition de pipeline** (datasets + dbt + DAG) ; une restauration est une nouvelle version pointant la version restaurée via `is_restore_of` ; la version active est toujours la dernière **déployée**, pas la dernière **éditée**.

---

## 6. Roadmap de construction

1. **Étape 1 — Snapshot & historique** : modèle `MedallionVersion` + `active_version_id`, `services/version_snapshot.py`, capture branchée sur la fin de `build`, endpoints `GET /versions` et `GET /versions/{vid}`, onglet Versions (liste + version active). Démo = §3.6 (CA1, CA2).
2. **Étape 2 — Comparaison & restauration** : `services/version_diff.py`, `services/version_restore.py`, endpoints `diff` et `restore` (confirmation obligatoire, pas de run), panneau de diff + modal de restauration. Démo = §4.6 (CA3–CA6).

Construire strictement dans cet ordre : on ne compare (2) ni ne restaure sans historique (1). À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 7. Définition du « terminé » global

À chaque « Build & déployer », la plateforme enregistre une **version immuable** du pipeline (projet dbt généré, DAG généré, définition des datasets), horodatée, signée, numérotée. L'onglet « Versions » du projet liste l'historique en antéchronologique, la version active identifiée ; l'engineer compare une version antérieure à l'active (datasets, SQL, tests) **avant de décider**, puis la **restaure en une action confirmée** : le projet dbt et le DAG de cette version sont redéployés à l'identique — fidèlement, sans régénération — et le projet redevient conforme à cette version. La restauration est **elle-même une version** en tête, marquée « restauration de vN », la version restaurée restant dans l'historique. **Aucune table n'est supprimée**, **aucun run n'est déclenché** : seules les définitions changent, la donnée se reconstruit au prochain run que l'engineer lance quand il est prêt. Le module vit entièrement dans le control plane, ne déploie aucun conteneur chez le tenant, ne manipule aucun secret en clair, et un projet jamais déployé n'a pas d'historique — aucune régression pour qui ne s'en sert pas.

---

## 8. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Boucle Module 5 → Module 8** : le Module 5 lève une alerte « chute de volume −97 % » ; une action **« Revenir à la version précédente »** directement depuis l'alerte fermerait la boucle détection → réparation en un geste. Le scénario métier est littéralement partagé entre les deux modules.
- **Rollback automatique conditionnel** : sur échec d'un run ou franchissement d'un seuil critique (Module 5), proposer une restauration en un clic — jamais automatique sans confirmation, mais suggérée au bon moment.
- **Versions nommées / tags** : au-delà du numéro incrémental, un libellé (« avant refonte gold ») rendrait l'historique plus lisible sur les longs projets.
- **Politique de rétention** : garder les N dernières versions (ou les versions des M derniers mois) si l'historique grossit — avec compression des instantanés. À ne construire que si le volume le justifie, mesuré.
- **Diff enrichi** : comparer aussi le DAG rendu et le SQL dbt final (pas seulement les définitions), pour une revue de version complète.
