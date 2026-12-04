# Module 6 — Extension : File Watcher & ingestion récurrente de fichiers — Spécification de construction

> Document de spécification à utiliser avec Claude Code, en complément de la spec principale « Data Plateforme by Delomid IT » et **du Module 6 (Import de fichiers)**, dont il est l'évolution annoncée (§8 « Import récurrent »). Il réutilise aussi les **canaux de notification du Module 5** (§Étape 4). Construis **strictement dans l'ordre des trois étapes** (§6), par incréments visibles, avec des commits clairs et une démo par « Définition du terminé ». Réutilise l'existant, ne recrée rien. Pose une question si un choix d'architecture est ambigu plutôt que de deviner.

---

## 0. Vision & ordre de dépendance

Le Module 6 sait avaler un fichier **quand un humain le dépose et clique**. Il produit un **contrat persisté** (`column_mapping` + `contract_hash` + cible) et un chemin de réimport en un clic (`POST /{id}/reimport`). Ce qui manque, c'est le **déclencheur** : en mission réelle, la donnée n'arrive pas par un clic, elle arrive par un **dépôt** — un CSV chaque nuit sur un bucket, un export quotidien de l'ERP dans un répertoire, un fichier de reprise poussé par un système tiers. Aujourd'hui il faut un humain tous les matins pour rejouer l'import. Ça ne tient pas en production.

**Parti pris central : la surveillance est un *déclencheur au-dessus d'un contrat existant*, pas un nouveau pipeline.** Un `FileWatch` ne redéclare ni schéma, ni cible, ni format. Il pointe un `FileImport` déjà validé et se contente de répondre à une question : « un fichier neuf et complet, qui matche ce motif, est-il apparu à cet emplacement ? ». Si oui, il **rejoue le contrat M6**. Toute la logique d'archive, d'inférence figée, de cast et d'écriture est déjà écrite ; on ne la réécrit pas, on la **déclenche**.

**Parti pris hérité et non négociable : le fichier n'atteint jamais Airflow.** C'est l'invariant fondateur du Module 6 (§0, §4.2). La surveillance vit **entièrement dans le control plane**, exactement comme l'import ponctuel. On ne pose pas de `FileSensor` Airflow — cela ressusciterait le transport de fichiers et le parsing CSV/Excel/XML dans l'image Airflow, précisément ce que le Module 6 a supprimé. Le DAG médaillon continue de lire `imports.admissions` comme une table SQL ordinaire, sur **son propre** cron (Module 3), sans jamais savoir qu'un fichier existe.

**Conséquence directe et voulue : découplage total du run.** Le watcher alimente `imports.*` ; le pipeline lit `imports.*` plus tard, sur son planning. Une panne du watcher **ne fait jamais échouer un run** : elle se traduit par une table non rafraîchie, que le Module 5 détecte comme une **dérive de fraîcheur**. Les deux modules se répondent naturellement.

**Parti pris de sécurité en mode non-supervisé : on ne devine jamais.** Un import ponctuel peut ouvrir un modal quand la forme est ambiguë. Un watcher, lui, tourne sans humain. Donc face à une **dérive de forme** (colonne apparue/disparue), il ne s'adapte pas en silence : il **rejette proprement, met en quarantaine, et alerte**. Modifier un schéma cible sans validation humaine est un anti-pattern, surtout en Santé / secteur public.

**Module optionnel et non régressif.** Aucun modèle existant n'est modifié : `FileImport` est **référencé** par clé étrangère, jamais altéré. Un projet qui n'a aucune surveillance se comporte à l'identique. Aucun conteneur n'est déployé chez le tenant (comme le Module 5).

**Portée assumée de la v1.** Transports **MinIO** (bucket + préfixe) et **répertoire local monté**. Ils couvrent l'essentiel des dépôts réels. Le transport **SFTP** — le classique des chaînes ETL — est la première extension, câblée sur `services/ssh.py` qui sait déjà faire du SFTP ; il est laissé hors v1 tant qu'un signal client ne le réclame pas (Décision D).

