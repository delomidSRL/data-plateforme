# CLAUDE.md

Repère pour toute session Claude Code sur ce dépôt (`dataplatformev2` — Data Plateforme by
Delomid IT). Ajouté le 2026-12-04 (Module 21, étape 0) pour que l'état du projet se retrouve
sans avoir à re-dériver le contexte à chaque session.

## Où trouver l'état du projet

- **`ETAT-IMPLEMENTATION.md`** (racine) — référence commune à jour : stack réelle, modules
  spécifiés vs implémentés, fonctionnalités livrées hors spec formelle, décisions techniques
  observées dans le code, écarts/dettes connus. À consulter EN PREMIER avant toute modification
  non triviale ; à mettre à jour quand une session change significativement l'état décrit
  (nouveau module livré, décision technique actée, écart corrigé).
- **`module-*.md`** (racine) — une spec par module, format « house format » (vision, décisions
  d'architecture, modèle de données, étapes de construction avec leur propre « Définition du
  terminé », décisions à valider explicitement listées en fin de fichier). Le module le plus
  récent est le plus grand numéro : voir `ETAT-IMPLEMENTATION.md` §2 pour la table complète et
  la note sur la numérotation (M20 est pris par le sélecteur d'environnement dev/prod, déjà
  nommé ainsi dans le code avant que les specs n'existent pour ce module-là).
- `git log` — l'historique réel fait foi pour le détail des changements ; `ETAT-IMPLEMENTATION.md`
  en est une synthèse, pas un remplacement.

## Conventions de migration (Alembic, `backend/alembic/versions/`)

- **Une révision = son propre périmètre.** Ne jamais committer la sortie brute d'un
  `alembic revision --autogenerate` sans la relire : l'autogenerate peut détecter un drift
  ancien, non lié au changement en cours, qu'il ne faut pas appliquer (précédent concret :
  révision `ae104399803a`). Écrire la révision à la main (ou éditer celle générée) pour qu'elle
  ne contienne que les tables/colonnes réellement visées par le changement.
- Aucune migration de ce dépôt n'importe `app.*` — un backfill de données s'écrit avec de
  simples `sa.table()`/`sa.column()` sur la connexion Alembic (`op.get_bind()`), jamais avec les
  modèles ORM : ça garde la migration indépendante de l'état futur du code applicatif.
  Exemple récent complet : `a7c4e9b21d35` (Module 21 étape 1).
- Un type ENUM Postgres déjà créé par une migration antérieure se **réutilise** (`create_type=
  False`) plutôt que d'en recréer un second pour la même valeur — voir par ex. `medallion_layer`
  (défini pour `medallion_datasets.layer`, réutilisé tel quel par `project_layers.role`).
- Comparer ou insérer une valeur Python nue contre une colonne ENUM dans un backfill nécessite
  de typer explicitement la colonne proxy (`sa.column("x", postgresql.ENUM(name=..., create_type
  =False))`) — sinon Postgres refuse l'opérateur (`varchar` vs l'enum) à l'exécution.

## Ce qu'une session doit éviter de casser sans y être explicitement invitée

- `backend/app/templates/medallion/dag.py.j2` et le comportement des projets en
  `orchestration_mode='legacy'` (tous les projets existants, et tout nouveau projet tant que sa
  structure de flux n'a pas été éditée — Module 21) : `dag_render.render_dag` doit continuer à
  produire un DAG identique à l'octet près pour ces projets. Preuve automatisée :
  `backend/tests/test_dag_byte_identical.py`.
- Le registre des modèles SQLAlchemy (`backend/app/models/__init__.py`) doit rester à jour avec
  chaque nouveau fichier de modèle — `alembic/env.py` importe `app.models` pour que
  `Base.metadata` connaisse toutes les tables ; un modèle non enregistré là n'est jamais vu par
  Alembic.

## Tests

Pas de pytest dans ce dépôt (voir `backend/requirements.txt`) — les vérifications s'écrivent en
scripts Python autonomes (patron `check(name, cond)`), soit dans `backend/tests/` quand elles
doivent survivre à la session et être rejouées plus tard (ex. `test_flow_graph.py`,
`test_dag_byte_identical.py`), soit en scratch jetable sinon.
