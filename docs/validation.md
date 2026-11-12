# Validation history

## Fresh-clone installation — 2026-11-12

Validated in a separate clone on Fedora Linux with rootless Podman and SELinux,
using Python 3.13 for the fresh environment. No production project was used and
no model-generation request was made.

- `setup.sh`: installed the locked runtime dependencies, created `.env` with mode
  0600, detected Podman rootless/SELinux, and built the sandbox from the Dockerfile
  with real Debian/PyPI downloads. The host uses a custom Podman socket; the
  `LAB_DOCKER_HOST` override was validated and persisted in the new configuration.
- `doctor.py --sandbox --network`: real supervisor startup, shared host/container
  file writes, temporary-file access, Python/pip and HTTPS to PyPI passed. A missing
  Gemini project produced a clear failure; supplying the project and existing ADC
  path passed the configuration check. Pricing remained explicitly unconfigured.
- Repeated setup from outside the checkout preserved the exact `.env` contents and
  a data-file sentinel, retained restrictive permissions and reused the image cache.
- `start.sh --port <free-port>` launched the fresh controller from another working
  directory. Health returned `ok`; the project list was empty. Chrome displayed
  the English welcome page and new-project dialog with no JavaScript errors. The
  test controller shut down and diagnostic containers were removed afterwards.
- Regression: **309 passed, 15 deselected** (live/container suites excluded).
  Ruff, shell syntax and local documentation links passed.

Local evidence: `artifacts/install-validation-20261112/` (ignored by Git).
This validates the installation path on the tested host, not every Linux
configuration. Native Docker, local GPU downloads and paid Gemini connectivity
were not rerun in this installation check. Existing production containers and
the production controller were left running.

## Original first-stage validation

Vérifications effectuées le 24 septembre 2026, sur cette machine, avec Gemini 2.5 Pro / Vertex AI `europe-west4` et Podman rootless. Aucune réponse fournisseur, commande ou conversation de démonstration n’a été simulée.

## Contrats techniques

- 12 tests de stockage, routage, décisions, questions humaines, édition et reprise : réussis.
- 1 scénario d’intégration conteneur : réussi. Erreur d’import Python, commande corrigée, fichier réel sur disque, reconnexion avec un nouvel adaptateur, non-répétition d’un job existant, arrêt, timeout, installation réelle de `six`, téléchargement HTTPS et déplacement depuis `/tmp`, puis import dans une autre commande.
- Ruff : vérification réussie. Deux avertissements de dépréciation proviennent des dépendances de test / du SDK avec Python 3.14 ; aucun échec associé.

## Interface réelle

Chrome a vérifié création de projet, message humain à droite, décision inscrite dans le fichier mémoire, édition du document, changement des limites et suppression effective du dossier. Aucun `pageerror`, aucun débordement horizontal à 390 px. Captures dans `artifacts/`.

Un second passage sur le projet Gemini réel a affiché la sortie `3 passed` dans le terminal, ouvert l’équipe sur mobile puis une conversation directe avec le directeur. Celui-ci a répondu à la question sur l’emplacement de `normalize.py`. Aucun `pageerror` sur ce parcours. Captures : `live-room.png`, `live-terminal.png`, `live-direct-mobile.png`.

## Parcours Gemini et sous-agent

Projet conservé : **Atelier · validation réelle**, ID `13499dc9cc034411`.

Le directeur a posé une question bloquante sur le traitement des accents. La réponse a été livrée ; Maya a été créée pour écrire `normalize.py`, pendant que le directeur écrivait `test_normalize.py`. Une mention humaine adressée à Maya pendant son travail a été prise en compte. Le directeur a exécuté `pytest` dans la sandbox : **3 tests réussis**, puis écrit `STATE.md`, récupéré le résultat et fermé Maya.

Preuve de commande : `j57bf534433344bad`. Sortie réelle dans `data/runtime/13499dc9cc034411/j57bf534433344bad/output.log`. Résumé du parcours dans `artifacts/live-result.json`. Coût estimé de ce parcours : **0,11625 USD**, avec les tarifs locaux configurés.

Limite observée : la consigne accessoire d’échanger sur la version Python n’a pas été suivie. Ce scénario établit la délégation, l’intervention humaine, la livraison du résultat et l’exécution des tests ; il n’établit pas la qualité d’un débat autonome ni le respect exhaustif d’une consigne complexe.

## Redémarrage réel du contrôleur

Un second serveur de test sur le port 8002 a été arrêté après création de `resume.py` et ouverture d’une question bloquante. Après redémarrage du processus, le même identifiant de question et le fichier étaient présents. La réponse humaine a relancé la session Gemini, puis une commande réelle a produit `resume proof`. Le serveur et le conteneur de test ont ensuite été arrêtés ; les preuves sont conservées dans `artifacts/restart-result.json` et le dossier indiqué dans ce fichier. Coût estimé : **0,0358475 USD**.

## Ce qui n’est pas démontré

