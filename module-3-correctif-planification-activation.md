# Module 3 — Correctif : Planification & activation automatique des pipelines médaillon — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » (§8, Module Médaillon) et du Module 7 (Airflow platform + external). Construis **strictement dans l'ordre des deux étapes** (§6), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner.

---

## 0. Vision & ordre de dépendance

Aujourd'hui, un projet médaillon se build, se déploie, et **reste inerte**. Le DAG apparaît dans Airflow mais ne se déclenche jamais seul : il faut ouvrir l'UI Airflow et cliquer sur le trigger à la main. Or un pipeline de données a vocation à tourner **sur un rythme** — chaque nuit, chaque heure, chaque lundi. La planification est le comportement par défaut attendu d'un orchestrateur ; l'exécution manuelle est le cas particulier, pas l'inverse.

**Le champ existe déjà, seul le câblage manque.** `MedallionProject.schedule` (cron, nullable) est dans le modèle depuis l'origine (spec principale §8.3), et l'UX prévoit un « sélecteur de planning (cron en clair) » (§8.6). Ce correctif ne touche **pas** le modèle de données : il branche ce champ existant sur deux points de code qui l'ignoraient jusqu'ici — le rendu du DAG et le chemin de build.

**Diagnostic — deux conditions Airflow, toutes deux manquantes.** Pour qu'un DAG s'exécute automatiquement, deux choses doivent être vraies *simultanément* :
1. Le DAG doit porter un `schedule=` non nul. Si `dag_render.py` génère le DAG sans injecter `project.schedule`, on obtient `schedule=None` → déclenchement manuel uniquement.
2. Le DAG doit être **actif (unpaused)**. Airflow met tout nouveau DAG **en pause à la création** (`AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION=true`, défaut). Même avec un cron correct, tant que personne ne l'active, il ne se déclenche jamais seul.

C'est la conjonction de ces deux manques qui produit le symptôme observé : DAG déployé, mais qui n'avance que sur clic manuel.

**Parti pris central : le contrat décide, le code exécute — jusque dans la planification.** Le champ `schedule` est un élément du contrat déclaratif du projet, au même titre que la lignée ou le SQL des modèles. Le control plane le lit et matérialise deux choses de façon déterministe : le `schedule=` dans le fichier DAG, et l'activation du DAG au déploiement. Aucune décision d'activation n'est prise dans Airflow ou laissée à la discipline de l'utilisateur — elle est portée par le contrat.

**Parti pris d'activation : côté control plane, jamais par config globale.** L'activation se fait par un appel API explicite, par projet, après build (le `PATCH /dags/{dag_id}` pause/unpause existe déjà — Module 1 §6.5, Module 7 §3.4). On **rejette** l'alternative « poser `DAGS_ARE_PAUSED_AT_CREATION=false` dans le compose Airflow » : c'est un interrupteur global aveugle qui activerait *tous* les `dp_*` (y compris les projets voulus manuels), et surtout **il ne fonctionne pas sur un Airflow externe** (Module 7 — on ne possède pas sa config). L'appel API, lui, marche à l'identique sur `platform` et `external`. Le comportement reste ainsi confiné au chemin déclaratif que le control plane maîtrise de bout en bout.

**Parti pris de source de vérité : le cron est cuit dans le fichier DAG.** Le `schedule=` est rendu dans le `.py`. Modifier le planning après déploiement est donc une modification du pipeline déployé : cela pose `has_pending_changes=true` et exige un **redéploiement**, exactement comme un changement de SQL ou de lignée. On ne patche pas le schedule à chaud via l'API : le fichier DAG reste l'unique source de vérité (invariant déclaratif du module).

**Correctif non régressif.** Un projet sans `schedule` (nul) se comporte **exactement comme aujourd'hui** : DAG déployé en pause, déclenchement manuel via « Exécuter maintenant » ou le trigger Airflow. Aucun projet existant ne change de comportement tant que l'utilisateur ne renseigne pas de cron. Le modèle de données est inchangé — aucune migration.

