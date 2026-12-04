# Module 15 — Organisation des projets médaillon en dossiers

> Spécification à utiliser avec Claude Code, en complément de la spec principale
> « Data Plateforme by Delomid IT » et **du Module 9 (propriété des projets médaillon)**,
> dont ce module hérite directement le modèle de propriété. Construis **par étapes dans
> l'ordre** (§6), par incréments visibles, avec des commits clairs et une démo par
> « Définition du terminé ». Réutilise l'existant, ne recrée rien : ce module **ajoute une
> table applicative et une colonne**, il ne touche à aucun chemin de build/run/lignée. Pose
> une question si un choix d'architecture est ambigu plutôt que de deviner. **Zéro
> régression** sur les modules existants (0-14) : la liste des projets, la propriété, le
> build, le run, la lignée, le versionnement et la supervision admin continuent de
> fonctionner à l'identique.

---

## 1. Objectif

Aujourd'hui, un data engineer voit **ses** projets médaillon (Module 9) sous forme d'une
**liste plate** dans « Médaillons ». Dès qu'il en a une dizaine, la liste devient illisible.
On introduit une **organisation en dossiers**, purement au service de la lisibilité :

- Un utilisateur **crée des dossiers** et **y range ses projets médaillon**, comme dans un
  explorateur de fichiers.
- Un dossier n'est qu'un **conteneur d'organisation** : il ne change **rien** au comportement
  d'un projet (build, run, planning, lignée, propriété, RBAC restent identiques). Déplacer un
  projet dans un dossier ne le rebuild pas, ne le repause pas, ne modifie aucun de ses
  artefacts.
- Les dossiers sont **personnels** : ils appartiennent à leur créateur et ne contiennent que
  **ses** projets. La propriété du Module 9 reste la seule autorité — un dossier ne peut
  jamais élargir la visibilité ni contenir le projet d'autrui.
- Les projets **non rangés** restent visibles à la **racine** (groupe « Sans dossier »). Un
  projet n'a **jamais** besoin d'un dossier pour exister ou fonctionner.

Règle d'or : **le dossier gouverne l'affichage, jamais le comportement ni les droits.** C'est
une couche de présentation posée au-dessus de la propriété, pas un nouveau périmètre de
sécurité.

---

## 2. Backend — modèle & migration

### 2.1 Nouvelle table `MedallionFolder`

- `id` : PK.
- `name` : texte, **NOT NULL**.
- `owner_id` : FK `users.id`, **NOT NULL**, indexé. Renseigné à la création avec
  `current_user.id` — **jamais** accepté depuis le corps de la requête (on ignore/rejette un
  `owner_id` fourni par le client), exactement comme `MedallionProject.owner_id` (Module 9).
- `created_at` : timestamp.
- **Contrainte d'unicité** : `(owner_id, lower(name))` unique → un même utilisateur ne peut
  pas avoir deux dossiers de même nom (insensible à la casse). Deux utilisateurs différents
  le peuvent sans conflit.

### 2.2 Rattachement sur `MedallionProject`

Ajouter sur `MedallionProject` :

- `folder_id` : FK `medallion_folders.id`, **nullable**, indexé, `ON DELETE SET NULL`.
  - `null` = projet à la **racine** (« Sans dossier »).
  - Renseigné = projet rangé dans ce dossier.

**Invariant à garantir en écriture** (pas seulement en base) : `project.folder_id` ne peut
pointer que vers un dossier dont `owner_id == project.owner_id`. Un projet et son dossier
partagent **toujours** le même propriétaire. Toute tentative de ranger un projet dans le
dossier d'autrui est refusée (`404`, cf. §3).

### 2.3 Migration Alembic

Une seule révision, non destructive :

1. Créer la table `medallion_folders` (+ index `owner_id`, + contrainte d'unicité
   `(owner_id, lower(name))`).
2. Ajouter la colonne `folder_id` **nullable** sur `medallion_projects` (+ index + FK
   `ON DELETE SET NULL`).

Aucun backfill nécessaire : tous les projets existants restent à la racine (`folder_id =
null`). Aucun chemin existant n'est modifié. Migration testable sur une base contenant des
projets réels avant toute suite ; `downgrade` propre (drop colonne puis table).

