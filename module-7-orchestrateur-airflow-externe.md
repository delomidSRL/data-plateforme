# Module 7 — Orchestrateur Airflow externe : connexion, pilotage & déploiement conditionnel — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et des Modules 4, 5 et 6. Construis **strictement dans l'ordre des deux étapes** (§6), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner.

---

## 0. Vision & ordre de dépendance

Aujourd'hui, la plateforme ne connaît qu'un seul Airflow : **celui qu'elle a déployé elle-même** (Module 1). Or beaucoup de clients ont déjà un Airflow en production, avec leurs DAG dedans. Ce module permet de **connecter un Airflow existant** au control plane — URL, login/mot de passe — et de l'utiliser comme orchestrateur, sans remplacer l'existant du client. Argument commercial réel : « on ne remplace pas votre Airflow, on s'y branche ».

**Parti pris central : piloter est universel, déployer est conditionnel.** Le module distingue deux capacités de nature différente :
- **Piloter (API seule)** — lister les DAG, voir les runs, déclencher, mettre en pause, créer des connexions. Un Airflow externe le permet **toujours**, avec juste une URL et des credentials. C'est le niveau garanti.
- **Déployer (accès fichier requis)** — déposer les DAG médaillon et les projets dbt générés. L'API Airflow **ne crée pas de DAG** (spec principale §6.8) : un DAG naît d'un fichier dans `dags/`. Déployer sur un Airflow externe exige donc un accès SFTP à son dossier `dags/` (et `dbt/`), une version compatible, et les dépendances présentes (dbt, drivers). Beaucoup d'Airflow en production utilisent git-sync ou CI/CD : leur dossier `dags/` est une copie en lecture seule, l'écriture directe y est vaine. **On ne promet jamais le déploiement sans l'avoir vérifié** : un check de compatibilité explicite (« préflight ») conditionne la capacité, par construction.

**Parti pris de modèle : Airflow devient une entité de premier rang**, sur le même pattern `origin (platform | external)` que `data_sources` (spec principale §7.1). Les Airflow déployés par le Module 1 s'auto-enregistrent comme instances `platform` (paramètres dérivés de la stack, lecture seule, cycle de vie lié au `down`) ; les Airflow externes sont déclarés par l'utilisateur (CRUD complet). Le pattern est déjà connu de l'équipe et de l'UI — on ne réinvente rien.

**Parti pris de cohabitation : on ne touche jamais aux DAG du client.** Sur un Airflow externe, les DAG de la plateforme vivent à côté des siens. Les `dag_id` générés sont préfixés (`dp_<project>`), le control plane n'offre le pilotage complet (pause, trigger) que sur **ses** DAG ; les DAG du client sont visibles en **observation seule**. Un incident sur un DAG client causé par le control plane est inacceptable — la frontière est dans le code, pas dans la discipline.

**Zéro régression sur l'existant — le point le plus important du module.** L'impact sur le module médaillon est chirurgical : `MedallionProject.airflow_stack_id` devient `airflow_instance_id`, via une **migration à valeur dérivée** (chaque stack Airflow existante engendre son `AirflowInstance` `origin=platform`, les projets sont re-pointés automatiquement). Après migration, chaque projet existant pointe **exactement le même Airflow qu'avant**, à travers une indirection. Aucun DAG à redéployer, aucun run interrompu. `services/airflow_api.py` était déjà agnostique (il prend une URL, des credentials, des chemins — il ne s'est jamais soucié de qui a déployé l'Airflow) : seul le **point de résolution des paramètres** change (lire l'`AirflowInstance` au lieu de dériver de la stack). `dag_render.py`, `dbt_project.py`, `ingest.py`, le canvas, les runs, les Modules 5 et 6 : **zéro ligne modifiée**. Et les nouveaux modes de défaillance (SFTP refusé, dbt absent, version incompatible) sont **confinés au chemin `external`**, que l'existant n'emprunte jamais : une instance `platform` est toujours déployable par construction, puisque c'est la plateforme qui l'a provisionnée, dbt inclus.