**Prérequis** : Module 3 (Médaillon) terminé. Module 7 recommandé mais non requis (le correctif marche identiquement sur `platform` et `external` ; sur `external`, l'activation suppose seulement que le DAG soit `managed`, ce qui est vrai par construction pour tout `dp_*`). Ce correctif s'appuie sur `services/dag_render.py`, `services/airflow_api.py`, le chemin `POST /{pid}/build` et l'écran `/medallion` — **à étendre, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

Tout se passe dans le backend du control plane (Python 3.12, FastAPI async, SQLAlchemy 2.x, Pydantic v2) et dans le template Jinja2 du DAG. **Aucune dépendance ajoutée**, ni au backend, ni à l'image Airflow. Le correctif est purement du câblage entre existants.

Rappel Airflow 3.0.6 mobilisé :
- Le paramètre DAG s'appelle `schedule=` (et non l'ancien `schedule_interval=`). Il accepte une chaîne cron (`"0 6 * * *"`), un preset (`"@daily"`), un `timedelta`, ou `None`.
- L'activation programmatique : `PATCH /api/v2/dags/{dag_id}` avec `{"is_paused": false}` — déjà encapsulé dans `services/airflow_api.py` (méthode pause/unpause). Idempotent.

---

## 2. Conventions transverses (héritées)