---

## 3. Backend — RBAC & endpoints (l'API est la source de vérité)

### 3.1 Dependency de propriété du dossier

Sur le modèle exact de `get_owned_project` (Module 9), ajouter :

- **`get_owned_folder(fid)`** → charge le dossier ; autorise **uniquement si
  `folder.owner_id == current_user.id`** (quel que soit le rôle, admin compris). Sinon `404`
  (on ne révèle pas l'existence d'un dossier d'autrui). À appliquer sur **toutes** les routes
  dossier mutantes et de lecture de détail.

Aucune route dossier n'accorde de droit élargi à l'admin : les dossiers sont **strictement
personnels**. L'admin gère **ses** dossiers dans « Médaillons » comme un engineer ; il ne voit
pas ceux des autres (y compris via la supervision Module 9 — cf. §7 hors périmètre).

### 3.2 Endpoints dossiers (`/api/medallion/folders`)

Tous gouvernés par la propriété (`current_user` pour la liste/création,
`get_owned_folder` pour le détail/rename/suppression) :

- `GET /api/medallion/folders`
  → **uniquement les dossiers dont `owner_id == current_user.id`**, triés par nom. Forme
  suggérée par élément : `{ "id", "name", "project_count", "created_at" }`
  (`project_count` = nombre de projets de l'utilisateur rangés dans ce dossier).
- `POST /api/medallion/folders`
  → corps `{ "name" }`. `owner_id = current_user.id`. Valider le nom (non vide, trim, longueur
  raisonnable). Conflit d'unicité `(owner_id, lower(name))` → `409` avec message lisible
  (« Un dossier porte déjà ce nom »).
- `PATCH /api/medallion/folders/{fid}` (via `get_owned_folder`)
  → corps `{ "name" }` : renommage. Même règle d'unicité → `409`.
- `DELETE /api/medallion/folders/{fid}` (via `get_owned_folder`)
  → supprime **le dossier seulement**. Les projets qu'il contenait **ne sont jamais
  supprimés** : ils repassent à la racine (`folder_id → null`, garanti par `ON DELETE SET
  NULL` **et** vérifié explicitement dans le service). Réponse `204`.

### 3.3 Déplacer un projet (rattachement)

- `PATCH /api/medallion/projects/{pid}/folder` (via `get_owned_project`, Module 9)
  → corps `{ "folder_id": <int|null> }`.
  - `folder_id = null` → retire le projet de son dossier (retour racine).
  - `folder_id = <int>` → valider que **ce dossier appartient au même utilisateur**
    (`get_owned_folder` sur `folder_id`) ; sinon `404`. Puis rattacher.
  - Idempotent : rattacher un projet à son dossier actuel est un no-op réussi.

> Ne créer aucun autre chemin d'écriture pour `folder_id`. En particulier, le `PUT/PATCH`
> projet existant (Module 3/9) **ignore** tout `folder_id` fourni dans son corps : le
> rattachement passe **uniquement** par cet endpoint dédié, pour garder une seule voie
> validée.

### 3.4 Liste des projets — ajout minimal

`GET /api/medallion/projects` (Module 9) reste inchangé dans son filtrage (mes projets
seulement) et ses champs existants ; on ajoute **un seul champ** au sérialiseur de projet :
`folder_id` (int|null). Le frontend assemble l'arbre à partir de `GET /folders` +
`GET /projects`. Ne pas introduire de payload imbriqué ni casser le contrat existant.

---

## 4. Frontend — écran « Médaillons »

L'écran `/medallion` (Module 3/9, section « Data ») reste le même écran ; on remplace la liste
plate par une **liste organisée en dossiers**.

### 4.1 Vue organisée

- En tête de liste : une **barre d'organisation** avec un bouton **« Nouveau dossier »**.
- Le corps affiche :
  - une **section par dossier** (nom du dossier, compteur de projets, chevron
    expand/collapse), listant les projets qu'il contient avec **exactement** les mêmes cartes
    de projet qu'aujourd'hui (warehouse, object store, stack, planning, badge d'état, dernier
    run) ;
  - une section **« Sans dossier »** (racine) regroupant les projets à `folder_id = null`,
    toujours présente tant qu'il reste des projets non rangés.
- Dossiers triés par nom ; état développé/replié conservé côté client (pas de persistance
  backend en v1).
- **États vides propres** : dossier vide (« Aucun projet dans ce dossier ») ; aucun dossier
  encore créé (la liste se comporte comme avant, tout à la racine).

### 4.2 Gestion des dossiers

- **Créer** : « Nouveau dossier » → petit champ inline / modal léger → `POST /folders`.
  Message clair sur conflit de nom (`409`).
- **Renommer** : action sur l'en-tête de dossier → `PATCH /folders/{fid}`.
- **Supprimer** : action sur l'en-tête de dossier → confirmation explicite
  (« Le dossier sera supprimé ; ses N projets repasseront à la racine, aucun projet n'est
  supprimé ») → `DELETE /folders/{fid}`. Après suppression, ses projets réapparaissent sous
  « Sans dossier ».

### 4.3 Ranger un projet

- **Baseline (obligatoire pour le « terminé »)** : sur chaque carte projet, une action
  **« Déplacer vers… »** ouvrant un sélecteur de dossier (liste des dossiers de
  l'utilisateur + « Retirer du dossier »/racine) → `PATCH /projects/{pid}/folder`.
- **Amélioration (optionnelle)** : glisser-déposer d'une carte projet dans un dossier, avec
  le même appel API en sous-main. Le drag-and-drop ne remplace jamais l'action menu et
  respecte `prefers-reduced-motion` (pas d'animation superflue).

### 4.4 Non-régression d'écran

- Le **détail projet** (canvas de lignée, panneaux, onglets Runs/Qualité/Versions) est
  **strictement inchangé** : les dossiers n'existent que sur la vue liste.
- Le mode **lecture seule admin** « Médaillons par utilisateur » (Module 9 §4.2) reste tel
  quel : il liste les projets **par propriétaire**, **sans** notion de dossier (cf. §7 hors
  périmètre).

---

## 5. Conventions à respecter

- Schémas **Pydantic v2** stricts en entrée/sortie ; `owner_id` jamais accepté du client à la
  création d'un dossier ; `folder_id` d'un projet ne se modifie que par l'endpoint dédié §3.3.
- **Propriété d'abord** : dossiers et rattachements gouvernés par `get_owned_folder` /
  `get_owned_project`. Accès à un dossier ou projet d'autrui → **`404`, pas `403`** (ne pas
  révéler l'existence), cohérent avec le Module 9.
- **Un dossier ne mute jamais un projet** : aucune route dossier ne déclenche build, run,
  pause, edit dataset, redéploiement. Le seul effet de bord d'un `DELETE /folders` est le
  passage à `null` du `folder_id` des projets concernés.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` /
  `--border #E6EAEF` / `--text #1D252D` / `--text-muted #5B6774` / accent `#E57200` ; titres
  **Space Grotesk**, UI **Inter**, IDs / horodatages en **JetBrains Mono**. Focus clavier
  visible, `prefers-reduced-motion` respecté.
- Erreurs lisibles, jamais de stack trace brute. Cas explicites : nom de dossier vide, nom en
  doublon (`409`), dossier introuvable/pas à soi (`404`), projet déplacé vers un dossier
  d'autrui (`404`).
- Migration Alembic non destructive et idempotente ; `downgrade` propre.

---

## 6. Roadmap de construction

1. **Étape 1 — Modèle & migration** : table `MedallionFolder` (+ unicité `(owner_id,
   lower(name))`), colonne `folder_id` nullable sur `MedallionProject` (`ON DELETE SET
   NULL`), migration + `downgrade`. Démo = §7.1.
2. **Étape 2 — Endpoints dossiers & rattachement** : CRUD dossiers sous propriété,
   `PATCH /projects/{pid}/folder` avec garde même-propriétaire, `folder_id` ajouté au
   sérialiseur de `GET /projects`. Démo = §7.2–7.5.
3. **Étape 3 — Frontend** : vue liste organisée en dossiers, création/renommage/suppression,
   action « Déplacer vers… », section « Sans dossier ». (Drag-and-drop optionnel en dernier.)
   Démo = §7 complet.

Construire strictement dans cet ordre : le frontend suppose les endpoints déjà cadenassés par
la propriété.

---

## 7. Définition du « terminé »

1. Après migration, **tous les projets existants** restent visibles à la racine (« Sans
   dossier ») et **aucun** module 0-14 ne régresse (build, run, lignée, propriété,
   supervision admin, versionnement fonctionnent à l'identique).
2. Un utilisateur **crée un dossier**, le **renomme**, puis y **range un de ses projets** via
   « Déplacer vers… » ; le projet apparaît sous le dossier, disparaît de « Sans dossier », et
   son comportement (planning, état, runs) est **inchangé**.
3. Créer deux dossiers de **même nom** pour le même utilisateur est refusé (`409`, message
   lisible) ; deux utilisateurs différents peuvent avoir un dossier de même nom sans conflit.
4. **Supprimer un dossier** ne supprime **aucun** projet : ses projets repassent
   automatiquement à la racine.
5. Tenter de ranger un projet dans le **dossier d'un autre utilisateur** (via ID direct sur
   l'API) renvoie `404` ; un utilisateur ne voit et ne manipule que **ses** dossiers.
6. Un `engineer` et un `admin` disposent chacun de **leurs** dossiers dans « Médaillons » ;
   l'écran admin « Médaillons par utilisateur » reste inchangé (par propriétaire, sans
   dossiers).

---

## 8. Hors périmètre (à activer seulement sur signal client mesuré)

- **Imbrication de dossiers** (sous-dossiers) : v1 volontairement **plate** — un dossier
  contient des projets, pas d'autres dossiers.
- **Un projet dans plusieurs dossiers** : rejeté — un projet appartient à **au plus un**
  dossier (FK nullable simple), pas de table de liaison many-to-many.
- **Dossiers dans la supervision admin** (Module 9 §4.2) : l'overview « par utilisateur »
  reste plat ; refléter l'arborescence de chaque engineer en lecture seule est repoussé faute
  de besoin mesuré.
- **Partage de dossiers** entre utilisateurs : hors sujet — les dossiers sont personnels et la
  propriété (Module 9) reste l'unique autorité de visibilité.
- **Réordonnancement manuel** des dossiers/projets (positions persistées), **couleurs/icônes**
  de dossiers : cosmétique, non justifié pour l'instant (« dans le frigo »).

---

## 9. Décisions prises (à valider par Moatez)

- **D1 — Cardinalité 1 dossier / projet.** `folder_id` nullable sur `MedallionProject`, pas de
  many-to-many. Modèle « explorateur de fichiers » : un projet vit dans un seul dossier ou à
  la racine. *Alternative dans le frigo : many-to-many si un besoin de « tags » émerge.*
- **D2 — Dossiers plats (pas d'imbrication) en v1.** Correspond littéralement à la demande
  (« créer un dossier et y mettre des projets »). Le champ est prêt à évoluer (ajout futur
  d'un `parent_id`) sans casser l'existant.
- **D3 — Suppression non destructive.** `DELETE /folders` ne touche jamais aux projets
  (`ON DELETE SET NULL` + retour racine). Choix de sécurité : jamais de suppression en
  cascade d'un projet depuis une action d'organisation.
- **D4 — Unicité de nom par propriétaire, insensible à la casse.** Évite la confusion « deux
  dossiers Ventes ». *Si tu préfères autoriser les doublons (comportement filesystem pur),
  dis-le et je retire la contrainte.*
- **D5 — Rattachement par endpoint dédié uniquement.** `PATCH /projects/{pid}/folder` est la
  seule voie ; le `PUT/PATCH` projet existant ignore `folder_id`. Une seule voie validée, pas
  de dérive.
- **D6 — Dossiers absents de la supervision admin.** Les dossiers restent un outil personnel
  d'organisation ; l'overview admin (Module 9) ne les affiche pas en v1.