**Hors périmètre v1, explicitement** :
- **Toute version antérieure à Airflow 3.0.6** : le plancher est **3.0.6, strict**. Avant Airflow 3, l'authentification par token JWT (`/auth/token`) n'existe pas — c'est un mécanisme d'auth entièrement différent (API v1, session/basic auth), donc un chantier d'adaptateur complet, volontairement non ouvert. Et 3.0.6 est la version de référence provisionnée par le Module 1 : c'est le seul terrain validé. Au test de connexion, la version est vérifiée et toute version < 3.0.6 est refusée avec un message explicite (« version 2.10.4 détectée — la plateforme requiert Airflow ≥ 3.0.6 ») — pas d'échec obscur, pas de support partiel.
- **Airflow managés cloud** (MWAA, Cloud Composer, Astronomer) : chacun a son mécanisme de dépôt propriétaire (bucket S3/GCS, pas de SSH). Un adaptateur par fournisseur, à ne construire que sur demande réelle.

**Prérequis** : Modules 0, 1, 2, 3 terminés (les Modules 4, 5, 6 ne sont pas requis, mais le Module 5 bénéficie automatiquement du module : ses `MedallionRun` fonctionnent à l'identique quel que soit l'Airflow ciblé). Ce module s'appuie sur `services/airflow_api.py`, `services/ssh.py`, `services/deploy.py`, les modèles `InfraStack`, `MedallionProject` et l'écran `/medallion` — **à étendre, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

**Aucune dépendance nouvelle.** Tout est déjà présent :
- `httpx` (async) — client de l'API REST Airflow v2, déjà utilisé par `services/airflow_api.py`.
- `paramiko` / `fabric` — accès SFTP pour le déploiement conditionnel, déjà utilisés par `services/ssh.py`.
- `cryptography` (Fernet) — chiffrement des credentials, comme partout.
- Schémas Pydantic v2, migrations Alembic, PostgreSQL applicatif.

Le module est une **réorganisation du modèle** plus qu'un ajout technologique — c'est le signe qu'il est au bon endroit dans l'architecture.

---

## 2. Conventions transverses (héritées & spécifiques)

- **Secrets** : credentials de l'Airflow externe (login/mot de passe API, et le cas échéant clé/mot de passe SSH du bloc de déploiement) chiffrés au repos (Fernet, `APP_SECRET_KEY`), jamais renvoyés en clair au frontend (`••••`), jamais loggués.
- **Compte de service recommandé** : l'UI recommande explicitement au client de créer un **compte Airflow dédié au control plane** avec les rôles minimaux, pas son compte admin personnel. Les rôles requis sont documentés par capacité : pilotage = viewer + op ; déploiement = admin (ou rôle équivalent couvrant connexions + DAG).
- **Ne jamais toucher aux DAG non gérés** : le control plane ne peut pauser/déclencher/supprimer que les DAG dont le `dag_id` correspond à un projet de la plateforme (préfixe `dp_`). Cette règle est appliquée **côté API du control plane** (l'UI seule ne suffit pas).
- **Erreurs** : messages lisibles (« version Airflow non supportée : 2.7 détectée, 3.x requise », « accès SFTP refusé sur /opt/airflow/dags »), jamais de stack trace brute. Timeouts courts sur tous les appels réseau.
- **Idempotence** : re-tester une connexion, relancer un préflight, re-déployer un DAG sur la même instance — tout est rejouable sans effet de bord.
- **Zéro régression** : après migration, tous les projets existants fonctionnent à l'identique ; toutes les nouvelles colonnes ont des défauts sûrs ; le chemin `platform` ne traverse aucun code nouveau susceptible d'échouer.
- **Schémas Pydantic v2**, migrations **Alembic** dédiées, `.env.example` mis à jour.
- **Thème** : sidebar sombre + contenu clair, accent `#E57200`, titres **Space Grotesk**, UI **Inter**, URLs/IDs/chemins en **JetBrains Mono**.
- **Rôles** : consultation et pilotage ouverts à `engineer` ; création/modification/suppression d'une instance externe réservées à `admin` (on manipule les credentials d'un système tiers).

---

## 3. Étape 1 — Instances Airflow : modèle, migration & pilotage (niveau garanti)

