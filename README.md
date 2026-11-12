# THE LAB

Un atelier de travail partagé entre l’humain et des agents généralistes. Le salon est le point d’entrée : on propose, on questionne, on confronte les résultats et on décide ensemble.

L’interface est en anglais. Les conversations, les noms déjà attribués aux agents et les documents existants conservent leur langue ; les agents continuent à répondre dans la langue de l’humain.

Cette V2 est indépendante de `vla-autolab`. Pas de migration des anciens projets, de MLflow, d’ADK, de service de messagerie ou d’exécution simulée. Le fournisseur initial est Gemini sur Vertex AI ; le code ne délègue rien à Codex.

## Démarrage

Prérequis : Python 3.11+, `uv`, Docker ou Podman avec socket compatible Docker, accès Vertex AI et ADC sur le contrôleur.

```bash
cd /home/nico/_N/thelab/the-lab-io
uv sync --frozen --extra dev
cp .env.example .env  # seulement à la première installation ; préserver une configuration existante
docker build -f Dockerfile.sandbox -t the-lab-sandbox:local .
# Renseigner .env : ADC, projet/région/modèle, socket et image du conteneur.
uv run --frozen the-lab --port 8001
```

Ouvrir **http://127.0.0.1:8001**. Une configuration locale est déjà préparée sur la machine de développement ; son fichier `.env` est ignoré par Git. Les identifiants ADC restent dans leur emplacement d’origine et ne sont jamais montés dans la sandbox.

Avec Podman rootless : `LAB_USERNS=keep-id`, `LAB_SELINUX=true` si nécessaire, et le socket de votre service Podman dans `LAB_DOCKER_HOST`. Le service de conteneurs doit pouvoir accéder aux chemins absolus du dossier `data`.

L’application écoute uniquement sur loopback. Pour y accéder depuis un autre ordinateur, utiliser un tunnel SSH. Elle n’a pas encore d’authentification multiutilisateur et ne doit pas être exposée directement sur Internet.

La suppression d’un projet retire ses fichiers et ses données SQLite. L’espace SQLite libéré est ensuite rendu au disque par petits lots lorsque le contrôleur n’a plus de travail modèle en cours et qu’aucun message récent n’est arrivé. Cette maintenance ne bloque pas volontairement un autre écrivain : elle réessaie plus tard si SQLite est occupé. Au premier démarrage d’une ancienne base, THELAB crée une sauvegarde vérifiée sous `data/backups/before-sqlite-compaction-*`, reconstruit la base une seule fois et active le nettoyage incrémental. Les liens de recherche en mémoire sont vérifiés après reconstruction. Les sauvegardes sont conservées séparément ; supprimer un projet ne supprime pas ces copies historiques.

## Modèles et améliorations du harness

Gemini 3.7 Flash est validé sur Vertex `eu`. Chaque agent possède désormais son propre modèle et niveau de réflexion, choisis uniquement par l’humain depuis sa carte. Un enfant hérite du choix de son parent à sa création. Un changement attend la fin du tour outil/modèle en cours ; les commandes continuent. Le choix global sert de défaut aux nouveaux projets et ne remplace pas les choix des équipes existantes. `data/inference.json` conserve ces défauts, prioritaires sur `.env`.

Commandes courtes avec résultat immédiat, arrêt explicite des logs excessifs, lecture PDF, références de sources conservées après compression et diagnostics d’échecs répétés : voir [configuration, limites et validations](docs/harness-evidence-and-local.md). Qwen3.8 27B et Qwen3-Coder 30B-A3B sont maintenant installés et validés sur le GPU de cette machine. Cliquer sur le nom du modèle dans le chat pour choisir un preset ou un nouvel identifiant. Voir [modèles locaux, mesures et changement de modèle](docs/local-models.md). Sur une autre machine, le script d’installation récupère les poids et le moteur CUDA.

## Modèles mixtes, livrables dans le chat et histoire du projet

