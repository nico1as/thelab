# Principes de la V2

## L’humain participe au travail

Le salon, les mentions et les questions humaines sont des entrées opérationnelles de la boucle. Une idée ne devient pas implicitement un ordre ; une décision est conservée dans les fichiers. Les agents peuvent demander une précision sans immobiliser toute l’équipe. Les conversations directes ont leur propre canal, consultable par l’humain et fourni au destinataire.

## Une seule boucle, des missions temporaires

Tous les agents utilisent `Runtime.run` et le même jeu d’outils. Le directeur est un agent chargé de coordonner, pas une classe différente. La création d’un sous-agent est récursive, sous une capacité simultanée commune. La fermeture conserve les messages et fichiers et arrête les descendants/processus concernés.

Les conventions de coopération sont des valeurs par défaut : des règles explicites de
compétition peuvent autoriser des implémentations concurrentes ou des modifications du
travail adverse dans le projet. Le protocole demandé (équipe, indépendance, soumission,
validation) fait partie du résultat ; le résoudre seul n'est pas une réalisation équivalente.
Ces attentes relèvent du prompt et du jugement des agents, sans classificateur de missions.

Les outils peuvent s'exécuter sans narration. Leur métadonnée `communication` optionnelle
porte seulement un `channel` explicite et un éventuel `natural_speech` ; les anciens
`strategy`/`share` restent lisibles pour la reprise. Les échanges significatifs utilisent
`chat`. L'absence de progression ne rend pas une commande invalide, mais une destination
privée incorrecte n'est jamais remplacée implicitement par le salon public.

## Frontières du code

- `api.py` : API locale, événements SSE, fichiers, interface.
- `runtime.py` : livraison, boucle modèle/outils, collaboration, reprise et limites.
- `model.py` : contrat d’outils et adaptateur Gemini ; aucun stockage fournisseur supplémentaire.
- `store.py` : SQLite WAL, transactions brèves et état opérationnel.
- `memory.py` : index textuel reconstruisible des notes/échanges/archives et instantanés des notes.
- `execution.py` : conteneur persistant et transport Unix vers le superviseur.
- `sandbox_daemon.py` : processus réels et journaux, indépendant du contrôleur.
- `files.py` : accès aux fichiers et bilan des changements.
- `static/` : interface HTML/CSS/JavaScript sans chaîne de build ni service frontend distinct.

Les sorties d’outils sont des données, pas des instructions de confiance. Les agents partagent une sandbox et des fichiers : cette séparation protège le contrôleur et ses identifiants, elle n’isole pas des agents mutuellement hostiles. Les contrôles d’accès de l’API supposent un opérateur local.

Sur un hôte SELinux, les labels du workspace sont gérés par l'hôte et le montage.
Une copie de contenu doit conserver le label de sa destination : `shutil.copyfile`
copie les octets, `shutil.copy` ajoute les permissions. `copy2`/`copystat` tentent
aussi les attributs étendus, dont `security.selinux`, et peuvent déclencher un refus
`relabelto` même si la copie réussit. Le contexte d'environnement indique cette
contrainte quand le montage SELinux est configuré ; aucune politique locale ni
modification de la bibliothèque Python n'est installée pour contourner le refus.

## Durabilité et résultats incertains

Le message et ses destinataires sont enregistrés atomiquement. La consommation de la boîte de réception et son insertion dans la session sont atomiques. La réponse du modèle contenant les outils est persistée avant les effets. Les résultats des outils terminés sont réutilisés ; une action en cours au moment du crash est déclarée incertaine, jamais rejouée aveuglément. Le lancement d’une commande est également idempotent par identifiant dans le superviseur.

Cette approche n’affirme pas une exécution exactement une fois pour des effets externes arbitraires. Un téléchargement, une modification ou une requête réseau peut avoir eu lieu avant que le résultat ait été enregistré. L’agent reçoit cette incertitude et doit vérifier.

Les réponses vides, arguments invalides et erreurs de transport partagent un budget
durable de six tentatives applicatives infructueuses par incident et par agent, y compris
les échecs de résumé. Chaque invocation de l'adaptateur utilise au plus trois tentatives,
dans la limite du solde restant. Une reprise différée ne recrée pas un budget illimité.
Après épuisement, seul l'agent concerné est en pause ; l'historique reste intact et une
reprise explicite ou une génération réussie remet le compteur à zéro. Les corrections
d'arguments identifient outil, champ et type d'erreur sans recopier les valeurs privées.
Les tentatives HTTP internes du SDK fournisseur sont distinctes de ce budget applicatif.

## Mémoire et contexte

Les documents de projet font autorité sur les connaissances partagées. Le contexte contient aussi l’identité de l’agent, sa mission, l’équipe active, les questions ouvertes et les dernières commandes. Les extraits de documents sont bornés avec indication de troncature ; l’agent peut lire la suite par l’outil fichiers.