**Prérequis** : **Module 6 terminé** (Étapes 1 et 2 au minimum — il faut un `FileImport` avec un contrat et un chemin de réimport). Module 5 Étape 4 recommandé (canaux de notification à réutiliser) ; à défaut, les alertes restent visibles à l'écran et l'envoi externe est un no-op propre. Ce module s'appuie sur `services/file_import.py` (archive + réimport), les connexions `data_sources` type `minio`, le modèle `FileImport`, l'écran `/imports` et le nœud origine du canvas médaillon (Module 6 §4.5) — **à étendre par enrichissement, pas à recréer**.

---

## 1. Stack technique (rappel & ajouts)

Tout se passe **dans le backend du control plane** (Python 3.12, FastAPI async, SQLAlchemy 2.x, Alembic, Pydantic v2). **Rien n'est ajouté à l'image Airflow** — c'est, comme au Module 6, tout l'intérêt.

**Aucune dépendance nouvelle.** La scrutation périodique est une **boucle `asyncio` in-process** démarrée dans le `lifespan` FastAPI (Décision B). On réutilise :
- `minio` (déjà présent) — listage et lecture des objets d'un bucket.
- `pathlib` / `os` (stdlib) — listage et lecture d'un répertoire monté.
- `services/file_import.py` (Module 6) — archive brute d'abord, réimport avec vérification du contrat.
- `NotificationChannel` + le chemin d'envoi de `services/quality_notify.py` (Module 5) — email (SMTP Module 0) et webhook (`httpx`).
- `pg_try_advisory_lock` (Postgres, natif) — garantir un seul scruteur actif même en multi-worker.

Aucun moteur distribué, aucun ordonnanceur externe : cohérent avec la spec principale (§8.4), le Module 6 (§1) et le Module 5 (« le module vit entièrement dans le control plane »).

---

## 2. Conventions transverses (héritées)

- **Le fichier n'atteint jamais Airflow.** Rappel de l'invariant Module 6, réaffirmé ici comme contrainte de conception : aucune tâche, aucun sensor, aucun parsing côté Airflow.
- **Archive avant parsing.** Tout fichier détecté passe par `services/file_import.py`, qui **archive le brut dans MinIO avant tout traitement** (Module 6 §3.3). Le watcher n'ajoute aucun chemin d'écriture de table : il ne fait que fournir le fichier au réimport existant.
- **Secrets** : les identifiants de transport passent par les `data_sources` existantes (MinIO, secrets Fernet, `APP_SECRET_KEY`). **Jamais de credential dans le code, une `location`, ni un log.**
- **Schémas Pydantic v2** en entrée/sortie, validation stricte ; migrations **Alembic** dédiées ; `.env.example` mis à jour (clé de verrou consultatif, tick de base).
- **Zéro régression** : aucun modèle existant modifié ; `FileImport` est référencé, pas touché. Un projet sans surveillance ne voit aucune différence.
- **Idempotence** : la déduplication se fait par **checksum** (Décision F). Rejouer un tick de scrutation ne réimporte jamais un fichier déjà traité. Un même nom avec un contenu identique est ignoré ; un même nom avec un contenu nouveau est traité.
- **Ne jamais faire échouer un run** : le watcher est découplé des runs de pipeline. Son échec se lit comme une dérive de fraîcheur côté Module 5, pas comme un run KO.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` / `--border #E6EAEF` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, chemins / motifs / noms de fichiers / checksums en **JetBrains Mono**.
- **Rôles** : création, édition, pause/reprise et test d'une surveillance ouverts à `engineer` et `admin`. La **suppression** d'une surveillance est réservée à `admin`.

### 2.1 Sécurité de la surveillance (spécifique à ce module — non négociable)

Le control plane **liste et lit des fichiers à partir d'emplacements et de motifs saisis par l'utilisateur**. Garde-fous obligatoires :