### 3.1 Objectif
Promouvoir Airflow en entité de premier rang (`AirflowInstance`), migrer l'existant sans régression, permettre de déclarer un Airflow externe (URL + login/mot de passe), le tester, et le **piloter** : DAG, runs, connexions — en observation pour les DAG du client, en pilotage complet pour ceux de la plateforme. **Aucun déploiement à ce stade** : le niveau garanti d'abord.

### 3.2 Modèle (nouvelle table + migration à valeur dérivée)

`AirflowInstance` (SQLAlchemy 2.x + Alembic) :
- `id`, `name`, `created_at`
- **`origin`** (`platform | external`) — le champ décisif, même pattern que `data_sources` :
  - `platform` : dérivée d'une stack du Module 1 ; paramètres en lecture seule, cycle de vie lié à la stack (créée au deploy, désactivée au down).
  - `external` : déclarée par l'utilisateur, CRUD complet (admin).
- `stack_id` (FK `infra_stacks`, nullable — renseigné si `origin=platform`)
- **API** : `base_url`, `api_version` (`v2` seul supporté en v1), `airflow_version` (str — version détectée au test, ex. `3.0.6`), `username`, `secret_encrypted`, `verify_tls` (bool, défaut `true`)
- **Déploiement (optionnel, étape 2)** : `deploy_access` (JSONB chiffré — `ssh_host`, `ssh_port`, `ssh_user`, `auth_method`, secret, `dags_path`, `dbt_path`) — nullable ; absent = instance pilotable mais non déployable.
- **Capacités** : `capabilities` (JSONB — résultat du dernier préflight : `{deployable: bool, checks: {...}, checked_at}`) — défaut `{deployable: false}` pour `external`, `{deployable: true}` pour `platform` (toujours déployable par construction).
- `status` (`unknown | reachable | unreachable | unsupported_version`), `last_checked_at`

**Migration (le cœur du zéro-régression)** :
1. Créer `airflow_instances`.
2. Pour chaque `InfraStack` contenant Airflow → créer une `AirflowInstance` `origin=platform` (base_url, credentials, chemins `dags/`/`dbt/` dérivés de la stack — informations déjà connues du control plane).
3. Ajouter `MedallionProject.airflow_instance_id` (FK), backfill : chaque projet reçoit l'instance créée depuis son ancienne `airflow_stack_id`.
4. Supprimer `airflow_stack_id`.
Après migration : chaque projet pointe **le même Airflow qu'avant**, aucun DAG redéployé, aucun run interrompu.

**Auto-enregistrement continu** : `services/deploy.py` — au déploiement d'une stack contenant Airflow, créer/réactiver son `AirflowInstance` `platform` ; au `down`, la désactiver (même mécanique que l'auto-enregistrement des `data_sources`, spec principale §6.4).

### 3.3 Services
- `services/airflow_api.py` : **changement minimal** — les fonctions prennent désormais un `AirflowInstance` (ou sa config résolue) au lieu d'une stack. Un seul point de résolution : `get_airflow_config(instance)` déchiffre et renvoie URL + credentials + chemins. Tout le reste (token JWT, connexions, dépôt/reparse, runs, logs) est inchangé.
- **Vérification de version au test — plancher strict 3.0.6** : appeler `GET /api/v2/version`, parser la version retournée et la comparer **sémantiquement** (comparaison de tuples `(major, minor, patch)`, pas de comparaison de chaînes — `3.0.10` > `3.0.6` doit passer, une comparaison lexicale le raterait). Trois issues :
  - version ≥ 3.0.6 → OK, `airflow_version` enregistrée, on poursuit le test des credentials ;
  - version < 3.0.6 (y compris tout 2.x) → `status=unsupported_version`, message explicite avec la version détectée et le plancher requis ; l'instance est enregistrable mais **inutilisable** (aucun pilotage, aucun déploiement) tant que le client n'a pas migré ;
  - endpoint v2 injoignable (probable Airflow 2.x, API v1 seule) → même statut, message « API v2 non détectée — la plateforme requiert Airflow ≥ 3.0.6 ».
  Ce plancher est une **constante de configuration** (`AIRFLOW_MIN_VERSION = "3.0.6"`), pas une valeur en dur éparpillée — pour pouvoir la relever un jour sans chasse au trésor.
