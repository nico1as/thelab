# ECC et THE LAB : audit comparatif

Date : 25 septembre 2026. Rapport d'architecture et de code, pas un benchmark comparatif de modèles.

## Verdict

THE LAB va dans une direction pertinente : un projet durable dans lequel l'humain et plusieurs agents travaillent ensemble, avec un moteur contrôlé localement et des appels directs au modèle. ECC ne rend pas ce produit inutile. En revanche, notre implémentation ne permet pas encore de promettre une autonomie fiable sur trois jours : persister une session ne suffit pas à maintenir un objectif, préserver les découvertes et vérifier les résultats.

Il faut conserver le socle, renforcer ses contrats et mesurer ses résultats. Une nouvelle réécriture, davantage de rôles d'agents ou l'importation intégrale d'ECC ne répondraient pas aux faiblesses constatées.

## Périmètre et niveau de preuve

- THE LAB : dépôt `the-lab-io`, commit `409ac2db770d52a9cce8bd9aecbe757fcbc2e49a`. L'ancien `vla-autolab` n'est pas l'architecture évaluée.
- ECC : clone public au commit [`e482e579415fde18357cafce70f177ae19fd7f03`](https://github.com/affaan-m/ECC/tree/e482e579415fde18357cafce70f177ae19fd7f03), paquet racine 2.2.2 ; sous-projet Rust `ecc2` 0.1.0 annoncé alpha.
- Lecture ciblée des moteurs, communications, exécution, mémoire, compression, contrôles de qualité et évaluation. Ce n'est pas un audit exhaustif de chaque skill, adaptateur ou dépendance d'ECC.
- Aucun script d'installation ou hook ECC exécuté, aucun appel payant au modèle pour cette comparaison. La suite ECC n'a pas été exécutée.
- Suite THE LAB relancée : **54 passed, 3 skipped**, en 0,79 s hors restrictions de l'environnement d'audit. Les trois tests de conteneur demandent une activation explicite ; ils ne sont pas validés par cette exécution. Deux avertissements de dépréciation de dépendances sont présents. Une première exécution sous restrictions est restée bloquée et a été interrompue ; ce n'est pas utilisé comme mesure de performance du produit.
- Reproduction locale supplémentaire, sans modèle ni simulation de réponse : le résumé d'une réponse directe d'un agent est visible dans le contexte du directeur. Projet temporaire uniquement ; aucun projet utilisateur modifié.

## 1. Ce qu'ECC est réellement

Il faut distinguer plusieurs composants dans ce dépôt.

**L'intégration aux moteurs existants.** Skills, commandes, règles et hooks complètent notamment Claude Code, Codex, OpenCode et Gemini. Dans ce mode, l'exécution fondamentale, la gestion du dialogue modèle/outils et une partie de la compression dépendent du moteur utilisé. Une bonne performance du couple ECC + moteur ne mesure donc pas ECC seul. Les hooks sont du vrai code, pas seulement des instructions : accumulation des fichiers édités, formatage, vérification de types, conservation de résumés et suivi des coûts. Mais tous les contrôles ne sont pas bloquants : certains signalent ou ignorent des échecs selon leur configuration. Sources : [hooks](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/hooks/hooks.json), [formatage/typecheck](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/scripts/hooks/stop-format-typecheck.js).

**Des outils autonomes de coordination et de mémoire.** Le lanceur tmux/worktrees matérialise un plan, crée des espaces de travail et des fichiers de transmission, puis démarre des workers. La mémoire propose sauvegarde, recherche, provenance, types et portées projet/équipe/utilisateur. Les mémoires créées par outil sont explicitement non revues, pas des règles exécutables. La recherche examinée est lexicale ; ce n'est pas une preuve de rappel sémantique parfait. Sources : [orchestration](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/scripts/lib/tmux-worktree-orchestrator.js), [mémoire](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/scripts/lib/memory-vault.js).

**ECC2, un véritable orchestrateur en alpha.** Il contient un état SQLite, des processus de session, des battements de vie, un daemon, des messages structurés et une coordination de workers. Le code va plus loin que certains paragraphes prudents de son README : réutilisation d'agents disponibles, délégation, traitement de transmissions en attente, rééquilibrage et opérations de worktree existent. Il lance néanmoins des programmes de harness externes tels que `claude`, `codex` ou `gemini`. Cela recoupe une partie de THE LAB, sans être le même moteur d'exécution. Sources : [manager](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/ecc2/src/session/manager.rs), [daemon](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/ecc2/src/session/daemon.rs), [messages](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/ecc2/src/comms/mod.rs).

**Des abstractions de fournisseurs sont également présentes** dans `src/llm`, avec une interface et un exécuteur d'outils Python. Il serait donc faux de qualifier tout ECC de simple collection de prompts. Leur présence ne démontre cependant pas que tous les composants du dépôt constituent un seul moteur intégré et éprouvé. Source : [interface fournisseur](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/src/llm/core/interface.py).

## 2. Comparaison fonctionnelle

| Sujet | ECC, code examiné | THE LAB actuel | Évaluation |
|---|---|---|---|
| Moteur agent | Intégrations de harness ; ECC2 supervise des sessions externes ; abstractions fournisseur séparées | Boucle directe Gemini/outils, identique pour tous les agents | Notre indépendance est réelle, avec la responsabilité de fiabiliser cette boucle |
| Humain dans l'équipe | Plusieurs interfaces opérateur, CLI/TUI, commandes et coordination | Salon, mentions, échanges directs, questions, Stop/Resume | Notre produit est bien aligné avec le besoin de collaboration humaine |
| Délégation | Workers/worktrees ; ECC2 inclut messagerie et dispatch | Spawn récursif, parent/enfants, mêmes outils, boîte de réception durable | Nous ne sommes pas bloqués par une hiérarchie de rôles |
| Terminal | Dépend du harness lancé ; capture des processus dans ECC2 | Vrais processus supervisés, entrée/sortie, attente, état persistant | Bon socle local, pas un terminal factice |
| Environnement | Worktrees et dépendances selon intégration | Un conteneur persistant par projet, fichiers montés depuis l'hôte | Adapté à une petite équipe ; concurrence des écritures/installations insuffisamment maîtrisée |
| Mémoire | Vault avec recherche, provenance et portées ; hooks de session | Trois fichiers de connaissances, historique SQLite, archives de compression | Notre rappel et notre gestion des contradictions sont trop sommaires |
| Compression | Hooks avant compression et signaux issus des tokens du transcript ; moteur sous-jacent important | Seuil de caractères sur l'historique puis résumé Gemini | Fonctionnelle mais ni budget total précis ni rétention sémantique démontrée |
| Qualité | Hooks concrets et workflows ; garanties variables selon configuration | L'agent choisit ses tests et cite des jobs | Manque un contrat liant résultat annoncé, critères et version testée |
| Reprise | État SQLite, runners, daemon dans ECC2 | Actions persistées, résultats réutilisés, incertitude explicite, reprise des réponses inutilisables | Points solides chez nous, mais couverture des autres pannes incomplète |
| Portabilité | Nombreuses intégrations ; couverture fonctionnelle à vérifier par adaptateur | Adaptateur Gemini et historique spécifique | Dette de portabilité réelle, à traiter sans multiplier les couches |
| Objectif continu | Infrastructure et workflows ne prouvent pas une recherche autonome fiable | Un agent peut finir un tour et rester disponible sans relance de l'objectif | L'autonomie sur plusieurs jours reste à construire et mesurer |

## 3. Nos points forts à conserver

1. **Une seule boucle et des outils communs.** Un collecteur peut coder un script ; un sous-agent peut déléguer. Les missions sont temporaires, les capacités ne sont pas figées par métier.
2. **Des commandes réelles, découplées du contrôleur.** Le superviseur du conteneur maintient les processus et leurs journaux ; une attente n'exige pas de répéter des appels modèle. `/tmp` appartient au stockage du projet.
3. **Une durabilité explicite.** Livraison et consommation des messages utilisent des transactions. Les appels d'outils sont persistés avant exécution. Une action dont l'effet est incertain après incident n'est pas aveuglément rejouée.
4. **Une expérience centrée sur l'humain.** Les messages humains sont des entrées de travail ; les agents peuvent demander une décision. Il n'est pas nécessaire de rajouter un chef de projet externe au produit.
5. **Une architecture encore compréhensible.** SQLite pour l'état opérationnel, Markdown pour les connaissances, fichiers pour les livrables : cette séparation est raisonnable. Tout convertir en Markdown retirerait des garanties transactionnelles utiles sans améliorer automatiquement la réflexion.

Références locales : `src/the_lab/runtime.py`, `store.py`, `execution.py`, `sandbox_daemon.py`, `docs/architecture.md`.

## 4. Faiblesses concrètes et risques de blocage

### A. La fin d'une tâche n'est pas la preuve de sa réussite

Dans `runtime.py:639`, `yield_work` rattache des jobs du projet. Si tous sont terminés avec succès, le résultat est marqué `reported`, pas `verified` — distinction honnête. Mais le runtime ne vérifie pas que ces commandes testent effectivement le livrable, sa dernière version ou les critères de l'utilisateur. Un succès ancien ou sans rapport peut servir de justificatif.

À ajouter : un résultat relié à des critères, commandes, sorties et empreintes d'artefacts. Distinguer « terminé », « testé » et « accepté ». Pas besoin d'un objet expérience obligatoire : une recherche documentaire, un fichier téléchargé et un entraînement ont des preuves différentes. Un relecteur modèle seul ne remplace pas ces preuves.

### B. Le partage du workspace repose trop sur la discipline des agents

`write_file` remplace un fichier entier ; `edit_file` protège contre un texte ancien absent mais ne fournit pas de protection générale contre les écritures via terminal. Les agents partagent aussi leur environnement Python. Deux installations ou modifications incompatibles peuvent invalider le travail du voisin. Le bilan de fichiers est un diff du projet pendant l'intervalle de travail, pas une attribution exacte à l'auteur.

À ajouter : empreinte attendue pour les remplacements, visibilité de la propriété temporaire des fichiers, sérialisation des installations partagées, détection des conflits et validation après intégration. Les protections des outils de fichiers ne suffisent pas pour le shell : des branches/worktrees ou environnements isolés restent utiles pour des variantes incompatibles. Les rendre optionnels, pas obligatoires pour un téléchargement.

Limite annexe : `files.listing` s'arrête à 2 000 fichiers ; les snapshots s'appuient dessus. Le terminal peut voir davantage, mais le bilan UI n'est donc pas exhaustif pour un gros projet.

### C. Le contexte persiste, mais la continuité intellectuelle reste fragile

Dans `runtime.py:265`, le seuil de compression porte sur les caractères de l'historique JSON : par défaut 100 000. Il ne compte pas tout le contexte ajouté à l'appel. Trois documents peuvent apporter chacun 16 000 caractères, auxquels s'ajoutent équipe, résumés, questions, commandes et conversation récente.

Le salon injecté est limité à 12 messages, filtrés parmi les 100 derniers messages tous canaux. Une découverte peut disparaître de cette fenêtre sans être devenue une connaissance durable. L'archive de compression préserve les données, mais n'offre pas à elle seule un rappel ciblé exploitable par l'agent.

À ajouter : budget de contexte complet adapté au fournisseur, résumé structuré conservant objectif/contraintes/décisions/incertitudes/actions, index de recherche des connaissances et archives, références vers les preuves, gestion des faits périmés ou contredits. Tester le rappel après plusieurs compressions ; ne pas mesurer seulement l'existence d'un fichier d'archive.

ECC est ici une bonne source d'idées : [suggestion de compression tenant compte des tokens](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/scripts/hooks/suggest-compact.js), [résumé avant compression](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/scripts/hooks/pre-compact.js).

### D. Une conversation directe peut diffuser son résumé

Défaut reproduit : `finish` conserve la réponse dans `agent.summary` (`runtime.py:667`). `context` ajoute les résumés de tous les agents non fermés (`runtime.py:232`), indépendamment du canal de la réponse. Le texte d'une réponse directe peut donc être visible par le directeur ou un autre agent. Le test existant vérifie seulement l'absence du message entrant dans le contexte commun ; il ne couvre pas la réponse.

À corriger : séparer résumé public de mission et contenu de conversation directe, puis tester le cycle complet question/réponse/compression. Même sans promesse de confidentialité entre membres d'un projet, une réponse privée ne doit pas devenir accidentellement une consigne collective.

### E. La frontière entre agent et superviseur mérite d'être renforcée

Le conteneur protège le contrôleur et ses identifiants ; il a un système racine en lecture seule, des capacités retirées et des ressources limitées. Mais `execution.py:60` monte `/runtime` en lecture/écriture dans l'environnement où les agents exécutent leurs commandes. Ce répertoire contient le socket et l'état des jobs ; le superviseur et les commandes utilisent le même UID.

Conséquence de conception : les journaux et états ne sont pas des preuves indépendantes d'un code exécuté dans cet environnement. Une mauvaise commande peut aussi perturber le contrôle. Aucun exploit n'a été tenté pendant l'audit.

À renforcer : séparer les droits du superviseur, ses fichiers et son canal de contrôle des commandes de travail. Pas besoin d'un conteneur par commande. Un conteneur persistant reste compatible avec une frontière interne plus propre.

### F. Le moteur n'entretient pas encore un objectif long de façon explicite

Dans `runtime.py:365`, une réponse sans appel d'outil termine le tour et passe l'agent à `idle`. Messages et mécanismes de reprise peuvent le relancer, mais il n'existe pas de politique générale qui examine un objectif non résolu quand toute l'équipe est inactive. `next_action` enregistré n'est pas à lui seul un ordonnanceur durable.

À ajouter : objectif actif/suspendu/terminé, travaux en cours, pistes et blocages ; réveil sur résultat, réponse humaine ou échéance ; décision explicite de continuer, demander ou s'arrêter. Éviter le simple « tourne indéfiniment » qui produit du bavardage. La capacité à décider de ne pas entraîner et à invalider une hypothèse doit être évaluée.

### G. Pannes, ressources et portabilité

Les réponses Gemini inutilisables ont une reprise persistante ; le SDK dispose aussi de retries HTTP. Après épuisement de ces mécanismes, toutes les erreurs ne suivent pas une politique durable uniforme : l'exception générique de `run` marque l'agent en échec. Il faut distinguer panne transitoire, authentification, refus, erreur d'outil, manque de ressource et besoin humain, avec des transitions testées et une explication visible.

Le conteneur est actuellement configuré avec 4 Go de RAM et 2 CPU par défaut. Le code de création examiné ne câble pas de GPU ni de file de ressources d'entraînement. Une campagne SmolVLA ne doit pas être vendue comme prête pour plusieurs GPU sur cette base. Le quota disque est surveillé, pas imposé par un quota de filesystem ; logs de contrôle et historique demandent aussi une politique de rétention. SQLite n'est pas le problème immédiat ; l'absence de lease de contrôleur deviendrait un problème si plusieurs instances pilotaient le même projet.

Le format d'historique et les outils sont couplés à Gemini. Un contrat fournisseur réduit — messages, outils, erreurs, usage et compression — aiderait à changer de modèle et à attribuer les échecs au bon composant. Pas besoin d'utiliser Codex pour cela.

## 5. Performance : ce qui est établi et ce qui ne l'est pas

**Aucun résultat de cet audit ne permet d'affirmer qu'ECC est X % plus rapide, moins cher ou meilleur en code.** Une comparaison ECC + Claude avec THE LAB + Gemini confondrait modèle, moteur, outils et environnement.

Chez THE LAB, les tests réexécutés établissent des contrats de fonctionnement, pas un taux de réussite de projets autonomes. Le cas enco documente des tâches exécutées et des bugs corrigés ; son test final couvre un aller-retour sur 11 sous-cas. Il ne prouve ni une qualité de compression générale ni une autonomie de plusieurs jours. Voir `docs/enco-incident.md`.

Chez ECC, deux limites particulièrement importantes sont explicites dans le code :

- Le CLI JavaScript `eval-harness gate run` refuse l'exécution : aucun backend d'isolation OS vérifié n'est implémenté pour ce gate. Cela concerne ce composant, pas tous les tests ou toute l'exécution ECC. Source : [gate.js](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/scripts/lib/eval-harness/gate.js).
- L'évaluateur CLI ECC2 compare des mesures fournies dans un fichier, avec graines appariées et règles de promotion. Il ne lance pas lui-même un benchmark réel de modèles ; ses scores sont des assertions de l'opérateur et ses règles arithmétiques ne constituent pas une preuve de significativité. Source : [README ECC2](https://github.com/affaan-m/ECC/blob/e482e579415fde18357cafce70f177ae19fd7f03/ecc2/README.md).

Hypothèses raisonnables à mesurer : notre environnement persistant économise des réinstallations ; notre contexte partagé peut coûter cher et accumuler du bruit ; des workers parallèles peuvent accélérer les tâches indépendantes mais ralentir celles qui se disputent les fichiers. Python contre Rust n'est pas un indicateur pertinent de qualité de raisonnement, et aucun profilage ne désigne ici le langage du contrôleur comme goulot.

### Protocole de comparaison recommandé

Comparer d'abord THE LAB mono-agent et multi-agent avec le même modèle. Puis comparer un harness supporté par ECC avec et sans ECC. Une comparaison transversale ne doit être qualifiée de contrôlée que si modèle/version, permissions, ressources et critères sont réellement comparables ; sinon présenter séparément les configurations.

Tâches réelles, répétées depuis un état propre :

1. Projet vide, téléchargement réel, dépendances, petite application et test d'acceptation externe.
2. Trois missions parallèles avec échange d'une information indispensable et un conflit de dépendances.
3. Commande en cours lors d'un redémarrage du contrôleur, puis reprise sans doublon.
4. Installation réellement erronée, diagnostic et correction ; réponse fournisseur inutilisable traitée séparément comme test de protocole, pas comme score d'intelligence.
5. Décision humaine intervenant pendant le travail ; vérification qu'elle est conservée après compression.
6. Investigation de plusieurs cycles où une piste doit être abandonnée à partir d'une preuve.

Mesurer : réussite vérifiée par un évaluateur extérieur au plan de l'agent, temps jusqu'au résultat accepté, coût par réussite, interventions humaines, actions répétées, conflits, rappel des décisions, reprises réussies. Publier chaque essai, échecs inclus ; plusieurs répétitions par cas pour commencer, sans transformer un petit échantillon en classement statistique définitif. Étendre ensuite de quelques heures à une campagne de 72 heures.

## 6. Feuille de route proposée

| Priorité | Livrable | Critère de réussite |
|---|---|---|
| P0 | Résultats liés aux critères et artefacts testés | Une modification postérieure invalide le statut testé ; un job sans rapport ne suffit pas |
| P0 | Séparation des résumés directs/publics | Une réponse directe n'entre pas dans le contexte collectif sans partage explicite |
| P0 | Coordination des fichiers et installations | Deux agents ne perdent pas silencieusement leurs modifications ; conflit remonté ou variante isolée |
| P0 avant autonomie prolongée | Frontière de contrôle de la sandbox | Une commande de projet ne peut pas réécrire l'état qui atteste son exécution |
| P1 | Contexte complet budgété et rappel des preuves | Objectif, contraintes et décisions retrouvés après plusieurs compressions |
| P1 | Cycle de vie d'objectif et reprise uniforme | Une tâche en attente reprend à l'événement attendu ; aucune boucle vide de félicitations |
| P1 | Banc de scénarios réels | Taux de réussite et interventions mesurés avant/après chaque changement |
| P2 selon les projets | Fournisseurs, GPU et variantes isolées | Changement de modèle sans perdre le projet ; ressources d'entraînement déclarées et supervisées |

Les deux premiers niveaux constituent une consolidation ciblée, pas une reconstruction du produit. La séparation du superviseur peut demander davantage de travail d'exécution ; elle doit être conçue explicitement plutôt que masquée par une nouvelle instruction au modèle.

## 7. Ce qu'il ne faut pas copier

- Tout le catalogue de skills et de rôles : charger uniquement une procédure pertinente à la tâche.
- Un débat permanent de tous les agents : privilégier les échanges apportant une question, un désaccord, une découverte ou une décision.
- Une messagerie distribuée : notre boîte de réception SQLite convient à un contrôleur local.
- Des worktrees obligatoires : utiles pour des changements incompatibles, excessifs pour chaque sous-tâche.
- Une mémoire vectorielle ou MLflow par défaut : provenance, recherche simple et preuves liées passent avant.
- Une chaîne de réflexion privée dans le salon : afficher intentions publiques, hypothèses, résultats de tests et raisons des décisions suffit à rendre le travail discutable et contrôlable.
- Une promesse d'auto-amélioration parce qu'un dossier s'appelle `eval` ou `learning` : vérifier ce qui s'exécute et ce qui est mesuré.

## Décision recommandée

Continuer THE LAB, avec moins de nouvelles fonctionnalités visibles à court terme et davantage de garanties vérifiées. ECC est une référence utile pour le rappel, les contrôles de qualité, la gestion des workers et la traçabilité ; ce n'est ni un remplacement immédiat ni une preuve qu'il suffit d'ajouter des prompts pour obtenir un laboratoire autonome.

La valeur à démontrer est précise : l'humain intervient naturellement ; l'équipe conserve ses découvertes ; un résultat accepté est relié à ses preuves ; le projet reprend sans perdre ses décisions. Sans ces garanties, augmenter le nombre d'agents et la durée fera surtout grandir les conflits et les oublis. Avec elles, l'architecture actuelle peut évoluer sans nouvelle refonte générale.