- **Motif** : `glob` par défaut (sûr). Le mode `regex` est autorisé mais compilé avec une **borne de complexité** et un **timeout de correspondance** (anti-ReDoS) ; un motif qui dépasse est rejeté à la création, pas à l'exécution.
- **Chemin local** : validé contre une **base autorisée** (répertoire monté déclaré en configuration, `WATCH_LOCAL_BASE`). Tout `location.path` doit être **strictement sous** cette base ; `..`, chemins absolus hors base et liens symboliques sortants sont rejetés proprement.
- **Préfixe MinIO** : validé (pas de `..`, pas de nom de bucket arbitraire hors des `data_sources` déclarées) ; l'accès passe uniquement par un `source_id` de type `minio` existant.
- **Limites de taille** : les limites dures du Module 6 s'appliquent (Excel/JSON array 50 Mo). Un fichier surveillé qui les dépasse produit un événement `fetch_error` + alerte — **jamais** un OOM du conteneur.

---

## 3. Décisions d'architecture (à valider)

**Décision A — Le watcher vit dans le control plane, jamais dans Airflow.** *(cf. §0)* La scrutation, la détection, le contrôle de complétude et le déclenchement sont tous côté control plane. Alternative rejetée : un `FileSensor` Airflow — il ressusciterait le transport et le parsing de fichiers dans l'image Airflow, en violation frontale de l'invariant Module 6. **Retenu : A.**

**Décision B — Scrutation par boucle `asyncio` in-process, aucune dépendance d'ordonnancement.** Une unique tâche de fond, démarrée dans le `lifespan` FastAPI, se réveille toutes les `WATCH_TICK_SECONDS` (défaut **30 s**), prend un **verrou consultatif Postgres** (`pg_try_advisory_lock`), sélectionne les surveillances *dues* (`status=active` et `now − last_poll_at ≥ poll_interval_seconds`), les traite séquentiellement, relâche le verrou. Le verrou garantit **un seul scruteur** même si plusieurs workers uvicorn tournent. Alternatives rejetées : APScheduler / Celery beat (dépendance + infra pour ce qu'une boucle de vingt lignes couvre), conteneur scruteur séparé (plus lourd, contraire au modèle VPS léger par tenant). **Retenu : B.**

**Décision C — Une surveillance pilote un `FileImport` existant ; elle ne réinvente ni contrat, ni cible.** Le `FileWatch` porte une FK vers `file_imports` et se contente de fournir un nouveau fichier au chemin de réimport. Alternative rejetée : redéclarer le schéma dans la surveillance (duplication du contrat du modal, double source de vérité). **Retenu : C.**

**Décision D — Transports v1 : MinIO (bucket + préfixe) et répertoire local monté ; SFTP en première extension.** MinIO réutilise entièrement les `data_sources` type `minio` (zéro plomberie neuve) ; le répertoire local est trivial. **SFTP** est le transport ETL classique et `services/ssh.py` sait déjà transférer en SFTP, mais il impose un modèle d'endpoint/credential propre — **à confirmer selon signal client** avant de l'entrer en v1. **Retenu : MinIO + local en v1 ; SFTP flaggé pour validation Moatez.**

**Décision E — Sur dérive de forme : échec sûr + quarantaine + alerte, jamais d'auto-adaptation.** Le réimport M6 renvoie déjà `awaiting_validation` quand les colonnes diffèrent du contrat. En mode non-supervisé, cet état ne peut pas ouvrir de modal : il devient un événement `drift_rejected`, le fichier n'est pas chargé, une alerte est levée. **Retenu : E.**

**Décision F — Déduplication par checksum, pas par nom.** Le socle de traçabilité : un événement est écrit par fichier au verdict terminal, avec son `sha256`. Un fichier déjà traité (même `(watch_id, checksum)`) est ignoré (`skipped_duplicate`). Le déplacement post-traitement (vers `done/`, `error/`) est une **commodité optionnelle**, jamais la source de vérité de la déduplication. **Retenu : F.**

**Décision G — Mode d'écriture contraint pour une surveillance : `append` ou `replace` uniquement.** Un `create` récurrent échouerait dès le deuxième fichier (la table existe). La surveillance hérite du `write_mode` du `FileImport` mais le restreint à `append` (accumulation) ou `replace` (instantané) ; un `FileImport` en `create` doit être basculé avant d'être surveillé. **Retenu : G.**

---