- **Marquage de propriété** : helper `is_platform_dag(dag_id)` (préfixe `dp_`) utilisé par tous les endpoints de pilotage — pause/trigger refusés côté API sur un DAG non géré.

### 3.4 Endpoints (`/api/airflow-instances`)
- `GET /` — liste (origin, URL, statut, version, deployable, dernier test).
- `POST /` (**admin**) — déclarer une instance externe : nom, URL, username, mot de passe, verify_tls.
- `GET /{id}` · `PUT /{id}` (**admin**, external seulement) · `DELETE /{id}` (**admin**, external seulement — refusé si des projets y sont liés).
- `POST /{id}/test` — joignabilité + version + validité des credentials (token obtenu). Met à jour `status`.
- `GET /{id}/dags` — liste des DAG avec un marqueur `managed` (préfixe `dp_`) / `observed` (les autres).
- `PATCH /{id}/dags/{dag_id}` (pause/unpause) · `POST /{id}/dags/{dag_id}/runs` (trigger) — **refusés si le DAG n'est pas `managed`**.
- `GET /{id}/dags/{dag_id}/runs` · `GET /{id}/dags/{dag_id}/runs/{run_id}` — lecture ouverte aux deux catégories (observation).
- `GET /{id}/connections` · `POST /{id}/connections` (accepte `{from_data_source_id}` comme au Module 1).