Les anciens tours peuvent être compressés par un appel Gemini dédié. Les historiques sont archivés avant remplacement. Une fenêtre de contexte plus longue ou une compression existante ne prouve pas la continuité intellectuelle : celle-ci devra être évaluée par des scénarios d’interruption, de divergence et de reprise sur plusieurs cycles.

La [mémoire vivante](memory.md) complète ces références par des carnets personnels et techniques en
Markdown libre, une bibliothèque organisée par l'équipe et la recherche dans les conversations et
archives. Les fichiers font autorité pour les notes ; SQLite pour les messages. Les agents accèdent
aux sources communes et à leurs propres échanges directs/archives. L'humain peut tout consulter.
Les bilans publics sont séparés des réponses directes. Le compactage conserve les tours techniques
récents complets et une référence vers l'historique original.

## Ressources partagées — 1er octobre 2026

Le panneau **Resources** réunit les annonces de ressources, les chemins présents,
les environnements Python reconnus et les commandes supervisées actives. Il
s'appuie sur les fichiers et la table `records` existante ; aucun service, agent
de surveillance ou stockage supplémentaire n'est introduit. La découverte de
fichiers reste limitée à la racine, paginée : pas de parcours récursif de datasets
ni de calcul de leur taille à chaque tour.

L'outil `resources` propose `inspect`, `packages`, `claim`, `publish` et `release`.
Une ressource est identifiée par son chemin normalisé dans le projet ; sa légende,
sa source et ses notes sont libres. Les sources identiques sont signalées pour
faciliter la réutilisation de données déjà préparées ailleurs. Un résumé léger
des annonces récentes/actives est réinjecté dans le contexte ; son nombre total
et l'outil de consultation des autres pages sont explicites. Les notes complètes
restent accessibles avec `inspect`.

`claim` annonce un travail partagé avant de le commencer. L'opération est
atomique : deux agents ne reçoivent pas simultanément une annonce exclusive sur
le même chemin, un chemin parent/enfant ou la même source explicite. Le perdant
obtient le collègue et sa commande à consulter. **Cela ne verrouille pas les
fichiers** : les agents peuvent s'entendre dans le chat et collaborer librement.
Il n'y a ni analyse sémantique des commandes, ni classification obligatoire des
datasets, ni obligation d'annoncer chaque petite édition.

`command(resource_paths=[...])` lie les chemins déjà annoncés par cet agent à sa
commande, atomiquement avant le lancement. Ses collègues peuvent consulter ou
attendre ce même job. La fin, l'échec ou l'arrêt du job rend l'annonce inactive,
même après redémarrage. Un fichier partiel n'est jamais publié automatiquement.
Les annonces sans commande liée sont libérées quand leur agent finit son tour
sans attente ; un propriétaire interrompu ou archivé ne conserve pas une annonce
active, sauf si sa commande liée tourne encore. Les pauses et attentes ne sont
pas une raison de voler un travail. Aucun délai d'expiration arbitraire n'est utilisé.

`publish` est une déclaration explicite de disponibilité avec un chemin présent,
pas une preuve de validité du dataset, ni de compatibilité d'un environnement.
Les ressources disparues sont signalées. Le propriétaire et l'humain peuvent
libérer une annonce ; une commande liée encore active doit d'abord terminer ou
être arrêtée avec les contrôles existants. Libérer ne supprime aucun fichier.
Les révisions empêchent un ancien formulaire humain d'écraser une annonce plus
récente. Ces annotations sont publiques ; elles ne reprennent jamais implicitement
le contenu des conversations privées. Les publications ne réveillent pas tous
les agents : les points de travail, messages et attentes sur jobs restent les
mécanismes de collaboration.

`command(environment_change=true)` applique le verrou partagé
`/project/.thelab/install.lock` autour de la commande complète, avec des arguments
correctement échappés. Cela sérialise les installateurs qui utilisent cette option,
sans sérialiser le reste du travail. L'attente du verrou compte dans le timeout.
Les commandes libres restent possibles ; ce mécanisme ne prétend pas intercepter
toutes les installations arbitraires. Ne pas imbriquer un second `flock` sur le
même verrou dans une commande déjà protégée.

Le panneau **Venv-local packages** lit les métadonnées réellement présentes dans
le venv, sans import Python, appel modèle ou démarrage de conteneur. Les paquets
hérités de l'image système et de `PYTHONPATH` ne figurent pas dans cette lecture :
l'interface et l'outil l'indiquent explicitement. Leur absence ne prouve pas leur
indisponibilité ; `python -m pip list` dans la sandbox montre l'environnement
effectif, et un test d'import vérifie ce qui fonctionne. Les commandes affichées
sont les jobs supervisés du projet, pas un inventaire exhaustif de `/proc`.

