# Module 9 — Propriété des projets médaillon & supervision admin

> Spécification à utiliser avec Claude Code. Construis **par étapes dans l'ordre**, par
> incréments visibles, commits clairs. Pose une question si un choix d'architecture est
> ambigu plutôt que de deviner. **Zéro régression** sur les modules existants (0-8) : la
> lignée, les runs, la qualité, le versionnement et l'import continuent de fonctionner à
> l'identique.

---

## 1. Objectif

Aujourd'hui **tout `engineer` voit et modifie tous les projets médaillon**. On introduit la
**propriété** :

- **Un data engineer ne voit et ne modifie que *ses* projets médaillon** (ceux qu'il a
  créés). Il ne voit pas ceux des autres.
- **L'admin consulte *tous* les projets, en lecture seule** — aucune modification (pas de
  build, run, pause, édition de datasets, suppression) sur les projets qu'il ne possède
  pas. Cette consultation est **organisée par utilisateur** (par data engineer).
- La consultation admin « par utilisateur » se fait dans un **nouveau bouton dédié dans la
  sidebar**.
- Le bouton **« Médaillons » actuel est conservé** : l'admin y retrouve **uniquement ses
  propres projets** (il s'y comporte comme un engineer sur ses projets — création, édition,
  build, run inclus).

Règle d'or : **la propriété gouverne l'écriture, pas le rôle.** Seul le propriétaire d'un
projet peut le modifier — y compris un admin, qui n'écrit que sur les siens. Le rôle admin
n'ouvre qu'un **droit de lecture élargi** (voir tout).

---

## 2. Backend — modèle & migration

### 2.1 Champ de propriété

Ajouter sur `MedallionProject` :

- `owner_id` : FK `users.id`, **NOT NULL**, indexé.

À la **création** d'un projet (`POST /api/medallion/projects`), `owner_id` est renseigné
avec `current_user.id` — jamais accepté depuis le corps de la requête (on ignore/rejette un
`owner_id` fourni par le client).

### 2.2 Migration Alembic (backfill des projets existants — point de vigilance)

Les projets déjà en base n'ont pas de propriétaire. Migration en trois temps dans **une
seule révision** :

1. Ajouter la colonne `owner_id` **nullable**.
2. **Backfill** de chaque projet existant, dans cet ordre de priorité :
   - le `created_by` de la **plus ancienne** `MedallionVersion` du projet (Module 8), s'il
     en existe une ;
   - sinon, le **compte admin bootstrap** (le plus ancien `users.role = 'admin'`).
   Ne jamais laisser de `owner_id` à `null` après cette étape.
3. Passer la colonne en **NOT NULL** + créer l'index + la contrainte FK.

Migration testable sur une base contenant des projets réels avant toute suite.

---

## 3. Backend — RBAC (l'API est la source de vérité, le masquage UI ne suffit pas)

Centraliser la logique dans deux dependencies FastAPI réutilisées par **toutes** les routes
projet, y compris les sous-ressources héritées des modules 3/4/5/8 (datasets, preview,
build, run, pause/unpause, lineage, runs, quality, versions) :