Une équipe peut mélanger plusieurs modèles Gemini avec un type de modèle local installé (Qwen ou Gemma). Les appels cloud restent parallèles ; les appels locaux passent dans une file explicite, pour respecter l’unique moteur GPU. Le budget financier reste commun au projet, avec attribution par modèle. Aucun agent ne peut changer son propre modèle et aucun repli cloud n’est automatique. Lors d’un changement vers un contexte plus petit, les anciens tours sont résumés par fragments compatibles ; les dernières demandes humaines restent intactes et les originaux archivés.

L’explorateur et l’éditeur à onglets restent accessibles à côté du chat, avec recherche de fichiers (`Ctrl/Cmd+P`). Il n’y a plus de panneau Run/Test ni de terminal intégré. Pour exécuter le projet sur sa machine, l’humain peut demander au directeur un script de préparation de l’environnement, d’installation des dépendances et de lancement, puis l’exécuter dans son propre terminal. Les agents continuent à coder et à tester dans leur conteneur ; leurs sorties restent consultables dans **Activity**. Les anciennes traces de terminaux sont conservées, mais aucun outil ne propose de nouvelles exécutions sur la machine de l’humain.

**Les livrables s’affichent directement sous les messages** : images, lecteurs audio/vidéo, code avec coloration et pages HTML/SVG interactives. Un agent utilise `attachment(operation="publish", path="motion/index.html", caption="Voici l’animation. Qu’en penses-tu ?")`, ou publie plusieurs fichiers puis envoie leurs identifiants dans `chat(attachments=[...], text=...)`. Il n’est pas nécessaire d’ouvrir une vue de prévisualisation séparée. La page HTML et ses ressources locales référencées sont conservées en version immuable ; `files` permet d’ajouter des fichiers de données chargés dynamiquement. Le navigateur l’exécute sur une origine séparée, sans accès au contrôleur. Les dépendances distantes ne sont pas chargées automatiquement ; prévoir une version locale ou autonome. Une application nécessitant un serveur backend, des cookies ou du stockage d’origine doit être lancée séparément.

Le bouton de pièce jointe, le glisser-déposer et le collage d’image acceptent documents, code, images, audio et vidéo. La limite par fichier est de 100 Mio, ajustable via `LAB_ATTACHMENT_MAX_BYTES`. Le fichier est partagé à l’équipe, même si son message reste privé. Une copie de travail se trouve sous `attachments/` ; l’original immuable est conservé séparément et compte également dans le stockage du projet. Le modèle destinataire reçoit seulement les médias pertinents. Gemini peut traiter nativement les formats pris en charge ; les adaptateurs locaux signalent leur limitation au texte. Les limites propres au fournisseur continuent de s’appliquer. Voir la [référence officielle des entrées Gemini](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/inference).

**Decision graph**, directement dans la barre au-dessus du chat, ouvre le graphe navigable du projet. L’onglet **Timeline** propose la chronologie correspondante. Les liens relient les sources effectivement enregistrées : messages, réponses, délégations, appels, commandes, publications et décisions de configuration. Le détail indique les preuves disponibles ; « in context » ne prouve pas qu’un message a causé une décision. Les anciens projets peuvent manquer de liens ou de versions de fichiers. Cette vue consulte l’histoire : elle ne relance pas les commandes et ne restaure pas le projet. Elle expose les explications publiques, jamais un raisonnement interne privé.

## Collaborer