- **Nommage** : les DAG restent préfixés `dp_<project>` ; aucun changement de convention.
- **Secrets** : aucun secret manipulé par ce correctif (le cron n'est pas un secret).
- **`external` vs `platform`** : le chemin de code est unique ; seule la résolution de l'instance Airflow diffère, déjà gérée par le Module 7. L'activation via `PATCH .../dags/{dag_id}` n'est autorisée que sur un DAG `managed` — vrai par construction pour tout `dp_*` généré par la plateforme.
- **Idempotence** : le rendu du DAG et l'appel unpause sont idempotents ; rejouer un build ne produit aucun effet de bord.

---

## 3. Décisions d'architecture (à valider)

**Décision A — activation côté control plane, pas config Airflow globale.** *(cf. §0)* On garde le défaut `dags_are_paused_at_creation=true` et on active explicitement par projet après build. Alternative rejetée : flag global dans le compose (aveugle, inopérant sur `external`). **Retenu : A.**

**Décision B — changer le planning = redéploiement.** Le cron étant cuit dans le `.py`, toute modification de `schedule` pose `has_pending_changes=true` et route vers « Redéployer ». Pas de patch API à chaud. **Retenu : B.**

**Décision C — deux modes explicites dans l'UI.** Le formulaire de projet propose « **Planifié** » (cron en clair + presets courants : `@hourly`, `@daily`, `@weekly`, ou saisie libre validée) vs « **Manuel uniquement** » (`schedule=null`). Pas un simple champ texte nu. **Retenu : C.**

**Décision D — `catchup=False` et `start_date` figé, par défaut et non négociable en v1.** Au rendu du DAG :
- `catchup=False` systématiquement — sans quoi l'activation d'un DAG au `start_date` ancien déclenche un rattrapage massif de tous les intervalles manqués. Le rattrapage volontaire reste couvert par le backfill explicite existant (`?backfill_from=&backfill_to=`).
- `start_date` = **date littérale figée** (date de création du projet, rendue en dur dans le `.py`), jamais `datetime.now()` (anti-pattern : start_date mouvant, le scheduler ne peut plus raisonner sur les intervalles). **Retenu : D.**

---

## 4. Étape 1 — Rendu du DAG planifié

### 4.1 Objectif
Que le fichier DAG généré reflète le champ `schedule` du projet, avec les garde-fous de la Décision D. Un projet planifié produit un DAG qui *sait* quand tourner ; un projet manuel produit un DAG à `schedule=None`, à l'identique de l'actuel.

### 4.2 `services/dag_render.py`
Le template Jinja2 du DAG lit désormais `project.schedule` et `project.created_at` :
- `schedule={{ '"' + project.schedule + '"' if project.schedule else 'None' }}` — chaîne cron entre guillemets si renseignée, `None` sinon.
- `start_date=datetime({{ created_year }}, {{ created_month }}, {{ created_day }})` — date de création rendue en littéral figé (pas d'appel dynamique dans le `.py`).
- `catchup=False` — en dur.

Aucune autre partie du template ne change (la séquence `ingest_bronze_* → dbt run --select silver → dbt run --select gold → dbt test` est intacte, le gate qualité est préservé).

### 4.3 Validation du cron
- `services/schedule.py` (nouveau, minimal) : valide une chaîne cron à 5 champs (via `croniter` si déjà présent, sinon une validation regex + parsing léger — pas de nouvelle dépendance lourde). Rejette une saisie invalide **au moment de l'édition du projet** (côté API, `PUT /{pid}`), avec un message clair (« expression cron invalide : 5 champs attendus »). Les presets (`@hourly`, `@daily`, `@weekly`) sont acceptés tels quels.
- Une expression cron invalide n'atteint **jamais** le rendu du DAG : la garde est en amont, à l'écriture du contrat.

### 4.4 Endpoints
- `PUT /api/medallion/projects/{pid}` : accepte `schedule` (cron | preset | null), valide via `services/schedule.py`. Un `schedule` modifié sur un projet déjà déployé pose `has_pending_changes=true` (même mécanique que l'édition d'un dataset).
- `POST /{pid}/preview` : le SQL dbt + DAG générés reflètent le `schedule` courant (l'utilisateur voit le `schedule=` dans l'aperçu du DAG avant de déployer).
- Aucun endpoint nouveau ; aucun contrat existant cassé.

### 4.5 Frontend
- Contrôles en tête de projet (§8.6) : le « sélecteur de planning » devient un **choix à deux modes** — bascule « Planifié / Manuel uniquement ». En mode planifié : boutons presets (`@hourly` / `@daily` / `@weekly`) + champ cron libre avec validation inline et **traduction en clair** (« tous les jours à 06:00 »). En mode manuel : champ masqué, `schedule=null`.
- L'aperçu (`preview`) affiche le `schedule=` du DAG rendu, pour que l'utilisateur vérifie avant déploiement.

### 4.6 Définition du « terminé » (étape 1)
1. Je passe un projet en « Planifié — `0 6 * * *` », l'UI affiche « tous les jours à 06:00 » ; l'aperçu du DAG montre `schedule="0 6 * * *"`, `catchup=False`, un `start_date` figé.
2. Une expression cron invalide est refusée à la saisie, message clair, le DAG n'est pas rendu.
3. Un projet en « Manuel uniquement » rend un DAG à `schedule=None` — strictement identique à l'actuel.
4. Modifier le `schedule` d'un projet déployé pose le badge « à redéployer ». Zéro régression sur les projets sans planning.

---

## 5. Étape 2 — Activation automatique au déploiement

### 5.1 Objectif
Qu'un projet planifié se retrouve, après build, **actif dans Airflow sans intervention** — plus aucun clic manuel pour démarrer le rythme. Un projet manuel reste déployé en pause, comme aujourd'hui.

### 5.2 Chemin de build (`POST /{pid}/build`)
Après le dépôt + reparse du DAG (étapes existantes), une étape finale conditionnelle :
- **Si `project.schedule` est renseigné** → appel `services/airflow_api.py` unpause (`PATCH /api/v2/dags/{dag_id}` `{"is_paused": false}`). Le rapport de build mentionne « pipeline activé — planifié : `<cron>` ».
- **Si `project.schedule` est nul** → aucune action ; le DAG reste en pause (`status=deployed`, mode manuel). Le rapport mentionne « pipeline déployé — déclenchement manuel ».

L'appel unpause est **idempotent** et **confiné aux DAG `managed`** (`dp_*`) : sur `platform` comme sur `external`, la garde du Module 7 s'applique déjà. Un échec de l'unpause n'invalide pas le build (le DAG est déposé) mais est remonté dans le rapport comme avertissement, avec un bouton « Activer » manuel en repli.

### 5.3 Statut projet
- `MedallionProject.status` : un projet planifié et activé porte `deployed` ; le badge d'état de tête de projet gagne la nuance « **planifié (cron)** » à côté de « en pause » / « manuel » / « dernier run OK-KO ». Aucune nouvelle valeur d'enum obligatoire — la distinction planifié/manuel se lit de `schedule` (nul ou non) croisé avec l'état pause/unpause Airflow, déjà remonté par `GET /{id}/dags`.
- Le `POST /{pid}/pause` existant reste le moyen de suspendre un projet planifié sans le dé-planifier (le `schedule` reste dans le contrat, le DAG est juste mis en pause). `POST /{pid}/unpause` le réactive.

### 5.4 Redéploiement sur changement de planning
Changer le `schedule` (étape 1) pose `has_pending_changes=true`. « Redéployer » re-rend le DAG avec le nouveau cron, le redépose, le reparse, et **ré-applique l'activation** (unpause si `schedule` non nul, rien sinon). Le nouveau planning prend effet sans manipulation Airflow manuelle.

### 5.5 Frontend
- Le stepper « Build & déployer » (§8.6) gagne une étape terminale visible : « **Activation du pipeline** » — affichée « activé (planifié) » ou « déployé (manuel) » selon le contrat.
- Le badge d'état de tête de projet distingue « Planifié · tous les jours 06:00 » de « Manuel » et « En pause ».

### 5.6 Définition du « terminé » (étape 2)
1. Je build un projet « Planifié — `0 6 * * *` » : le DAG apparaît dans Airflow **déjà actif**, et se déclenche seul à 06:00 le lendemain, sans que j'ouvre l'UI Airflow.
2. Je build un projet « Manuel » : le DAG est déployé **en pause**, comme aujourd'hui ; « Exécuter maintenant » le déclenche.
3. Aucun rattrapage massif ne se produit à l'activation (`catchup=False` vérifié : un seul run se planifie au prochain intervalle).
4. Je change le cron d'un projet planifié → « à redéployer » → « Redéployer » applique le nouveau rythme, le DAG reste actif au nouveau planning.
5. `POST /{pid}/pause` suspend un projet planifié sans effacer son cron ; `unpause` le réactive. Sur une instance `external` (Module 7), le comportement est identique. Zéro régression : les projets sans planning restent manuels, déployés en pause.

---

## 6. Roadmap de construction

1. **Étape 1 — Rendu du DAG planifié** : `dag_render.py` (injection `schedule` + `catchup=False` + `start_date` figé), `services/schedule.py` (validation cron), `PUT /{pid}` (validation + `has_pending_changes`), aperçu, UI deux modes. Démo = §4.6.
2. **Étape 2 — Activation automatique au déploiement** : étape conditionnelle d'unpause dans `POST /{pid}/build`, badge d'état planifié/manuel, ré-activation au redéploiement, repli manuel sur échec unpause. Démo = §5.6.

Construire strictement dans cet ordre : l'étape 2 suppose que le DAG rendu porte déjà le bon `schedule` (étape 1). À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 7. Définition du « terminé » global

Un data engineer crée un projet médaillon, choisit « Planifié — tous les jours à 06:00 », et build. Le DAG se dépose dans Airflow **déjà actif** et se déclenche seul au prochain intervalle, sans qu'il ouvre jamais l'UI Airflow ni ne clique sur un trigger. Un projet laissé en « Manuel uniquement » se comporte exactement comme avant le correctif : déployé en pause, déclenché à la demande. Changer le planning d'un projet pose un badge « à redéployer » et applique le nouveau rythme au redéploiement. Aucun rattrapage massif ne surprend l'utilisateur. Le comportement est identique sur un Airflow `platform` et sur un Airflow `external` du client. Aucune ligne du modèle de données n'a changé, aucune migration n'a tourné, aucun projet existant sans planning n'a été modifié.

---

## 8. Hors périmètre (explicitement)

- **Config Airflow globale d'auto-activation** (`DAGS_ARE_PAUSED_AT_CREATION=false`) : rejetée par la Décision A — aveugle et inopérante sur `external`.
- **Patch du planning à chaud via l'API** (sans redéploiement) : rejeté par la Décision B — casserait l'invariant « le fichier DAG est la source de vérité ». Le redéploiement est le chemin unique.
- **Calendriers avancés Airflow** (datasets/timetables, dépendances inter-DAG, `data_interval` custom) : au-delà du cron simple. À n'ouvrir que sur un besoin client réel et mesuré, dans un module dédié.
- **Fenêtres d'exécution / SLA / alerting sur retard de run** : relèvent du Module 5 (monitoring), pas de ce correctif de planification.
- **Fuseaux horaires par projet** : la v1 rend le cron dans le fuseau par défaut d'Airflow. Un `timezone` par projet est une évolution v2 naturelle (champ à ajouter à `MedallionProject`, rendu en `pendulum.timezone` dans le DAG), à ne pas anticiper ici.