- **`get_owned_project(pid)`** → écriture. Charge le projet ; autorise **uniquement si
  `project.owner_id == current_user.id`** (quel que soit le rôle). Sinon `404` (on ne
  révèle pas l'existence d'un projet d'autrui). À appliquer sur : `PUT/DELETE` projet,
  toute la CRUD datasets, `preview`, `build`, `run`, `pause`, `unpause`, `quality/collect`,
  et toute route qui **mute** ou **déclenche**.
- **`get_readable_project(pid)`** → lecture. Autorise si `project.owner_id ==
  current_user.id` **ou** `current_user.role == 'admin'`. Sinon `404`. À appliquer sur les
  `GET` de détail et sous-ressources en lecture : détail projet, `lineage`, `runs`,
  `runs/{id}`, `quality`, `quality/history`, `versions`, `versions/{id}`.

### 3.1 Liste « mes projets »

`GET /api/medallion/projects` renvoie **uniquement les projets dont `owner_id ==
current_user.id`**, pour **tous les rôles** (admin compris). C'est ce qui alimente le bouton
« Médaillons » existant → l'admin n'y voit que les siens.

### 3.2 Endpoints admin — supervision « par utilisateur » (nouveaux, lecture seule)

Protégés par une dependency **`require_admin`** :

- `GET /api/medallion/admin/overview`
  → tous les projets **groupés par propriétaire**. Forme suggérée :
  ```json
  [
    { "owner": { "id": 3, "name": "…", "email": "…", "role": "engineer" },
      "projects": [ { "id": …, "name": …, "status": …, "schedule": …,
                      "last_run": {…}, "has_pending_changes": … } ] }
  ]
  ```
  Inclure les propriétaires qui ont au moins un projet (engineers **et** admins). Aucun
  secret dans la réponse.
- `GET /api/medallion/admin/projects/{pid}` → détail complet **read-only** de n'importe quel
  projet (réutilise le sérialiseur de détail existant + datasets + lignée). Peut aussi être
  couvert par `get_readable_project` sur les routes de détail existantes ; garder une entrée
  admin explicite reste plus lisible côté frontend.

> Ne dupliquer aucune logique de sérialisation : réutiliser les schémas Pydantic v2 et les
> services existants, en **retirant** simplement toute action mutante du périmètre admin.

---

## 4. Frontend — sidebar & écrans

### 4.1 Sidebar

- **« Médaillons »** (existant, route `/medallion`, section Data) : inchangé dans son
  emplacement. Il affiche désormais **mes projets** (retour de `GET
  /api/medallion/projects`). Visible pour `engineer` **et** `admin`.
- **Nouveau : « Médaillons par utilisateur »** (route `/medallion/overview`, section Data,
  juste sous « Médaillons ») : **visible uniquement pour `admin`** — masqué en UI pour
  `engineer` **et** refusé par l'API. Icône distincte (ex. supervision / groupe
  d'utilisateurs).

### 4.2 Écran « Médaillons par utilisateur » (admin, read-only)

- Vue groupée : une **section par utilisateur** (nom, email, badge de rôle), listant ses
  projets (nom, badge d'état, planning, dernier run, badge « à redéployer » si présent).
- Cliquer un projet ouvre le **détail en lecture seule**.
- Recherche/filtre par utilisateur ou par nom de projet appréciés mais optionnels.
- État vide propre si un utilisateur n'a aucun projet / si aucun projet n'existe.

### 4.3 Détail projet en lecture seule

Réutiliser l'écran de détail médaillon existant (canvas de lignée, panneau latéral, onglets
Runs / Qualité / Versions) en **mode consultation** :

- **Masquer/désactiver toute action mutante** : « Build & déployer », « Exécuter », Pause,
  « Redéployer », édition du panneau latéral, ajout/suppression de dataset, sélecteur de
  planning, backfill, « Importer un fichier ».
- **Conserver en lecture** : canvas et statuts des nœuds, onglet Runs (historique, logs),
  onglet Qualité, onglet Versions (consultation/diff — **pas** de restauration). Une
  bannière discrète « Consultation (lecture seule) — projet de {owner} » en tête.
- Le mode lecture seule est déterminé par le **rôle + la non-propriété**, et **doublé côté
  API** : même si un contrôle fuitait, l'appel mutant renvoie `404`/`403`.

### 4.4 Écran « Médaillons » (mes projets)

Inchangé fonctionnellement : l'utilisateur y crée, édite, build et run **ses** projets.
Aucune notion de propriétaire à afficher (tout lui appartient). La création POST sans
`owner_id` (le backend l'attribue).

---

## 5. Conventions à respecter

- Schémas **Pydantic v2** stricts en entrée/sortie ; `owner_id` jamais accepté du client à
  la création. Réponses admin **sans secret**.
- **Thème** : sidebar sombre + contenu clair, tokens `--bg #F5F7F9` / `--surface #FFFFFF` /
  `--border #E6EAEF` / accent `#E57200` ; titres **Space Grotesk**, UI **Inter**, IDs /
  emails / horodatages en **JetBrains Mono**. Focus clavier visible,
  `prefers-reduced-motion` respecté.
- Erreurs lisibles, jamais de stack trace brute. `404` pour « pas trouvé ou pas à toi »
  (engineer) afin de ne pas révéler l'existence d'un projet d'autrui.
- Migration Alembic idempotente avec défaut sûr ; ne rien casser sur les projets existants.

---

## 6. Roadmap de construction

1. **Étape 1 — Propriété & RBAC backend** : champ `owner_id`, migration + backfill,
   `owner_id = current_user.id` à la création, dependencies `get_owned_project` /
   `get_readable_project` câblées sur toutes les routes projet et sous-ressources, filtrage
   de `GET /projects` sur le propriétaire. Démo = §7.1–7.3.
2. **Étape 2 — Endpoints admin de supervision** : `GET /admin/overview`, détail read-only,
   `require_admin`. Démo = §7.4.
3. **Étape 3 — Frontend** : nouveau bouton sidebar admin, écran « par utilisateur », mode
   détail lecture seule, masquage conditionnel au rôle. Démo = §7 complet.

Construire strictement dans cet ordre : le frontend suppose les endpoints de lecture/écriture
déjà cadenassés.

---

## 7. Définition du « terminé »

1. Un `engineer` crée un projet ; il en devient **propriétaire** automatiquement.
2. Deux engineers différents ne voient **pas** les projets l'un de l'autre dans
   « Médaillons » ; toute tentative d'accès direct (URL/ID) à un projet d'autrui renvoie
   `404` côté API.
3. Un `engineer` **ne peut pas** modifier, builder, exécuter ou supprimer un projet dont il
   n'est pas propriétaire (refusé par l'API, pas seulement masqué).
4. L'admin ouvre **« Médaillons par utilisateur »**, voit **tous** les projets **groupés par
   data engineer**, et ouvre n'importe quel projet en **lecture seule** — aucun contrôle
   mutant présent, et tout appel mutant est refusé par l'API.
5. Dans le bouton **« Médaillons »**, l'admin ne voit que **ses propres** projets et peut les
   éditer/builder/exécuter normalement.
6. Le bouton « Médaillons par utilisateur » est **absent** pour un `engineer` (UI **et** API).
7. Les projets existants ont tous un propriétaire après migration ; les modules 3/4/5/6/8
   fonctionnent sans régression.