- Créer un projet avec son objectif. Le directeur commence à travailler avec de vrais outils.
- Écrire dans le salon : sans mention, le message est livré au directeur. `@Maya` livre le message à Maya, où que soit la mention dans le texte. `@all` livre explicitement à tous les agents ouverts.
- Les mentions dans les bilans et mises à jour des agents sont des références : elles ne réveillent pas les collègues. Un agent fermé peut toujours être cité. Les échanges ordinaires entre agents sont lus au prochain tour sans annuler les outils prévus ; une correction urgente peut utiliser `chat(interrupt=true)` pour demander une réévaluation avant le prochain outil.
- Les intentions publiques des agents sont repliées près de leurs messages. Le lien **Intention(s)** ouvre un groupe ; **Show intentions** les ouvre toutes et mémorise cette préférence dans le navigateur. Les bilans courts restent visibles en plus petit et en italique. Ces textes sont des communications publiques du modèle, pas son raisonnement interne privé.
- Cliquer sur un agent pour ouvrir une conversation directe. Les autres agents ne reçoivent pas automatiquement cet échange.
- Choisir **Idea** pour proposer une piste, **Decision** dans le salon pour enregistrer une orientation dans `DECISIONS.md`. Les décisions d'une conversation directe restent dans ce canal.
- **Memory** recherche les notes, anciens échanges et archives. **Notes** sur un agent ouvre ses carnets de perspective et de travail. Les documents restent en Markdown libre ; **Previous versions** permet de préparer une restauration. Voir [Mémoire vivante](docs/memory.md).
- Lorsqu'une limite de stockage, coût, agents ou commandes est atteinte, une carte du directeur permet d'approuver un nouveau plafond, conserver celui-ci ou mettre le projet en pause. La détection est automatique, sans appel modèle supplémentaire. Les limites des agents et commandes sont réglables par projet. Voir [Décisions de quota](docs/quota-decisions.md).
- Répondre aux questions des agents dans les cartes dédiées. Une question bloquante attend une réponse explicite ; les autres agents continuent.
- Un message comme `STOP` ou `@Maya STOP` reste une instruction à interpréter par l’agent, qui peut terminer son opération en cours avant de s’arrêter. Le bouton **■ Stop** est le contrôle immédiat : pause de toute l’équipe depuis le salon, ou de l’agent et de ses descendants depuis sa conversation. La reprise après ce bouton est explicite.
- Après l’arrêt, le bouton devient **▶ Resume**. Une pause globale se reprend au niveau du projet, y compris depuis une carte d’agent ; une pause locale reprend l’agent et ses sous-agents. Les questions bloquantes et les limites du projet restent respectées.
- Ouvrir **Activité** pour voir les commandes, leurs sorties réelles et leurs codes de retour. Un terminal permet d’envoyer du texte au processus ou de l’arrêter.
- Ouvrir **Mémoire** pour lire et modifier les documents. L’éditeur refuse d’écraser un fichier modifié depuis son ouverture.
- Les limites et la reprise restent disponibles dans les réglages, y compris après un échec. Un agent terminé reste consultable ; son parent ou l’humain peut le clore.

## Ce qui persiste

```text
data/
  control.sqlite              état opérationnel, messages, livraison, sessions et événements
  projects/<id>/              le vrai dossier monté en /project dans la sandbox
    OBJECTIVE.md
    STATE.md
    DECISIONS.md
    notes/                    créé selon les besoins du projet
    ...                       code, tests, données, résultats
    .thelab/                  environnement Python partagé, home, temporaire
  runtime/<id>/<job>/          état et sortie de chaque commande
  history/<agent>/             historiques originaux avant compression
  assets/<project>/<id>/       originaux immuables des pièces jointes et publications
  host-runtime/<project>/      superviseur et sorties des commandes sur la machine
```

Les fichiers du projet ne sont pas une synchronisation différée : le conteneur travaille sur le même dossier monté. Les documents de mémoire sont relus à chaque appel du modèle. Les discussions et hypothèses pertinentes doivent être consolidées dans ces fichiers ; toute la conversation n’est pas réinjectée à tous les agents.

## Exécution et reprise

Un conteneur persiste par projet. Chaque commande reçoit un processus supervisé, un PTY et un groupe de processus propres. Le répertoire de travail est explicite ; `cd` et les variables shell ne survivent pas à une commande, contrairement aux fichiers et à l’environnement Python partagé. `/tmp` est un dossier du projet, sans petit tmpfs supplémentaire.

Une commande avec `timeout=0` peut rester active comme service ou entraînement. Elle survit au redémarrage du contrôleur, tant que le conteneur reste vivant. Le superviseur ne relance jamais automatiquement une commande interrompue. Lorsqu’une action a un résultat incertain après crash, l’agent doit inspecter le travail avant de la retenter. Pause/fermeture d’un agent arrête aussi ses commandes et ses descendants.