## 4. Étape 1 — Surveillance, scrutation & détection (sans ingestion)

### 4.1 Objectif
Créer une surveillance, la faire scruter par la boucle de fond, détecter les fichiers **neufs et complets** qui matchent le motif, et **journaliser** ces détections. **Aucun import à ce stade.** C'est le socle : comme le Module 5 collecte avant d'alerter, on fiabilise d'abord la détection et la déduplication.

### 4.2 Modèles (nouvelles tables, base applicative)

`FileWatch` (SQLAlchemy 2.x + migration Alembic) :
- `id`, `name`, `created_at`, `created_by` (FK `users`)
- **cible** : `file_import_id` (FK `file_imports`) — le contrat rejoué (Décision C)
- **transport** : `transport` (`minio | local`), `location` (JSONB)
  - MinIO : `{ "source_id": "<uuid data_source minio>", "bucket": "...", "prefix": "incoming/" }`
  - local : `{ "path": "/data/incoming/admissions" }` (sous `WATCH_LOCAL_BASE`)
- **motif** : `pattern` (str, ex. `admissions_*.csv`), `pattern_type` (`glob | regex`, défaut `glob`)
- **cadence** : `poll_interval_seconds` (int, défaut 300, plancher 60)
- **complétude** : `completeness_strategy` (`stable_size | control_file | none`, défaut `stable_size`), `stable_size_delay_seconds` (int, défaut 30), `control_file_suffix` (str, défaut `.done`)
- **SLA d'arrivée** *(étape 3)* : `arrival_cron` (str nullable), `arrival_grace_minutes` (int nullable)
- **post-traitement** : `post_process` (`record_only | move`, défaut `record_only`), `done_target` (str nullable), `error_target` (str nullable)
- **écriture** : `write_mode` (`append | replace`, hérité du `FileImport`, Décision G)
- **état** : `status` (`active | paused | error`), `last_poll_at`, `last_triggered_at`, `last_file`, `consecutive_failures` (int, défaut 0), `last_error`
- Index sur `(status)` — c'est la requête de la boucle de scrutation.

`FileWatchEvent` (journal — un enregistrement par fichier au **verdict terminal**) :
- `id`, `watch_id` (FK `file_watches`), `detected_at`
- **fichier** : `file_name`, `file_checksum` (sha256), `file_size`
- **verdict** : `outcome` (`imported | skipped_duplicate | drift_rejected | fetch_error | absent_sla`)
- **résultat d'import** (si `imported`) : `rows_imported` (int nullable), `cast_errors` (JSONB nullable), `file_import_reimport_ref` (traçe le réimport M6 sous-jacent)
- `severity` (`info | warning | critical`), `error` (str nullable)
- **Contrainte d'unicité** sur `(watch_id, file_checksum)` — c'est la clé de déduplication (Décision F).

> Note : l'état transitoire « fichier vu mais complétude en attente » **n'écrit pas d'événement**. Il est réévalué au tour suivant. Un événement n'existe qu'au verdict terminal, ce qui garde le journal lisible et la déduplication simple.

### 4.3 Services

**`services/watch_transport.py`** (nouveau) — abstraction de transport, deux implémentations en v1 :
- `list_candidates(location, pattern, pattern_type) -> [FileRef]` : liste les fichiers matchant le motif à l'emplacement.
- `stat(file_ref) -> {size, mtime}` : pour le contrôle de complétude `stable_size`.
- `exists(file_ref) -> bool` : pour le contrôle `control_file` (présence du témoin `<nom><suffixe>`).
- `fetch(file_ref) -> bytes` : lecture du contenu (respecte les limites de taille §2.1).
- `move(file_ref, target)` : optionnel, pour `post_process=move`.
- Implémentations : **MinIO** (client dérivé du `source_id`, `list_objects` sur `prefix`), **local** (`pathlib.Path.glob`, sous base autorisée).