Pas de validation sur 72 heures, d’évaluation répétée de la compression de contexte, de benchmark comparatif avec Codex/Claude, d’entraînement GPU ou de collaboration sur des modifications concurrentes complexes. Les tests réussis ci-dessus ne doivent pas être présentés comme ces garanties.

## Correction de l’arrêt humain — 24 septembre 2026

`LAB_CONTAINER_TESTS=1 .venv/bin/pytest -q` : **41 tests réussis**, dont deux scénarios avec de vrais conteneurs. L’arrêt humain annule les tâches concernées, couvre les descendants, conserve les historiques et reste effectif après réouverture du stockage. Les notifications tardives et réponses aux questions ne réveillent pas les agents en pause. Le test conteneur vérifie l’arrêt effectif d’une commande de sous-agent avant son écriture finale sur disque.

Le parcours Chrome vérifie aussi le bouton Stop, la pause du projet et de ses agents, le message de contrôle et la conservation du brouillon. Aucun `pageerror`, aucun débordement horizontal sur mobile. Le contrôleur sur 8001 a été rechargé ; palin2 et ses cinq agents ont été vérifiés en pause, sans erreur courante. Aucun appel Gemini supplémentaire pour cette correction.

## Récupération Gemini et clarification de STOP

L’interception des messages `STOP` a ensuite été retirée conformément à la clarification humaine. Seul le bouton ou l’API de pause déclenche l’arrêt immédiat. **48 tests réussis**, dont les deux scénarios conteneur réels, après cette révision. Les nouveaux tests vérifient la récupération durable après réponse vide ou malformée, le calendrier de reprise après redémarrage, la temporisation croissante, l’absence d’échec propagé aux collègues, l’annulation par pause explicite et l’absence de répétition automatique des refus fournisseur.

Le diagnostic réel autorisé sur l’historique de palin2 a produit une réponse acceptée au premier essai avec l’instruction de réparation ; l’outil `job` proposé n’a pas été exécuté. Les métadonnées sont conservées dans `artifacts/palin2-diagnostic/recovery-stop.json`. Les tests de protocole et de planification restent distincts de cet appel réel : ils ne simulent pas un modèle ou une exécution réussie. Le parcours Chrome a été rejoué pour le bouton d’arrêt explicite et les fonctions existantes.

## Reprise après un arrêt explicite

Dans `enco`, le directeur était `idle` alors que le projet restait `paused=true` : la reprise individuelle n’avait pas levé la pause globale, et `kick` refusait donc de relancer la boucle. Le bouton du chat ne proposait pas non plus de reprise. Le contrôle du chat alterne désormais Stop/Reprendre ; une reprise sous pause globale reprend le projet, tandis qu’une reprise locale inclut les descendants en pause. La reprise met à jour l’activité et ne duplique pas les messages destinés aux descendants.

50 tests réussis, 2 tests conteneur inchangés non relancés. Les régressions couvrent l’état exact rencontré dans `enco`, la planification effective des boucles, la portée locale, l’absence de messages de reprise en double et le maintien de la pause si le budget est épuisé. Le parcours navigateur vérifie Stop → Reprendre → Stop avec une vraie question bloquante pour vérifier l’état de reprise sans déclencher d’appel modèle payant.

## Chat : intentions repliables et bilans discrets

`scripts/check_intentions_ui.py 716f32ef43604f5a` vérifie dans Chrome les messages réels d’enco, sans créer de conversation simulée ni appeler Gemini. Les 195 messages chargés sont présentés en 97 blocs, avec 41 groupes d’intentions repliables. Les messages ordinaires restent visibles ; les intentions précédentes du même agent sont regroupées près de sa réponse, sans franchir une nouvelle intervention humaine. Les intentions sans réponse associée restent accessibles à leur emplacement.

Vérifiés : ouverture individuelle, navigation clavier, conservation de l’ouverture lors d’un vrai rafraîchissement API, affichage/masquage global, préférence globale conservée au rechargement, bilans courts en petit italique et absence de débordement à 390 px. Aucun `pageerror`. Captures : `artifacts/intentions-collapsed.png`, `artifacts/intentions-expanded.png`, `artifacts/intentions-mobile.png`. Seuls les textes publics déjà enregistrés comme `update` sont concernés ; aucun contenu de réflexion privé n’est demandé ou affiché. Aucun message ni historique n’a été supprimé ou réécrit.

## Interface anglaise

Libellés statiques et dynamiques traduits, attribut `lang=en`, nombres/dates au format anglais, unités B/MB/GB, contrôles et diagnostics du contrôleur en anglais. Les anciennes activités système sont traduites à l’affichage sans réécrire les conversations ni renommer les agents existants. Les nouveaux projets utilisent le nom par défaut `Director`.

54 tests réussis ; trois tests conteneur sans rapport avec la traduction non relancés. Les parcours Chrome `check_browser.py` et `check_intentions_ui.py` ont réussi après rechargement du contrôleur : création, Stop/Resume, fichiers, budgets, suppression du projet de test et intentions repliables, sans erreurs JavaScript ni débordement mobile. Les assertions incluent les libellés anglais et les nouvelles activités générées par le contrôleur.