### 3.5 Frontend
Route `/orchestrators` (sidebar, section **Infrastructure**) :
- **Liste des instances** : nom, origine (badge « Géré par la plateforme » / « Externe »), URL (mono), version, statut, pastille deployable/pilotable-seul.
- **Ajout d'une instance externe** (drawer, admin) : nom, URL, username, mot de passe (masqué), verify_tls, **« Tester la connexion »** (résultat : joignable + version + credentials valides). Note UI recommandant un compte de service dédié avec rôles minimaux.
- **Détail d'une instance** :
  - **DAG** : deux sections — « Gérés par la plateforme » (pilotage complet : pause, trigger, dernier run) et « Observés » (lecture seule : état, dernier run, lien vers l'UI Airflow du client). La séparation visuelle porte la règle de cohabitation.
  - **Connexions** : lister, créer (dont « depuis une source »).
  - Lien « Ouvrir Airflow » (nouvel onglet).
- Le **sélecteur du projet médaillon** (création/édition) passe de « stack Airflow » à « instance Airflow » : liste les `platform` et les `external` — ces dernières grisées avec mention « non déployable (préflight requis) » tant que `capabilities.deployable` est faux.

### 3.6 Définition du « terminé » (étape 1)
1. Migration : les projets existants pointent leur `AirflowInstance` `platform` et fonctionnent à l'identique (build, run, suivi) — zéro action utilisateur.
2. Je déclare un Airflow externe (URL + login/mdp), le test valide joignabilité, **version ≥ 3.0.6** et credentials ; un Airflow 2.x ou un 3.0.x antérieur à 3.0.6 est refusé avec un message affichant la version détectée et le plancher requis ; un 3.0.10 ou 3.1 passe (comparaison sémantique, pas lexicale).
3. Sur l'instance externe : je vois les DAG du client en observation (état, runs) et je ne peux **pas** les pauser/déclencher (refus API, pas seulement UI).
4. Je crée une connexion Airflow sur l'instance externe depuis une `data_source`.
5. Le déploiement d'une nouvelle stack Airflow (Module 1) auto-enregistre son instance `platform` ; le `down` la désactive.
6. Aucun secret en clair ; gestion des instances externes réservée à `admin`. Thème respecté.

---

## 4. Étape 2 — Préflight & déploiement médaillon sur Airflow externe (niveau conditionnel)

### 4.1 Objectif
Permettre à un projet médaillon de cibler un Airflow externe **si et seulement si** cet Airflow passe un **check de compatibilité explicite**. Le préflight transforme une promesse risquée (« ça devrait marcher ») en capacité vérifiée (« c'est vérifié, voilà la checklist »). Un item rouge = pas de déploiement possible, message clair — jamais d'échec découvert en plein build.

### 4.2 Le préflight (la pièce maîtresse)
Déclenché manuellement (`POST /{id}/preflight`) après renseignement du bloc `deploy_access`. Vérifie, dans l'ordre, et enregistre chaque résultat dans `capabilities.checks` :

1. **API v2 joignable + version ≥ 3.0.6 + token** (déjà couvert par le test de connexion — re-vérifié, car l'Airflow du client peut avoir été rétrogradé ou changé depuis).
2. **Accès SFTP au `dags_path`** : connexion SSH, écriture d'un fichier témoin (`.dp_preflight`), lecture, suppression. Échec = pas de droits, ou chemin faux.
3. **Détection git-sync / lecture seule** : si le fichier témoin disparaît dans les secondes qui suivent (resynchronisation) ou si l'écriture échoue sur un montage RO → le dossier est géré par un mécanisme externe, dépôt direct impossible. Signalé explicitement : « le dossier dags/ semble géré par git-sync ou un déploiement CI — le dépôt direct sera écrasé ».
4. **Accès SFTP au `dbt_path`** : même vérification (fichier témoin).
5. **dbt présent** : exécution de `dbt --version` via SSH (dans le contexte où Airflow exécute — chemin/virtualenv à renseigner dans `deploy_access` si nécessaire). Version capturée.
6. **Dépendances Python de l'ingestion** : vérification de la présence des paquets requis par les tâches générées (`pandas`, drivers) dans l'environnement Airflow — via une commande SSH (`python -c "import ..."`) ou un DAG de vérification jetable.
7. **Reparse fonctionnel** : dépôt d'un DAG témoin minimal (`dp_preflight_check`), reparse via l'API, vérification qu'il apparaît, suppression.

`capabilities.deployable = true` **uniquement si tous les checks passent**. Le résultat est daté ; un préflight vieux de plus de N jours est signalé comme périmé (l'environnement client peut avoir changé).

### 4.3 Services
- `services/airflow_preflight.py` (nouveau) : orchestration des 7 checks, écriture de `capabilities`, nettoyage garanti des artefacts témoins (fichiers, DAG de test) même en cas d'échec intermédiaire (try/finally).
- `services/deploy.py` / `services/airflow_api.py` : le chemin de build du médaillon (dépôt dbt + DAG) lit désormais `dags_path`/`dbt_path` depuis l'instance — **même code pour `platform` et `external`**, seule la provenance des chemins diffère.
- **Garde au build** : `POST /{pid}/build` refuse (message explicite) si l'instance ciblée est `external` avec `capabilities.deployable != true`. La garde est côté API.

### 4.4 Endpoints
- `PUT /api/airflow-instances/{id}/deploy-access` (**admin**) — renseigner/modifier le bloc SSH + chemins (secrets chiffrés).
- `POST /api/airflow-instances/{id}/preflight` — lance les checks, renvoie la checklist détaillée.
- `GET /api/airflow-instances/{id}/preflight` — dernier résultat (checks, dates).
- Les endpoints médaillon existants (`/build`, `/run`…) sont **inchangés** — ils appliquent simplement la garde.

### 4.5 Frontend
- Détail d'une instance externe : section **« Capacité de déploiement »** — formulaire `deploy_access` (hôte, port, user, méthode d'auth, chemins `dags/` et `dbt/`), bouton **« Lancer le préflight »**, et la **checklist résultat** (7 items, vert/rouge, message par item, date du dernier check, badge « périmé » si trop ancien).
- Dans le sélecteur d'instance du projet médaillon : les externes deviennent sélectionnables dès que `deployable=true` ; sinon grisées avec lien direct vers le préflight de l'instance.
- Au « Build & déployer » d'un projet ciblant une instance externe : le stepper existant (spec principale §8.6) affiche une étape supplémentaire « Vérification de la cible » (re-check rapide API + SFTP) avant la génération.

### 4.6 Définition du « terminé » (étape 2)
1. Je renseigne le `deploy_access` d'une instance externe et je lance le préflight : la checklist détaillée s'affiche, chaque item avec son message.
2. Sur un Airflow dont le `dags/` est en git-sync, le préflight le détecte et l'explique — `deployable` reste faux.
3. Sur un Airflow externe conforme (SFTP OK, dbt présent, dépendances OK) : `deployable=true`, je lie un projet médaillon à cette instance, « Build & déployer » génère, dépose et déploie le DAG (`dp_<project>`), visible dans l'Airflow du client **à côté de ses DAG, intacts**.
4. « Exécuter » lance le run ; le suivi (`MedallionRun`, onglet Runs, et Module 5 si présent) fonctionne à l'identique d'une instance `platform`.
5. Un build vers une instance non deployable est refusé avec un message explicite pointant le préflight.
6. Les artefacts témoins du préflight (fichiers, DAG de test) sont toujours nettoyés, même après un échec. Aucun secret en clair.

---

## 5. Modèle de données (récapitulatif)

- `airflow_instances` — `origin` ∈ {platform, external} ; `platform` dérivées des stacks (auto-enregistrées), `external` déclarées (admin).
- `medallion_projects.airflow_instance_id` — remplace `airflow_stack_id` (migration à valeur dérivée, zéro régression).
- `capabilities` (JSONB sur l'instance) — résultat du préflight ; `deployable` conditionne le build ; `platform` toujours deployable par construction.

Liens clés : un `MedallionProject` pointe une `AirflowInstance` (quel que soit son origin) ; une `InfraStack` Airflow possède son instance `platform` ; les DAG `dp_*` sont les seuls pilotables, les autres sont observés.

---

## 6. Roadmap de construction

1. **Étape 1 — Instances & pilotage** : modèle `AirflowInstance`, migration à valeur dérivée, auto-enregistrement `platform`, CRUD externe + test + détection de version, pilotage API (DAG gérés vs observés), écran `/orchestrators`, sélecteur du projet médaillon. Démo = §3.6.
2. **Étape 2 — Préflight & déploiement** : bloc `deploy_access`, `services/airflow_preflight.py` (7 checks, nettoyage garanti), garde au build, checklist frontend, étape « Vérification de la cible » dans le stepper. Démo = §4.6.

Construire strictement dans cet ordre : l'étape 2 suppose le modèle, la migration et le pilotage de l'étape 1. La migration de l'étape 1 est le moment de vigilance maximale du module — la valider sur une base contenant des projets réels avant toute suite. À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 7. Définition du « terminé » global

Un client qui possède déjà son Airflow le connecte au control plane avec une URL et un compte de service : il voit ses DAG en observation, et la plateforme peut créer des connexions et suivre les runs. S'il fournit en plus un accès fichier vérifié — le préflight valide SFTP, absence de git-sync, présence de dbt et des dépendances — ses projets médaillon se déploient sur **son** Airflow, préfixés `dp_`, à côté de ses DAG qui restent intacts et intouchables par construction. Les Airflow déployés par la plateforme deviennent des instances `platform`, toujours déployables, et tous les projets existants fonctionnent à l'identique après une migration transparente. Piloter est garanti, déployer est vérifié avant d'être promis, les versions non supportées et les dossiers en git-sync sont détectés et expliqués plutôt que subis, et aucun secret n'est manipulé en clair.

---

## 8. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Versions antérieures à 3.0.6** : volontairement non supportées, et ce n'est pas une simple option à activer — l'auth pré-3.x (pas de `/auth/token`) et l'API v1 constituent un adaptateur complet à écrire et tester. Ne l'envisager que si un client stratégique l'exige **et** refuse de migrer ; dans la plupart des cas, accompagner la montée de version du client vers ≥ 3.0.6 sera moins coûteux et plus sain que de maintenir deux chemins d'auth.
- **Airflow managés** (MWAA, Composer, Astronomer) : un adaptateur de dépôt par fournisseur (S3/GCS au lieu de SFTP). Le découpage piloter/déployer du module s'y prête : le niveau pilotage fonctionnerait immédiatement, seul le mécanisme de dépôt change.
- **Dépôt via Git** : pour les clients en git-sync, au lieu d'un constat d'impossibilité, un mode « dépôt par commit » (le control plane pousse le DAG dans le repo du client via un token) serait la réponse naturelle. C'est un canal de déploiement de plus, pas un changement d'architecture.
- **Supervision multi-orchestrateurs** : le futur module « monitoring des pipelines » (Module 5 §9) agrégera naturellement les runs de toutes les instances, platform et external — le modèle `AirflowInstance` est exactement la maille qu'il lui faudra.