**`services/file_watch.py`** (nouveau) — cœur de la scrutation :
- `poll_due_watches()` : sous verrou consultatif, sélectionne les surveillances dues et appelle `scan_watch(w)` sur chacune, en `try/except` isolé (une surveillance qui plante n'arrête pas la boucle ni les autres).
- `scan_watch(w)` :
  1. `list_candidates()` → pour chaque fichier candidat :
  2. **complétude** : `stable_size` (stat, `await sleep(delay)`, re-stat, égalité → complet) **ou** `control_file` (présence du témoin) **ou** `none`. Un candidat non complet est **ignoré ce tour** (pas d'événement).
  3. **déduplication** : calcul du `sha256` ; si un `FileWatchEvent` existe déjà pour `(watch_id, checksum)` → événement `skipped_duplicate` **seulement si le nom réapparaît** (sinon rien), et on passe.
  4. *(étape 1 s'arrête ici)* : écrire un événement de détection minimal et journaliser. Mettre à jour `last_poll_at`, `last_file`.

**Boucle de fond** (dans `app/main.py` ou `app/lifespan.py`) :
- Au démarrage FastAPI : `asyncio.create_task(watch_loop())`.
- `watch_loop` : `while True: try: await poll_due_watches(); except: log; finally: await asyncio.sleep(WATCH_TICK_SECONDS)`.
- `poll_due_watches` prend `pg_try_advisory_lock(WATCH_LOCK_KEY)` ; si le verrou n'est pas obtenu (un autre worker scrute), retour immédiat.

> **Complétude — trade-off à assumer.** `stable_size` fait un double-stat séparé par `stable_size_delay_seconds` **dans le scan** (séquentiel, borné, adapté aux volumes modestes par tenant). Pour de gros transferts lents, `control_file` est **préféré** (le producteur écrit `admissions_20260907.csv` puis `admissions_20260907.csv.done`) : pas d'attente, verdict net.

### 4.4 Endpoints (`/api/watches`)

- `GET /` — liste (nom, import/cible, transport, emplacement, motif, cadence, statut, dernier fichier, dernière scrutation).
- `POST /` — crée une surveillance (validation stricte : `file_import_id` existe et est en `write_mode ∈ {append, replace}`, `location` valide §2.1, motif valide).
- `GET /{id}` — détail + N derniers événements.
- `PUT /{id}` — édite (motif, cadence, complétude, emplacement, SLA, post-traitement).
- `POST /{id}/pause` · `POST /{id}/resume` — bascule `status` ; idempotent.
- `POST /{id}/test` — **dry-run** : liste les fichiers qui matchent *maintenant* + leur statut de complétude, **sans importer ni écrire d'événement**. Permet de valider motif et emplacement avant activation.
- `GET /{id}/events` — journal filtrable par `outcome`.
- `DELETE /{id}` — **admin uniquement**.

### 4.5 Frontend

Sur `/imports` (Module 6) :
- Sur une ligne d'import `imported` en `write_mode` compatible, action **« Surveiller »** → **drawer de création** : sélecteur de transport (MinIO : source + bucket + préfixe ; local : chemin sous base), champ **motif** (mono, avec bascule glob/regex), **cadence** (presets : 1 min, 5 min, 15 min, 1 h + saisie libre validée), **stratégie de complétude** (taille stable / fichier témoin + suffixe / aucune).
- Bouton **« Tester »** dans le drawer : affiche les fichiers actuellement détectés et leur complétude, sans rien déclencher.

Nouvelle section **« Surveillances »** (onglet sur `/imports`) :
- Liste : nom, cible `imports.<table>` (mono), emplacement (mono), motif (mono), cadence, **badge d'état** (actif / en pause / erreur), dernier fichier, dernière scrutation.
- Détail : **journal d'événements** (fichier, checksum tronqué mono, taille, verdict coloré, horodatage).

Zone claire, sidebar sombre, accent `#E57200`, chemins/motifs/checksums en mono.

### 4.6 Définition du « terminé » (étape 1)

1. Je crée une surveillance MinIO sur un import existant, motif `admissions_*.csv`, cadence 1 min, complétude taille stable.
2. Je dépose un fichier : au tour suivant, un événement de détection apparaît dans le journal ; `last_file` et `last_poll_at` sont à jour.
3. Je redépose **le même fichier** (même checksum) : il est ignoré (`skipped_duplicate`), pas de double détection.
4. Je dépose un fichier **en cours d'écriture** (taille qui change entre deux stats) : il n'est **pas** détecté tant qu'il n'est pas stable.
5. « Tester » liste les fichiers présents et leur complétude, sans écrire d'événement.
6. Deux workers uvicorn : un seul scrute (verrou consultatif) ; aucune double détection.
7. Un chemin local hors base autorisée, un `..`, un motif regex abusif sont rejetés à la création. Aucun secret en clair. Thème respecté.

---

## 5. Étape 2 — Déclenchement de l'ingestion & garde de dérive

### 5.1 Objectif
Sur détection d'un fichier neuf et complet, **rejouer le contrat M6** automatiquement, charger la table cible, et journaliser le résultat réel (lignes, échecs de cast). Gérer la **dérive de forme** sans humain : rejet + quarantaine + événement d'erreur.

### 5.2 Parti pris : on appelle le réimport M6, on ne le réécrit pas

`services/file_import.py` porte déjà tout : archive brute d'abord, vérification des colonnes contre le `column_mapping`, création/écriture selon `write_mode`, comptage des `cast_errors`. Le watcher expose un appel **interne** (pas HTTP) équivalent à `POST /{id}/reimport`, prenant `(file_import_id, file_name, raw_bytes)` :
- **colonnes conformes au contrat** → import direct, `outcome=imported`, on récupère `row_count` et `cast_errors`.
- **colonnes différentes** → le réimport signale la dérive (l'équivalent de `awaiting_validation`) ; le watcher **n'ouvre pas de modal** : `outcome=drift_rejected`, table non chargée (Décision E).

### 5.3 Services (extension de `services/file_watch.py`)

`scan_watch(w)` prolonge l'étape 1 : après complétude + déduplication, sur un fichier neuf :
1. `fetch()` le contenu (limites de taille §2.1 ; dépassement → `fetch_error` + alerte).
2. appel du réimport interne M6 :
   - succès → `FileWatchEvent(outcome=imported, rows_imported, cast_errors)`, `last_triggered_at` mis à jour, `consecutive_failures=0`.
   - dérive → `FileWatchEvent(outcome=drift_rejected, error="colonne X apparue / colonne Y disparue")`, `consecutive_failures++`.
   - erreur transport/lecture → `FileWatchEvent(outcome=fetch_error)`, `consecutive_failures++`.
3. **post-traitement** (`post_process=move`) : sur `imported`, déplacer le fichier vers `done_target` ; sur `drift_rejected`/`fetch_error`, vers `error_target` (quarantaine). En `record_only`, ne rien déplacer — la déduplication par checksum suffit à ne pas le reprendre.
4. si `consecutive_failures` dépasse un seuil (défaut 3), basculer `status=error` (la scrutation s'arrête jusqu'à intervention) — évite de marteler un emplacement cassé.

### 5.4 Endpoints
Aucun endpoint neuf. `GET /{id}/events` renvoie désormais des verdicts d'ingestion (`imported` avec lignes/cast_errors, `drift_rejected`, `fetch_error`).

### 5.5 Frontend
- Journal d'événements enrichi : sur `imported`, afficher « 12 340 lignes · 12 valeurs non converties sur `montant_ttc` » (avertissement discret, comme Module 6 §3.5) ; sur `drift_rejected`, le message de dérive explicite ; sur `fetch_error`, la cause.
- Badge d'état de la surveillance en **erreur** (couleur) après bascule `status=error`, avec bouton **« Réactiver »** (remet `consecutive_failures=0`, `status=active`).
- **Nœud origine du canvas médaillon** (Module 6 §4.5) : si l'import est surveillé, le nœud porte un badge **« surveillé »** + la date de la **dernière ingestion** (`last_triggered_at`). Le nœud reste une **origine, jamais exécutée par le DAG** — l'invariant tient.

### 5.6 Définition du « terminé » (étape 2)

1. Je dépose `admissions_20260907.csv` conforme : détecté, complet, archivé (MinIO) puis chargé dans `imports.admissions` en `append` ; l'événement montre le nombre de lignes.
2. Le DAG médaillon, sur son propre cron, lit `imports.admissions` au run suivant — **aucune tâche d'import, aucun fichier dans Airflow**.
3. Je dépose un fichier avec une **colonne en plus** : `drift_rejected`, table non modifiée, fichier en quarantaine (si `move`), événement explicite.
4. Je dépose un fichier illisible / trop volumineux : `fetch_error`, la surveillance ne plante pas.
5. Trois échecs d'affilée basculent la surveillance en `error` ; « Réactiver » la relance.
6. Le nœud origine affiche « surveillé · dernière ingestion 07/09 02:11 » ; il ne porte ni tests ni fraîcheur de run.
7. Zéro régression : un import non surveillé, et un projet sans surveillance, tournent à l'identique.

---

## 6. Étape 3 — SLA d'arrivée, alertes & notifications

### 6.1 Objectif
Fermer la boucle opérationnelle : détecter qu'un fichier **attendu n'est pas arrivé** (SLA), et **notifier** les incidents (absence, dérive, erreur répétée) par email/webhook — pour savoir **avant le client**. On réutilise intégralement les canaux du Module 5.

### 6.2 Parti pris : réutiliser les `NotificationChannel`, ne pas recréer un système d'alerte

Le Module 5 (§Étape 4) possède déjà `NotificationChannel` (email/webhook, portée projet ou global, `min_severity`) et le chemin d'envoi de `services/quality_notify.py` (SMTP Module 0, webhook `httpx`, regroupement anti-spam). Le watcher **résout et envoie via ce chemin** ; il n'introduit aucun modèle de canal.

### 6.3 SLA d'arrivée

Quand `arrival_cron` + `arrival_grace_minutes` sont renseignés, un contrôle indépendant (dans la même boucle) évalue : « au dernier créneau attendu + délai de grâce, un fichier a-t-il été `imported` ? ». Sinon → `FileWatchEvent(outcome=absent_sla, severity=critical)` **une seule fois par créneau** (anti-bruit, comme Module 5 §Étape 3). C'est l'alerte « je sais avant le client que l'export de la nuit n'est pas tombé ».

### 6.4 Services

**`services/watch_notify.py`** (mince, nouveau) : sur création d'un `FileWatchEvent` de sévérité notifiable (`absent_sla`, `drift_rejected`, `fetch_error`, bascule `status=error`), résoudre les canaux actifs (projet de l'import, ou global) au-dessus du `min_severity` et **déléguer l'envoi au chemin Module 5**. Payload structuré : surveillance, import cible, emplacement, verdict, message, horodatage. Regroupement par tick pour éviter le spam.

### 6.5 Endpoints
- `POST /{id}/events/{event_id}/ack` — acquitter un événement d'incident (aligné sur l'acquittement des alertes Module 5).
- Réutilise la config de canaux du Module 5 : **pas de nouvel écran de canaux**. Une surveillance pointe le projet de son import ; les canaux du projet s'appliquent.

### 6.6 Frontend
- Bandeau d'incidents en tête de la section « Surveillances » : `absent_sla`, `drift_rejected`, échecs répétés — acquittables.
- Sur le détail d'une surveillance : **prochaine arrivée attendue** (dérivée d'`arrival_cron`) et **état SLA** (à l'heure / en retard).
- Formulaire : champ **SLA d'arrivée** (cron en clair + presets « chaque jour avant HH:MM » + délai de grâce).

### 6.7 Définition du « terminé » (étape 3)

1. Je configure une SLA « attendu chaque jour avant 08h, grâce 30 min » ; aucun fichier à 08h30 → une alerte `absent_sla` unique, notifiée sur les canaux du projet.
2. Une dérive de forme et une erreur de lecture déclenchent chacune leur notification, au-dessus du seuil de gravité configuré.
3. J'acquitte un incident ; il n'est pas ré-émis en boucle.
4. Un fichier qui arrive finalement en retard est bien ingéré et lève l'état « en retard ».
5. Sans canal configuré, les incidents restent visibles à l'écran ; l'envoi externe est un no-op propre.
6. Aucune notification parasite sur une surveillance nominale.

---

## 7. Roadmap de construction

1. **Étape 1 — Surveillance, scrutation & détection** : modèles `FileWatch` / `FileWatchEvent`, `services/watch_transport.py` (MinIO + local), `services/file_watch.py` (boucle + détection + complétude + déduplication), `/api/watches`, section « Surveillances » + drawer + « Tester ». Démo = §4.6.
2. **Étape 2 — Déclenchement & garde de dérive** : appel interne au réimport M6, verdicts d'ingestion, quarantaine/post-traitement, seuil d'échecs, badge « surveillé » sur le nœud origine. Démo = §5.6.
3. **Étape 3 — SLA & notifications** : SLA d'arrivée, `services/watch_notify.py` réutilisant les canaux Module 5, acquittement, bandeau d'incidents. Démo = §6.6.

Construire strictement dans cet ordre : on ne déclenche pas d'ingestion (2) sans détection fiable (1), ni de notification d'incident (3) sans ingestion qui produit des verdicts (2). À chaque étape : incréments visibles, commits clairs, démo correspondant à sa « Définition du terminé ».

---

## 8. Définition du « terminé » global

Un engineer, à partir d'un import de fichier déjà validé, déclare une **surveillance** : un emplacement (bucket MinIO ou répertoire monté), un motif, une cadence, une stratégie de complétude, et une SLA d'arrivée optionnelle. Une boucle de fond du control plane — un seul scruteur garanti par verrou consultatif, aucun conteneur chez le tenant, rien dans Airflow — détecte les fichiers neufs et complets, les archive puis **rejoue le contrat d'import existant** pour charger la table `imports.*`. Le pipeline médaillon lit cette table sur son propre planning, sans jamais connaître de fichier. Un fichier de forme différente est rejeté et mis en quarantaine plutôt que deviné ; un fichier attendu mais absent lève une alerte notifiée par les canaux du Module 5, pour savoir avant le client. La déduplication par checksum garantit qu'aucun fichier n'est ingéré deux fois. Les imports non surveillés et les projets sans surveillance tournent à l'identique : aucun modèle existant n'a été modifié, aucune dépendance n'a été ajoutée, aucun secret n'est manipulé en clair, et aucun run de pipeline ne peut échouer à cause de la surveillance.

---

## 9. Complémentarité & évolutions (à garder en tête, hors périmètre v1)

- **Transport SFTP** : première extension naturelle (Décision D), câblée sur `services/ssh.py` (transfert SFTP déjà présent) + un modèle d'endpoint/credential chiffré. À construire au premier signal client — c'est le dépôt ETL le plus courant chez les clients à héritage DataStage.
- **Sémantique de lot (use case 4 du terrain)** : la v1 traite chaque fichier indépendamment (chacun → `append`), ce qui couvre déjà fonctionnellement « N fichiers du jour ». Une **synthèse d'exécution par fenêtre** (« 5 fichiers ingérés, 234 500 lignes, 1 rejeté ») en une notification unique est un confort à ajouter si le volume de dépôts le justifie.
- **`cast_errors` comme signal de qualité entrante** : le Module 6 (§8) notait que le compteur d'échecs de cast est une mesure de qualité de la donnée **entrante**, symétrique des quatre signaux Module 5 sur la donnée **produite**. La surveillance rend cette entrée **récurrente et mesurable** — c'est le déclencheur qui rend ce cinquième signal réellement exploitable. Découpage produit à envisager, pas à anticiper ici.
- **Diff de dérive lisible** : aujourd'hui une dérive de forme est rejetée avec un message. Un diff structuré (« colonne `service` ajoutée, colonne `unite` disparue ») accélérerait la revalidation manuelle — le `column_mapping` du contrat contient déjà tout le nécessaire (Module 6 §8).
- **Livraison sortante (Reverse ETL)** : la symétrie de ce module — *surveiller une sortie et livrer* un fichier gold vers un système externe sur cadence — relève d'un module distinct (delivery déclarative), à ne pas confondre avec l'ingestion.