Validation : 191 tests passent, 12 intégrations restent opt-in dans la suite
standard. Les deux nouvelles intégrations ont été exécutées avec Docker réel :
reprise d'une ressource après un job en échec et exclusion mutuelle de deux
sections d'installation, avec conservation exacte des arguments shell. Le
parcours Chrome utilise lui aussi une vraie commande en conteneur, sans appel
modèle : `scripts/check_resources_browser.py`, preuves dans
`artifacts/shared-resources-ui/`. Ces contrôles valident les mécanismes ; leur
bonne utilisation sur une mission longue reste à évaluer avec les agents réels.

## Cycle de vie des agents — 20 octobre 2026

Le parent décide quand une contribution est acceptée et range son équipe avec
`manage_agent(id, action="sleep"|"wake"|"archive", instruction=...)`. L'humain
dispose des mêmes contrôles dans les cartes. Les agents restent généralistes ;
le harness ne décide pas sémantiquement qu'une mission est achevée.

- **En attente** : une mission reste ouverte, les abonnements et les informations
  du salon peuvent permettre de reprendre un travail utile.
- **En sommeil** : aucun réveil par le salon, `@all`, un pair, une notification de
  job, un redémarrage ou une reprise générale du projet. Mémoire, historique,
  fichiers et messages sont conservés. Pas d'appel modèle ni de place occupée
  dans le quota d'agents actifs.
- **Archivé** : retiré de l'équipe, historique et fichiers conservés, sans réveil.
  Aucun délai automatique d'archivage.

Un message explicitement adressé par l'humain ou le parent réveille un agent
endormi pour cette demande. Après sa réponse, il retourne en sommeil s'il n'a
plus de dépendance, de commande active, d'enfant actif ou de nouvelle demande.
Un pair peut laisser un message durable, mais reçoit l'indication que son
destinataire dort ; il doit demander au parent de le réveiller s'il a besoin
d'une réponse. `@all` ne cible que l'équipe éveillée.

Un réveil explicite via l'outil ou **Wake** porte une nouvelle instruction et
laisse au parent le soin d'accepter la contribution puis de rendormir l'agent.
L'instruction est un message durable ; la mission originale reste conservée.
Réveiller le parent ne réveille pas ses enfants. Une pause globale reste
prioritaire : un réveil peut préparer une demande, sans lancer d'inférence tant
que le projet reste en pause. Le quota actif est vérifié lors du réveil.

Sleep et Archive refusent une sous-équipe ayant un traitement modèle, des actions
en attente d'exécution ou des commandes actives. Il faut attendre la remise du
travail ou arrêter explicitement les commandes avant de ranger l'équipe.
Sleep endort la sous-équipe inactive, supprime ses abonnements de réveil et libère
ses annonces de ressources sans job ; il ne supprime aucune preuve.

L'interface représente les liens `parent` réels en arborescence, dans la colonne
de droite comme dans le panneau mobile **Team**. Les branches sont repliables et
conservent leur état pendant les mises à jour ; chaque carte reste accessible pour
le chat privé, les notes et les contrôles. Les filtres **Sleeping agents** et
**Show archived agents** réaffichent ces agents à leur place dans la hiérarchie,
avec leurs ancêtres si nécessaire. Les cartes endormies conservent les boutons
**Wake / Archive**, la dernière transition et son auteur. Un message privé indique
qu'il réveillera uniquement l'agent sélectionné. Les anciens agents ne sont pas
classés automatiquement comme terminés : leur parent ou l'humain doit les ranger.

Validation : `tests/test_agent_lifecycle.py` couvre les transitions sur SQLite,
le routage public/privé, les autorisations, les quotas, la reprise et les équipes
imbriquées, sans réponses modèle simulées. Le test conteneur
`test_sleep_and_archive_refuse_real_running_job` vérifie le refus de sommeil
pendant une vraie commande. `scripts/check_agent_lifecycle_browser.py` exerce
Chrome et l'API avec un projet temporaire et l'inférence en pause ; captures et
résultat dans `artifacts/agent-lifecycle-ui/`. Ces contrôles valident le mécanisme ;
la discipline de remise du travail par le directeur reste à observer en mission.

## Explorateur du workspace — 20 octobre 2026

La navigation de gauche conserve la liste des projets et ajoute leur arborescence
dépliable. `/api/projects/{pid}/tree` lit un seul dossier, avec pagination de
200 entrées, dossiers vides compris. Les dossiers internes, dépendances et liens
symboliques sont exclus. Aucun parcours récursif du workspace n'est déclenché
pour rendre le chat. Le panneau **Files / Workspace** reprend cette vue sur mobile.