Les messages sont stockés avant leur livraison. Leur consommation et leur insertion dans le contexte ont lieu dans une même transaction. Les messages, y compris `STOP`, sont pris en compte entre les appels d’outils. Le bouton d’arrêt passe directement par le contrôleur : il persiste la pause, annule les boucles modèle et demande l’arrêt des processus concernés, sans appeler Gemini. Les commandes déjà en cours de lancement sont suivies jusqu’au retour du lancement avant leur arrêt. Une réponse reçue pendant une attente de commande rend la main à l’agent.

Une réponse Gemini vide, tronquée ou invalide n’est ni exécutée ni ajoutée à l’historique. Le contrôleur redemande une réponse exploitable, en rappelant de respecter les dernières instructions humaines. Après trois tentatives infructueuses, l’agent passe en **Récupération Gemini**, sans échec de sa tâche ni arrêt de ses collègues. Les reprises automatiques sont espacées de 30, 60, 120, 240 puis 300 secondes, sous les limites existantes ; cet état persiste au redémarrage. Un refus explicite du fournisseur exige une intervention, sans répétition automatique.

La compression crée un résumé factuel via Gemini et conserve l’historique original. Les décisions humaines, questions ouvertes, fichiers et travaux en cours sont fournis séparément du résumé. Ce mécanisme est implémenté ; la rétention de connaissances sur plusieurs jours reste à évaluer.

## Limites explicites de cette première tranche

- Workspace partagé, sans fusion automatique de worktrees. Les agents doivent se répartir les fichiers. L’édition textuelle exacte détecte certains conflits ; elle ne protège pas contre toutes les courses avec des commandes shell concurrentes.
- Les services HTTP sont prévisualisables ; pas encore de proxy WebSocket, de navigateur intégré aux outils agent, ni d’ordonnanceur GPU.
- Budget initial : 30 USD, tokens sans plafond, stockage global de 5 Go. Le coût est une estimation avec tarifs configurés, pas une facture fournisseur. Sans tarifs, l’interface l’indique et ne prétend pas appliquer le plafond financier. Le contrôle du disque est périodique, pas un quota noyau dur.
- Les statistiques de fichiers mesurent les changements du projet pendant une période de travail : des changements concurrents peuvent être comptés dans plusieurs bilans. Une validation référencée signifie que des commandes ont réussi, pas que le résultat est scientifiquement prouvé.
- Pas de push Git distant, de compatibilité avec les anciennes bases, ni de promesse d’autonomie validée sur 72 heures.

## Vérification

```bash
uv run --frozen --extra dev pytest -q
LAB_CONTAINER_TESTS=1 uv run --frozen --extra dev pytest tests/test_sandbox.py -q
# Chrome et socket conteneur disponibles ; projets de test isolés :
uv run --frozen --extra dev python scripts/check_workbench_browser.py
uv run --frozen --extra dev python scripts/check_working_notes_browser.py
# Consomme de vrais appels Vertex AI ; conserve son projet pour inspection :
uv run --frozen --extra dev python scripts/check_live.py
uv run --frozen --extra dev python scripts/check_resume.py
```

Les tests de stockage/routage n’utilisent pas de faux modèle. Le test de conteneur est ignoré sans activation explicite. Le parcours live utilise réellement l’API, les agents et le conteneur ; aucun succès fournisseur n’est simulé.

Voir [les choix d’architecture](docs/architecture.md) et [les validations effectuées](docs/validation.md).

## Échanges et attentes

Les agents lisent le salon à leurs frontières de travail. Une attente reste réceptive aux informations générales et conserve sa dépendance. Les demandes adressées, réponses, fins de jobs et décisions humaines passent par des événements persistés, sans relance périodique du modèle. **Reply** et **Discussion** permettent de rejoindre les fils publics. Voir [le fonctionnement et les validations](docs/event-collaboration.md).

## VS Code prototype

The local extension reuses the THELAB room with native Explorer, file editing and
a host terminal. See [installation and usage](extensions/thelab-vscode/README.md).
The controller must already be running; closing VS Code does not stop the team.