Les dossiers ouverts du projet sélectionné se rafraîchissent sur les événements
de fichiers, outils, ressources et jobs, avec regroupement des notifications.
Une lecture toutes les huit secondes, uniquement quand la page est visible,
détecte aussi les fichiers issus de commandes libres. Cela ne sollicite aucun
modèle. Les autres projets ouverts peuvent être rafraîchis manuellement. Les
pages chargées et les branches dépliées sont conservées pendant les mises à jour ;
les rafraîchissements ne remplacent jamais le contenu d'un éditeur ouvert.

Les écritures explicites des agents et de l'humain enrichissent le journal
`file.changed` existant avec le chemin normalisé, création/modification et
l'empreinte stat du fichier avant/après l'écriture. Une projection incrémentale,
reconstructible et limitée à huit projets en mémoire, en extrait le créateur
enregistré et le dernier éditeur. Pas de deuxième base d'historique.
L'auteur de la version courante n'est confirmé que si les métadonnées du fichier
correspondent à celles de l'écriture enregistrée. Une modification externe rompt
cette confirmation ; une rupture dans la chaîne des versions retire l'attribution
du créateur. Les anciennes écritures sans cette preuve restent des indications
historiques, jamais une attribution inventée.

Les initiales portent les mêmes couleurs que les agents. Le survol et le panneau
fichier distinguent **Recorded creator**, **Last recorded edit**, **Writing**
(appel d'outil fichier effectivement actif) et **Work announced** (annonce de
ressource, éventuellement liée à une commande supervisée). Une commande shell
arbitraire ne permet pas d'attribuer sûrement ses écritures dans le workspace
partagé ; son auteur n'est pas déduit d'une proximité temporelle. Les annonces
ne verrouillent pas les fichiers.

L'éditeur conserve le projet d'origine de chaque fichier et la vérification de
concurrence à la sauvegarde. Les fichiers binaires sont identifiés et non éditables
en texte. À droite, **Last team message** a été supprimé ; les échanges restent
dans le salon et l'historique, avec activité et progression sur les cartes.

Validation : `tests/test_explorer.py` utilise les outils de fichier, SQLite et le
système de fichiers réels. `scripts/check_explorer_browser.py` vérifie Chrome,
les auteurs, le chargement des dossiers, la pagination, les brouillons pendant
les événements, les sauvegardes entre projets et la vue mobile. Preuves dans
`artifacts/workspace-explorer-ui/`, sans appels modèle.

## Éditeur de fichiers intégré

Les fichiers s’ouvrent dans la colonne centrale ; l’explorateur et l’équipe restent
accessibles. `static/editor.js` gère un éditeur Ace local et une session distincte
par couple projet/chemin. Les onglets conservent texte, sélection et annulation.
Le retour au chat ne ferme pas les documents. Un document sans brouillon est relu
à sa réouverture ; **Reload** recharge explicitement depuis le disque.

La coloration suit le langage (Python, JS/TS, JSON, YAML, shell, etc.). Les Markdown
ont une vue **Preview** utilisant le rendu assaini du chat et une vue **Code** sur
le même brouillon. Recherche, numéros de ligne, indentation et Ctrl/Cmd+S sont
locaux au navigateur. Les binaires restent non éditables. Ace est fourni avec sa
licence et son intégrité npm vérifiée ; aucun CDN ni serveur de langage requis.

Les sauvegardes gardent la comparaison `previous` côté API : une écriture concurrente
ne remplace pas silencieusement le fichier d’un agent. Un conflit garde le brouillon.
Fermer/recharger un brouillon demande confirmation ; quitter la page déclenche
l’avertissement du navigateur. Les brouillons sont conservés en mémoire de la page,
pas sauvegardés durablement avant **Save**. Les événements live ne reconstruisent
jamais l’éditeur et ne remplacent pas le texte en cours de saisie.

Validation : `scripts/check_file_editor_browser.py` utilise Chrome et des fichiers
réels pour la coloration, les onglets, les brouillons, Markdown, la recherche,
les conflits, la navigation chat/éditeur et le mobile. Captures et résultat dans
`artifacts/file-editor-ui/`. Les contrôles explorateur et mémoire restent séparés.

## Délibérément hors de cette tranche

Pas de hiérarchie de métiers figés, d’objets expérience obligatoires, de pipeline scientifique prédéterminé, de queue distribuée, d’ADK ou de MLflow. Les projets peuvent être une investigation, du code ou un entraînement ; leurs fichiers et preuves définissent le travail.

Le prochain jalon doit être choisi à partir des essais réels : prévisualisation/test navigateur, coordination des modifications de code, ou continuité sur des sessions longues. Le nombre de classes et d’agents ne constitue pas un indicateur de progrès.
