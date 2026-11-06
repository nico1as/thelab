# THELAB face aux harnesses open source

**Rationale d’architecture, comparaison et feuille de route — 20 octobre 2026**

## 1. Position proposée

**Continuer THELAB a du sens pour construire un espace de travail durable où un humain et des agents collaborent. Sa supériorité comme moteur de codage ou de recherche n’est pas démontrée.**

Le produit visé est une équipe que l’on peut comprendre, rejoindre, orienter et retrouver plusieurs jours plus tard. Son intérêt vient de l’association du salon, des conversations directes, des missions, des fichiers, de la mémoire et des preuves de travail. Un meilleur compteur de tokens ou une nouvelle classe d’agent ne suffiraient pas à créer cette valeur.

Il faut cependant abandonner une opposition trop simple entre « les autres font du code » et « THELAB fait de la recherche persistante ». Les concurrents savent aussi conserver des sessions, déléguer et utiliser des outils variés. **DeepSeek Harness documente même des équipes expérimentales avec messages entre pairs et tâches partagées.** Notre positionnement est pertinent, mais ni les primitives ni leur assemblage général ne sont exclusifs. [DeepSeek Agent Teams](https://raw.githubusercontent.com/deepseek-ai/deepseek-harness/master/docs/subsystems/agent-team.md)

La stratégie recommandée est donc :

1. Conserver l’expérience collaborative et la liberté des agents.
2. Rendre mesurables la qualité du travail, la continuité et le coût de coordination.
3. Renforcer les outils de codage, la gestion du contexte et la lisibilité des causes d’attente.
4. Réutiliser des composants éprouvés lorsqu’ils simplifient réellement le système.
5. Décider d’un éventuel remplacement du moteur seulement après une comparaison contrôlée.

## 2. Périmètre et niveau de preuve

Ce rapport s’appuie sur la **copie de travail actuelle de `the-lab-io`**, y compris ses modifications non commitées, et sur les sources officielles consultées à la date ci-dessus. Le commit de base local est `409ac2d` ; il ne représente pas à lui seul l’état analysé.

Pour THELAB, j’ai examiné notamment la boucle, les outils, le stockage, la mémoire, la sandbox, les adaptateurs modèle et l’interface. Pour les projets externes, il s’agit d’une revue documentaire de leurs dépôts et documentations officielles, pas d’un audit exhaustif de leur code ni d’un essai de leurs dernières versions. Les pages distantes et branches citées restent évolutives.

Les termes employés sont volontairement distincts :

- **Présent** : mécanisme identifiable dans notre code.
- **Partiel** : mécanisme existant, avec une portée limitée.
- **À valider** : propriété souhaitée qui ne découle pas de la seule présence du code.
- **Proposé** : fonctionnalité à construire ; elle n’a pas été implémentée pour ce rapport.

Aucun benchmark comparatif ni appel modèle payant n’a été lancé ici. Les tests existants prouvent des comportements techniques ; ils ne prouvent pas que les agents trouvent de meilleurs algorithmes. Les constats anciens du [rapport ECC](ecc-comparison-2026-09-25.md), notamment sur la mémoire et le contexte, ne doivent pas être repris comme description de la version actuelle.

## 3. Ce que l’on compare réellement

| Couche | Question | Exemples |
|---|---|---|
| Modèle | Comprend-il le problème et choisit-il de bonnes actions ? | Gemini, Qwen, modèles OpenAI ou DeepSeek |
| Harness | Peut-il agir, recevoir les résultats, récupérer d’une erreur et continuer ? | Boucle d’outils, terminal, contexte, annulation, délégation |
| Produit collaboratif | L’humain peut-il travailler avec l’équipe et conserver le projet ? | Salon, échanges directs, fichiers, décisions, mémoire, contrôle |
| Évaluation | Le résultat est-il correct, utile et reproductible ? | Tests indépendants, preuves, coût total, reprise |

THELAB construit aujourd’hui une partie de chacune de ces couches, sauf le modèle lui-même. Cela explique à la fois sa souplesse et son coût de maintenance.

Il faut également distinguer **Codex CLI / App Server open source**, les modèles utilisés, et les services hébergés. La documentation officielle identifie les composants ouverts ; l’extension IDE et Codex Cloud ne sont pas ouverts. Récupérer un harness ne récupère donc pas automatiquement toute l’expérience hébergée ni les capacités du modèle. [Composants open source de Codex](https://learn.chatgpt.com/docs/open-source)

## 4. État réel de THELAB

| Capacité | État | Preuve locale et limite |
|---|---|---|
| Boucle générale code → exécution → résultat → correction | Présent | `Runtime.run`, outils fichiers et commandes. La qualité du choix des actions dépend toujours du modèle. |
| Agents généralistes, délégation récursive | Présent | Même boucle et outils ; lien parent/enfant ; quota commun. Aucun rôle métier n’interdit de coder. |
| Salon, mentions, conversations directes | Présent | Canaux et destinataires explicites ; messages et livraisons persistés. Les échanges directs entre agents sont consultables par l’humain. |
| Intervention humaine | Présent | Questions bloquantes ou non, décisions, messages, pause/reprise, contrôles d’agents. |
| Sommeil, réveil et archivage | Présent | Sommeil distinct de l’attente ; réveil explicite humain/parent ; descendants conservés. |
| Sandbox durable | Présent | Un conteneur par projet ; workspace monté ; commandes supervisées avec sortie, entrée, arrêt et reprise de suivi. |
| Mémoire commune et individuelle | Présent | Markdown libre, messages SQLite, recherche FTS5, archives de contexte ; carnets personnels dans le workspace partagé. |
| Compactage | Présent, qualité à valider | Pression en tokens, conservation du dernier tour complet, archive originale, contrôle du gain après résumé. |
| Validation des livrables | Partiel | Reçus `check/check_paths`, code de sortie, empreintes et détection de péremption. Un test déclaré n’établit pas sa pertinence. |
| Coordination des ressources | Présent, coopératif | Annonces de chemins, publication, jobs liés, verrou optionnel pour installations. Pas de verrou global des fichiers. |
| Modèles et niveau de réflexion | Partiel | Gemini et endpoint local compatible chat-completions ; réglage partagé par le contrôleur, pas un modèle différent librement choisi par chaque agent. |
| Explorateur et édition | Présent | Arborescence, attributions connues, onglets Ace, syntaxe, Markdown, conflits de sauvegarde. Cela n’est pas un LSP. |
| Recherche et navigation | Partiel | Recherche web ancrée côté Gemini, shell et lecture de documents. Pas de navigateur pilotable intégré comme outil dédié dans le contrat examiné. |
| Recherche autonome sur plusieurs jours | À valider | La persistance et les attentes existent. La continuité scientifique et l’achèvement de la mission ne sont pas garantis. |

Sources locales : [runtime](../src/the_lab/runtime.py), [outils et Gemini](../src/the_lab/model.py), [communication](../src/the_lab/communication.py), [canaux](../src/the_lab/channels.py), [stockage](../src/the_lab/store.py), [mémoire](../src/the_lab/memory.py), [contexte](../src/the_lab/context_window.py), [exécution](../src/the_lab/execution.py), [superviseur](../src/the_lab/sandbox_daemon.py), [preuves](../src/the_lab/evidence.py), [ressources](../src/the_lab/resources.py), [modèle local](../src/the_lab/local_model.py), [éditeur](../src/the_lab/static/editor.js).

### Deux forces techniques à ne pas perdre

**La durabilité ne se limite pas à enregistrer le chat.** THELAB persiste les appels à effectuer, réutilise leurs résultats connus et signale les effets incertains après interruption. Le superviseur identifie les commandes pour éviter de relancer aveuglément un travail déjà lancé. Cela ne garantit pas une exécution « exactement une fois » pour n’importe quel effet externe. [Implémentation](../src/the_lab/runtime.py)

**La mémoire possède des sources retrouvables.** Une note, un message et un résumé de contexte ne sont pas traités comme la même chose. Les archives restent consultables ; le dernier résultat technique n’est pas supprimé simplement pour atteindre une taille cible. Cette discipline est plus importante qu’une taxonomie sophistiquée de croyances. [Mémoire](memory.md), [compactage](../src/the_lab/context_window.py)

## 5. Comparaison des approches

### Tableau comparatif des fonctionnalités

**Lecture :** **Oui** = mécanisme présent dans THELAB ou explicitement documenté chez le concurrent ; **Partiel** = une partie du besoin est couverte ; **Exp.** = fonction expérimentale ; **Absent** = absence constatée dans le périmètre examiné ; **NV** = non vérifié dans les sources consultées, **pas une absence**.

Cette matrice compare des mécanismes, pas leur qualité ni leur activation par défaut. Une option dépendant d’un backend, d’un modèle ou du client reste conditionnelle. Pour Codex, le périmètre est **CLI / App Server**, sans attribuer les fonctions de ChatGPT Work ou de Codex Cloud au dépôt ouvert. Pour OpenHands, le périmètre est le **Software Agent SDK**, pas toute son offre hébergée.

#### Collaboration et intervention humaine

| Fonctionnalité | THELAB | Codex CLI / App Server | DeepSeek Harness | Hermes | OpenCode | OpenHands SDK |
|---|---|---|---|---|---|---|
| Délégation à des sous-agents | **Oui** | **Oui** | **Oui** | **Oui** — `delegate_task` | **Oui** | **Oui** — multi-agent documenté |
| Délégation récursive enfant → petit-enfant | **Oui** | **NV** — profondeur non vérifiée ici | **Oui** — profondeur gérée par backend | **NV** | **NV** | **NV** |
| Salon commun humain + équipe, avec conversations directes distinctes | **Oui** — expérience centrale | **Partiel** — threads et pilotage ; salon équivalent NV | **Partiel / Exp.** — équipe et messages ; expérience équivalente NV | **NV** — canaux externes ≠ salon d’équipe | **Partiel** — sessions et mentions ; salon équivalent NV | **NV** — interface à construire autour du SDK |
| Messages directs entre agents pairs | **Oui** — canaux dédiés | **NV** — suivi des enfants documenté, pairs non vérifiés | **Exp.** — Agent Teams | **NV** | **NV** | **NV** |
| Adresser un agent nommé depuis l’interface | **Oui** — `@agent` et chat direct | **Partiel** — threads, commandes ; dépend du client | **Exp.** — adressage des coéquipiers | **NV** | **Oui** — mentions de sous-agents | **NV** — interface opérateur à fournir |
| Faire évoluer le travail en cours par un message humain | **Oui** — réception aux points de travail | **Oui** — `turn/steer` | **Oui** — inbox et steering | **Oui** — interruptions documentées dans la boucle | **NV** — sémantique en cours de tour non examinée | **NV** |
| Question structurée à l’humain | **Oui** — bloquante ou non | **Oui** — `requestUserInput` | **NV** — ne pas confondre avec approbations d’outils | **Oui** — `clarify` | **Oui** — outil `question` | **Partiel** — confirmation d’actions ; questions générales NV |
| Sommeil durable, sans réveil ambiant, puis réveil ciblé | **Oui** | **NV** — archivage/reprise ≠ même contrat | **Partiel** — reprise de sessions inactives ; sommeil équivalent NV | **NV** | **NV** | **NV** |
| État partagé des tâches et dépendances | **Partiel** — missions, attentes, discussions ; pas de DAG obligatoire | **NV** — tableau partagé équivalent non vérifié | **Exp.** — tâches, propriétaires, dépendances | **Partiel** — `todo` ; tableau interagents NV | **NV** | **Partiel** — Task Tool Set ; partage exact NV |

Sources pour ces cellules : [Codex sous-agents](https://learn.chatgpt.com/docs/agent-configuration/subagents), [Codex App Server](https://learn.chatgpt.com/docs/app-server), [DSH sous-agents](https://raw.githubusercontent.com/deepseek-ai/deepseek-harness/master/docs/subsystems/subagent.md), [DSH Agent Teams](https://raw.githubusercontent.com/deepseek-ai/deepseek-harness/master/docs/subsystems/agent-team.md), [outils Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/tools), [boucle Hermes / MoA](https://hermes-agent.nousresearch.com/docs/user-guide/features/mixture-of-agents), [agents OpenCode](https://opencode.ai/docs/agents/), [OpenHands SDK](https://docs.openhands.dev/sdk), [confirmation d’actions OpenHands](https://docs.openhands.dev/sdk/guides/security), [tâches OpenHands](https://docs.openhands.dev/sdk/guides/task-tool-set).

#### Mémoire, contexte et modèles

| Fonctionnalité | THELAB | Codex CLI / App Server | DeepSeek Harness | Hermes | OpenCode | OpenHands SDK |
|---|---|---|---|---|---|---|
| Historique de session persistant | **Oui** — SQLite et archives | **Oui** — threads persistés | **Oui** — journal de session | **Oui** — SQLite / FTS5 | **Oui** — sessions ; reprise selon le client | **Oui** — persistance documentée |
| Mémoire commune + carnets individuels éditables | **Oui** — Markdown libre | **NV** — organisation équivalente non vérifiée | **NV** — journal d’équipe ≠ bibliothèque de connaissances | **Partiel** — mémoire par profil ; partage via fournisseur externe | **NV** | **Partiel** — mémoire persistante ; organisation équivalente NV |
| Recherche dans les échanges anciens | **Oui** — FTS5, sources paginées | **Partiel** — lecture de threads ; recherche transversale équivalente NV | **Partiel** — journal/transcripts ; recherche équivalente NV | **Oui** — `session_search` | **NV** | **NV** |
| Compactage du contexte | **Oui** — résumé et contrôle de capacité | **Oui** — compaction de thread | **NV** — politique précise non examinée | **Oui** — moteur de compression | **Oui** — auto-compaction configurable | **Oui** — Context Condenser |
| Procédures / skills chargeables à la demande | **Partiel** — notes de procédures ; pas de catalogue dédié | **Oui** — skills | **NV** — plugins ≠ nécessairement skills | **Oui** — découverte et chargement progressifs | **Oui** — outil `skill` | **Oui** — Agent Skills & Context |
| Choix d’un modèle différent par agent | **Absent** — réglage global du contrôleur | **Oui** — paramètres de sous-agent | **Oui** — options selon backend | **NV** — MoA ne prouve pas ce contrat de délégation | **Oui** — configuration par agent | **NV** — configuration exacte par enfant non examinée |
| Génération locale sans API cloud | **Oui** — serveur local compatible ; outils réseau séparés | **NV** — compatibilité locale non évaluée ici | **NV** — adaptateur local précis non évalué | **NV** — installation locale précise non évaluée | **Oui** — fournisseurs locaux documentés | **Partiel** — modèles ouverts supportés ; déploiement local à configurer |

Sources complémentaires : [mémoire THELAB](memory.md), [API et configuration THELAB](../src/the_lab/api.py), [mémoire Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/memory), [compression Hermes](https://hermes-agent.nousresearch.com/docs/developer-guide/context-compression-and-caching), [skills Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills), [configuration OpenCode](https://opencode.ai/docs/config/), [fournisseurs OpenCode](https://opencode.ai/docs/providers/), [Context Condenser OpenHands](https://docs.openhands.dev/sdk/guides/context-condenser), [persistance OpenHands](https://docs.openhands.dev/sdk/guides/convo-persistence). Les autres cellules reprennent les sources produit du tableau précédent et de l’analyse ci-dessous.

#### Exécution, vérification et extensibilité

| Fonctionnalité | THELAB | Codex CLI / App Server | DeepSeek Harness | Hermes | OpenCode | OpenHands SDK |
|---|---|---|---|---|---|---|
| Lire/éditer du code et exécuter des commandes | **Oui** | **Oui** | **Oui** | **Oui** | **Oui** | **Oui** |
| Boucle de correction à partir des résultats d’outils | **Oui** | **Oui** | **Oui** | **Oui** | **Oui** | **Oui** |
| Exécution isolée / sandbox configurable | **Oui** — conteneur de projet | **Oui** — politiques de sandbox | **Oui** — backend sandbox ; preview | **Oui** — Docker ou autres backends | **NV** — permissions seules ≠ isolation | **Oui** — workspaces distants / Docker |
| Conteneur persistant partagé, sans recréation à chaque commande | **Oui** — par projet | **NV** — ce mode précis n’est pas établi | **NV** — dépend du backend | **Oui** — backend Docker, durée de vie configurée | **NV** | **NV** — cycle de vie précis non examiné |
| Coordination des écritures et ressources communes | **Oui** — annonces, révisions, verrou d’installation optionnel | **NV** — mécanisme équivalent non vérifié | **Exp.** — périmètres d’écriture indicatifs | **NV** | **NV** | **NV** |
| Preuve de test liée aux empreintes des fichiers déclarés | **Oui** — reçus avec péremption ; couverture non prouvée | **NV** — logs de test ≠ ce reçu précis | **NV** | **NV** | **NV** | **NV** — traces ≠ ce reçu précis |
| Diagnostics LSP intégrés | **Absent** — CLI possible | **NV** | **Oui** — intégration citée dans l’architecture | **Oui** — fonction documentée | **Oui** — optionnels, désactivés par défaut | **NV** |
| Navigateur pilotable comme outil dédié | **Absent** — scripts possibles | **NV** — ne pas importer les fonctions du produit hébergé | **NV** | **Oui** | **NV** | **Oui** |
| Diffusion progressive du texte public du modèle | **Absent** — SSE d’activité uniquement | **Oui** — événements delta | **Oui** — assistant stream | **NV** — surface exacte non examinée | **NV** — surface exacte non examinée | **NV** — surface exacte non examinée |
| Extension par plugins ou outils externes | **Partiel** — ajout dans le code ; pas de registre de plugins | **Oui** — skills / intégrations App Server | **Oui** — architecture en plugins | **Oui** — plugins et MCP | **Oui** — configuration et MCP | **Oui** — outils personnalisés, plugins, MCP |
| Recherche autonome fiable sur plusieurs jours | **À valider** | **À valider** | **À valider** | **À valider** | **À valider** | **À valider** |

Sources complémentaires : [exécution THELAB](../src/the_lab/execution.py), [preuves THELAB](../src/the_lab/evidence.py), [sandbox Codex](https://learn.chatgpt.com/docs/sandboxing), [architecture DSH](https://raw.githubusercontent.com/deepseek-ai/deepseek-harness/master/docs/architecture.md), [outils et backends Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/tools), [LSP Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/lsp), [LSP OpenCode](https://opencode.ai/docs/lsp/), [configuration OpenCode](https://opencode.ai/docs/config/), [outils OpenHands](https://docs.openhands.dev/sdk).

**Comment interpréter les écarts :** THELAB possède déjà les principaux mécanismes de collaboration et d’exécution. Les manques constatés concernent notamment le choix de modèle par agent, le streaming public, un catalogue de procédures, les diagnostics intégrés et la navigation Web outillée. Les cellules **NV** chez les concurrents ne constituent pas des avantages démontrés de THELAB. La ligne « recherche autonome fiable » exige, pour tous, une évaluation sur nos missions réelles ; elle ne peut pas être cochée à partir d’un README.

### Codex : référence pour une interface d’exécution et de contrôle

Codex documente la création de sous-agents, les instructions de suivi, l’attente et la fermeture de leurs threads. Ce n’est donc pas seulement une conversation avec un agent solitaire. Les contrôles visibles varient selon le client ; il faut éviter d’attribuer au seul CLI toutes les fonctions de ChatGPT Work. [Sous-agents](https://learn.chatgpt.com/docs/agent-configuration/subagents)

L’App Server propose un protocole bidirectionnel, des événements de tours et des demandes d’approbation. C’est une référence utile pour séparer moteur et interface. Sa documentation marque toutefois l’App Server et le transport WebSocket comme expérimentaux et non pris en charge pour la production : « officiel » ne signifie pas que toute surface d’intégration est stable. [App Server](https://learn.chatgpt.com/docs/app-server)

**Intérêt pour THELAB :** étudier les frontières d’exécution, les interruptions et la présentation des actions. **Compromis d’une adoption :** adapter la messagerie, les identités et les états de THELAB à un autre cycle de vie ; un moteur ajouté sans remplacer le nôtre peut créer deux autorités concurrentes.

**Usage où je privilégierais Codex :** une tâche de développement délimitée dans un dépôt, lorsque son environnement et ses modèles conviennent. **Usage où THELAB mérite l’investissement :** un projet évolutif dont l’humain veut piloter directement les échanges et retrouver l’équipe, ses documents et ses décisions. C’est un choix de produit ; aucun gain de score n’est établi par cette distinction.

### DeepSeek Harness : le recouvrement architectural le plus important

DeepSeek Harness, ou `dsh`, est bien un projet distinct des modèles DeepSeek. Son architecture Cordis rend remplaçables les composants, jusqu’à la boucle, les outils et la persistance. Elle distingue événements durables, activité en cours et points d’extension ; le contexte modèle se reconstruit à partir du journal. [Architecture](https://raw.githubusercontent.com/deepseek-ai/deepseek-harness/master/docs/architecture.md)

Les sous-agents disposent de sessions continuables et de règles explicites de reprise, annulation et restitution. Le domaine expérimental Agent Teams ajoute messages entre pairs, équipe persistée et tâches avec dépendances ; les périmètres d’écriture sont indicatifs, pas des verrous. **Il couvre donc plusieurs idées centrales de THELAB.** [Sous-agents](https://raw.githubusercontent.com/deepseek-ai/deepseek-harness/master/docs/subsystems/subagent.md), [équipes](https://raw.githubusercontent.com/deepseek-ai/deepseek-harness/master/docs/subsystems/agent-team.md)

**Force pour notre comparaison :** interfaces d’extension et journal reconstructible. **Coût probable pour notre cas — appréciation architecturale :** la composition de nombreux plugins peut rendre le diagnostic et la configuration plus difficiles qu’un noyau local resserré.

Le dépôt se déclare en developer preview ; sa notice précise qu’il n’a pas subi d’audit de sécurité et ne doit pas être considéré comme prêt pour la production. C’est une limite déclarée, pas un défaut que nous aurions démontré par test. [Statut et sécurité](https://raw.githubusercontent.com/deepseek-ai/deepseek-harness/master/SAFETY.md)

**Usage conseillé :** référence prioritaire si l’objectif devient une plateforme de harness extensible. Pour THELAB aujourd’hui, retenir ses contrats de cycle de vie et de traçabilité est plus justifié que recopier son architecture entière.

### Hermes : référence pour les procédures réutilisables et la continuité personnelle

Hermes combine mémoire persistante, recherche de sessions, outils et automatisations. Son architecture distingue notamment construction du prompt, adaptation fournisseur, exécution des outils et stockage SQLite/FTS5. [Dépôt](https://github.com/NousResearch/hermes-agent), [architecture](https://hermes-agent.nousresearch.com/docs/developer-guide/architecture)

Son mécanisme de skills transforme des méthodes en documents chargeables à la demande. Cela correspond à une mémoire procédurale exploitable, plutôt qu’à l’injection de toutes les notes à chaque appel. [Skills](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills)

Une différence importante : sa mémoire de base est cadrée par profil, avec des fichiers bornés injectés au démarrage de session. La documentation déconseille deux processus partageant le même home et renvoie vers des profils séparés ou un fournisseur de mémoire externe pour ce cas. THELAB part au contraire d’un projet et de collaborateurs partageant explicitement son espace. [Mémoire Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/memory)

Hermes propose aussi un mode Mixture of Agents : des modèles conseillent un agrégateur qui agit. Ce mécanisme particulier ne doit pas être confondu avec une équipe persistante de pairs discutant dans un salon ; cela ne signifie pas que Hermes se limite à ce mode. [Mixture of Agents](https://hermes-agent.nousresearch.com/docs/user-guide/features/mixture-of-agents)

**Usage conseillé :** assistant personnel durable, procédures fréquentes et automatisations. **À reprendre :** découverte progressive des méthodes et capitalisation après résolution. **À éviter :** promouvoir automatiquement une solution circonstancielle en règle universelle. « Apprendre une skill » ne signifie pas réentraîner les poids du modèle ni prouver une amélioration générale.

### OpenCode : référence pour l’ergonomie de développement et la configuration

OpenCode documente des agents principaux et des sous-agents, les mentions, la navigation entre sessions et des paramètres de modèle par agent. Cela donne un point de comparaison concret avec notre sélection globale de modèle. [Agents](https://opencode.ai/docs/agents/)

Il propose également des diagnostics LSP, mais la documentation actuelle les indique désactivés par défaut et rappelle leurs coûts de mémoire, de synchronisation et de latence. Elle recommande aussi les outils CLI de lint et de vérification de types lorsque ceux-ci suffisent. **Ajouter un LSP partout ne serait donc pas automatiquement un progrès.** [LSP](https://opencode.ai/docs/lsp/)

**Usage conseillé :** développement quotidien avec configuration d’agents et de modèles. **À reprendre :** diagnostics faciles à obtenir et à relier au fichier concerné. Pour THELAB, la priorité serait une boucle « modifier → vérifier → lire le diagnostic → corriger » fiable ; le choix CLI ou LSP vient ensuite.

### OpenHands : référence pour une base d’exécution logicielle réutilisable

OpenHands expose un SDK Python et des API REST, des outils de terminal, d’édition et de navigation, ainsi qu’un serveur d’agents pouvant s’exécuter dans des environnements conteneurisés. Sa documentation le positionne explicitement sur l’ingénierie logicielle. [SDK](https://docs.openhands.dev/sdk)

Le SDK documente séparément la réduction du contexte et l’observabilité, avec des traces d’appels modèle, d’outils et de conversations exportables via OpenTelemetry. Ces mécanismes sont utiles comme références ; ils n’exigent pas que THELAB réintroduise MLflow. [Context Condenser](https://docs.openhands.dev/sdk/guides/context-condenser), [observabilité](https://docs.openhands.dev/sdk/guides/observability)

**Usage conseillé :** construire un produit de développement sur un moteur existant ou évaluer des agents logiciels. **Compromis pour nous :** intégrer ce SDK implique de décider qui possède la session, les jobs, le contexte et la reprise. Le risque serait de conserver toutes nos couches et d’ajouter les siennes.

### Synthèse des choix d’usage

Ce tableau exprime une recommandation d’usage, pas un classement de performances.

| Besoin principal | Point de départ à considérer | Ce que THELAB doit justifier |
|---|---|---|
| Faire une modification logicielle bien délimitée | Codex ou OpenCode | Moins d’effort humain ou meilleure continuité sur ce cas précis |
| Construire un harness très extensible | DeepSeek Harness | Pourquoi un noyau spécifique reste moins coûteux à maintenir |
| Assistant personnel et méthodes récurrentes | Hermes | L’utilité d’une équipe de projet plutôt qu’un assistant centré sur un profil |
| Réutiliser un moteur Python de développement | OpenHands SDK | Le coût et le bénéfice réels de notre propre exécution |
| Recherche collective avec interventions humaines | THELAB est un candidat cohérent | Qualité des résultats, reprise et coordination mesurées |
| Fonctionnement sans API cloud | Modèle local + harness compatible | Qualité et latence sur le matériel réel ; pas seulement compatibilité protocolaire |

## 6. Forces, faiblesses et compromis de THELAB

### Forces à conserver

- **L’humain est un participant opérationnel.** Il peut parler à une personne de l’équipe, répondre à une question, corriger une direction et modifier un fichier.
- **La spécialisation reste une mission.** Un collecteur peut écrire un script ; un enfant peut déléguer. Il n’est pas nécessaire de figer des métiers dans le code.
- **Le projet survit aux tours de conversation.** Documents, livraisons, jobs et archives sont conservés indépendamment d’une réponse finale.
- **Le workspace commun facilite la coopération.** Réutilisation des données et des environnements ; pas de synchronisation systématique entre conteneurs.
- **La vérification peut être reliée à une version.** Les reçus de tests constituent une base utile pour distinguer résultat observé et déclaration.
- **L’application reste déployable localement avec peu de services.** SQLite et fichiers ne nécessitent pas, à ce stade, de serveur de messagerie ni de base vectorielle.

### Faiblesses concrètes observées dans le code

| Point | Constat | Conséquence / nuance |
|---|---|---|
| Concentration du moteur | `runtime.py` compte environ 2 250 lignes et gère communication, contexte, outils, quotas, reprise et supervision | Risque de régressions croisées. La longueur seule ne prouve pas une mauvaise architecture. |
| Réponses modèle non diffusées progressivement | Gemini utilise `generate_content` ; le client local demande `stream: false` | Les événements SSE de l’IHM ne donnent pas le texte avant la réponse complète du modèle. Cela peut produire une impression de silence. |
| Paramétrage fournisseur global | Le contrôleur partage son adaptateur et ses réglages | Impossible actuellement de composer simplement une équipe hétérogène modèle par modèle. |
| Historique encore lié à Gemini | Formats `parts`, rôles et signatures fournisseur, conversion vers le client local | Une abstraction commune existe en partie ; la neutralité complète n’est pas acquise. |
| Surveillance disque | `monitor()` parcourt récursivement workspace et répertoire de contrôle tous les dix cycles environ | Risque de coût élevé avec beaucoup de petits fichiers. Ce constat statique ne prouve pas une cause de lenteur dans une session donnée. |
| Sandbox commune | Les agents partagent fichiers et environnement | Une modification peut invalider le travail d’un autre ; les annonces ne bloquent pas une écriture shell. |
| Arrêt de tour | Une réponse sans outil finit le tour ; `yield_work` s’arrête explicitement | Le système n’établit pas sémantiquement que l’objectif est terminé. La discipline du directeur reste nécessaire. |
| Contexte saturé | Si la réduction sûre échoue, l’agent demande une intervention | Préserve les données, mais peut immobiliser une mission ; augmenter une valeur dans l’IHM ne crée pas de capacité réelle chez le fournisseur. |
| Outillage documentaire et navigateur | Les agents peuvent bricoler des commandes, mais n’ont pas une surface dédiée complète | Risque de dépenser des tours sur extraction, navigation et installation plutôt que sur le problème. |

Sources : [runtime](../src/the_lab/runtime.py), [Gemini](../src/the_lab/model.py), [local](../src/the_lab/local_model.py), [configuration API](../src/the_lab/api.py).

### Les compromis qu’il faut assumer

**Écriture partagée.** Garder la coopération sur les mêmes fichiers est raisonnable. Un protocole de relecture et de patch sur une révision connue réduit les erreurs sans imposer un worktree à chaque agent. Le contrôle de révision existe déjà pour le remplacement complet par `write_file`, et l’éditeur humain protège sa sauvegarde. Les commandes arbitraires restent hors de cette garantie. [Contrat d’outils](../src/the_lab/model.py)

**Mémoire libre.** Du Markdown libre convient à l’émergence d’idées. En revanche, l’identité d’un message, sa date, son canal et l’état d’une livraison doivent rester explicites. Structurer le transport ne revient pas à structurer la pensée.

**Sécurité et confidentialité.** Les conversations directes sont filtrées par destinataire dans l’API et le contexte. Les carnets présents sur le disque partagé ne sont pas secrets vis-à-vis des autres agents. La sandbox protège une frontière d’exécution, pas des collaborateurs mutuellement hostiles. L’API actuelle vise un opérateur local, avec contrôles d’hôte et d’origine ; ce n’est pas une plateforme multi-utilisateur distante. [Canaux](../src/the_lab/channels.py), [API](../src/the_lab/api.py), [sandbox](../src/the_lab/execution.py)

**Communication.** Voir des agents parler n’établit pas qu’ils coopèrent utilement. Les bons indicateurs sont les découvertes réutilisées, les doublons évités, les décisions modifiées à bon escient et les dépendances résolues. Une équipe silencieuse peut travailler efficacement ; une équipe bavarde peut répéter les mêmes hypothèses.

## 7. Performance : ce que l’on peut et ne peut pas affirmer

On ne peut pas conclure « THELAB est moins bon que Codex » ou « Qwen est inutilisable » à partir de deux sessions avec modèles, contextes, données et environnements différents. Le contraste vécu est un signal utile, pas une expérience contrôlée. La [rétrospective locale](harness-evidence-and-local.md) signalait déjà les limites de la comparaison du challenge.

Deux comparaisons différentes sont nécessaires :

| Évaluation | Conditions | Question |
|---|---|---|
| **Produit complet** | Même tâche, mêmes données, budget et temps plafonnés ; configuration native annoncée pour chaque produit | Quel système aide le mieux l’utilisateur dans ses conditions réelles ? |
| **Effet du harness** | Même modèle/version quand les deux le permettent, outils et environnement comparables | Quelles différences viennent du contexte, des outils, de la reprise ou de la coordination ? |

Si un même modèle n’est pas réellement compatible avec les deux harnesses, on garde la comparaison de produits et on renonce à attribuer causalement l’écart au seul harness.

Mesures proposées : réussite vérifiée, temps jusqu’au premier livrable correct, coût total incluant retries et résumés, interventions humaines, commandes répétées sans nouvelle preuve, attente évitable, récupération après panne, fidélité après compactage. Pour le local, publier aussi matériel et durée ; « zéro facture API » n’est pas « zéro coût ».

**Point important pour la qualité :** séparer l’évaluateur du code produit. Un agent qui écrit sa solution et des tests insuffisants peut déclarer une réussite parfaitement cohérente avec ses propres erreurs. Les reçus d’exécution ne détectent pas ce biais à eux seuls.

## 8. Évolutions recommandées, dans l’ordre

Les priorités suivantes sont des propositions. Elles complètent les mécanismes existants ; elles ne supposent ni MCP, ni MLflow, ni refonte complète.

| Priorité | Évolution | Bénéfice recherché | Critère de validation |
|---|---|---|---|
| **P0** | Petit banc d’évaluation reproductible du harness | Décider sur des résultats plutôt que sur l’impression d’activité | Même tâche répétée, résultat vérifié extérieurement, coût et incidents exportés |
| **P0** | Vue causale du travail | Comprendre pourquoi un agent agit ou attend | Depuis une action, retrouver demande, auteur, job, résultat et destinataire ; signaler toute référence inconnue |
| **P0** | Diagnostics de code et restitution des tests | Réduire les boucles de débogage élémentaire | Erreur exploitable avec chemin/ligne, commande exacte et preuve associée à la version concernée |
| **P0** | Mise à l’épreuve de la reprise et de la mémoire | Rendre crédible le travail long | Interruption, compactage et réveil sans perte des décisions critiques ni relance aveugle |
| **P1** | Streaming de sortie publique | Réduire le silence perçu pendant une génération longue | Distinguer attente fournisseur, réception et réponse validée ; aucun outil exécuté depuis des arguments partiels |
| **P1** | Procédures réutilisables à la demande | Ne pas redécouvrir les mêmes installations et méthodes | Une procédure issue d’un cas réussi aide un second cas et reste modifiable ou révocable |
| **P1** | Contrat fournisseur neutralisé, puis réglages par agent | Choisir le bon modèle sans contaminer l’historique | Changement contrôlé, contexte compatible et consommation attribuée à la bonne exécution |
| **P1** | Réduction des coûts de surveillance et de rendu | Garder l’application fluide sur un gros workspace | Mesures avant/après de scans, latence UI, CPU, taille des réponses et volume d’événements |
| **P2** | Navigateur et extraction documentaire réutilisables | Moins de bricolage pour consulter et vérifier | Réussite d’un parcours Web et d’une extraction avec artefacts inspectables |
| **P2** | Instantanés restaurables et variantes de travail optionnelles | Revenir à un état connu sans imposer Git à chaque interaction | Restauration sélective sans effacer les contributions ultérieures des collègues |

### P0 — commencer par quatre scénarios réels

1. **Projet vide → résultat vérifié.** Télécharger une entrée, traiter un document, coder une solution minimale et la vérifier avec un évaluateur indépendant. Mesurer les détours techniques.
2. **Coordination avec découverte utile.** Deux agents ont besoin du même environnement ; l’un découvre une contrainte et informe l’autre. Vérifier réutilisation, réception et absence d’installation concurrente problématique.
3. **Changement de direction humain.** Pendant un job, demander une correction dans le salon et une information en privé. Vérifier le bon destinataire, le maintien de la mission et la possibilité de revenir au travail.
4. **Continuité.** Après plusieurs étapes, interrompre le contrôleur, reprendre, compacter, puis demander une amélioration. Vérifier les preuves conservées et l’absence de réveil des agents endormis non sollicités.

Utiliser fichiers, processus, réseau autorisé et modèles réels. Une panne de processus peut être provoquée de façon contrôlée ; cela ne nécessite pas de fausses réponses LLM. Répéter les cas avant de tirer une conclusion : les résultats d’une génération sont variables. Définir le budget d’essai avant de les lancer.

### P0 — rendre la preuve et la causalité visibles

Partir des identifiants déjà présents : messages, `reply_to`, agents, appels et jobs. Ajouter les liens manquants au moment de l’action, plutôt que de reconstituer sa cause avec un autre LLM.

L’interface devrait pouvoir répondre : « Cette commande répond à quelle demande ? », « Le message a-t-il été livré puis intégré au contexte ? », « Attend-on un modèle, un processus ou une personne ? ». L’intégration au contexte ne prouve pas que le modèle a compris le message ; les libellés doivent conserver cette nuance.

Pour les tests, enrichir la présentation des reçus existants avec diagnostic, artefact et portée déclarée. Commencer par les commandes de vérification du projet ; ajouter LSP seulement lorsqu’une mesure montre un gain. L’exemple OpenCode confirme que le LSP n’est pas une solution universelle. [Diagnostics OpenCode](https://opencode.ai/docs/lsp/)

### P0/P1 — une mémoire récupérable, pas seulement compressible

Conserver le journal brut, les notes libres, la mission et les références aux preuves. À ces éléments déjà présents, ajouter une inspection du **contexte effectivement envoyé** : sources, versions, extraits inclus, exclusions et méthode de comptage. L’humain pourrait comprendre ce que l’agent avait à sa disposition.

Un résumé court n’est pas automatiquement un bon résumé. Mesurer sa fidélité sur des décisions connues, un échec déjà résolu et une dépendance encore ouverte. L’agent doit pouvoir retrouver les originaux sans recommencer l’exploration.

Si les derniers résultats sont trop volumineux, proposer leur consultation par références et pages, en conservant l’original. Ce mécanisme doit être explicite et vérifié ; ni suppression silencieuse ni augmentation fictive de capacité. Les politiques de compression des autres systèmes font elles aussi des arbitrages de conservation et de dégradation. [Compression Hermes](https://hermes-agent.nousresearch.com/docs/developer-guide/context-compression-and-caching)

### P1 — capitaliser sans enfermer

Faire évoluer `notes/procedures.md` vers des documents de méthode découvrables à la demande. Leur structure peut rester légère : quand cette méthode a été utile, environnement, commandes, pièges et preuves. Leur provenance compte davantage qu’une classification imposée.

L’équipe peut proposer une procédure après une résolution coûteuse ; l’humain peut la corriger. Une méthode locale ne devient pas automatiquement une règle pour tous les projets. Cette évolution reprend l’idée de chargement progressif des skills sans importer un écosystème complet. [Skills Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills)

### P1 — modulariser aux frontières déjà réelles

Extraire progressivement de `runtime.py` les responsabilités qui provoquent des changements croisés : livraison, contexte, exécution et comptabilité. Garder une seule autorité pour chaque état, avec des interfaces limitées et testées.

Ne pas transformer chaque fonction en plugin. Le critère est concret : changer un adaptateur modèle doit-il obliger à modifier la messagerie ? Changer la présentation du chat doit-il modifier le réveil des agents ? Si oui, la frontière mérite d’être améliorée.

Pour le disque, mesurer le parcours récursif actuel avant de le remplacer. Une actualisation ciblée accompagnée d’une réconciliation complète moins fréquente peut être une option ; un simple watcher ne suffit pas à garantir un quota, et le contrôle actuel n’est déjà pas une limite dure instantanée.

## 9. Choix à préserver et ajouts à différer

| À préserver | Pourquoi |
|---|---|
| Agents généralistes, missions libres | Autorise recherche, code et remise en question sans pipeline métier prédéfini |
| Salon et échanges directs avec identité stable | Rend la coopération lisible et l’intervention humaine précise |
| SQLite opérationnel + documents libres | Sépare correctement livraison fiable et connaissances éditables |
| Conteneur persistant par projet | Évite la réinstallation et le démarrage d’un conteneur par commande |
| Sommeil explicite | Permet des améliorations ultérieures sans réveiller toute l’ancienne équipe |
| Références aux preuves originales | Permet de contester un résumé ou un résultat annoncé |

À différer tant qu’un besoin mesuré ne le justifie pas : base vectorielle, graphe de croyances, DAG obligatoire pour tout projet, reviewer permanent, débats automatiques à chaque tour, worktrees systématiques, marché de plugins, cron généralisé, multi-utilisateur distant et orchestrateur distribué.

MCP pourra être utile pour un catalogue d’outils externe concret. Il ne résout pas à lui seul le contexte, les réveils, la qualité des tests ou la coordination. MLflow n’est pas requis pour les propositions ci-dessus.

Un champ d’intention ou un résumé public explique le travail à l’utilisateur ; il ne donne pas accès aux pensées internes du fournisseur. La bonne promesse est une **démarche expliquée et des actions vérifiables**.

## 10. Continuer notre moteur, réutiliser ou migrer ?

```mermaid
flowchart TB
    H[Humain dans le salon et les conversations directes] <--> P[Projet THELAB durable]
    P <--> A[Agents généralistes et missions]
    A <--> R[Exécution, messages et gestion du contexte]
    R <--> M[Adaptateurs modèles]
    R <--> W[Workspace et processus supervisés]
    R --> E[Événements, preuves et mémoire consultable]
    E --> P
```

Ce schéma décrit des responsabilités, pas une prescription de services séparés. Elles peuvent rester dans une seule application.

| Option | Avantage | Coût / risque | Avis actuel |
|---|---|---|---|
| Renforcer le moteur actuel | Préserve les interactions déjà adaptées à ton usage | Nous portons sa fiabilité et sa maintenance | **Choix recommandé à court terme**, avec évaluations |
| Réutiliser des composants ciblés | Peut améliorer extraction, diagnostics ou observation sans changer le produit | Adaptation des interfaces et dépendances | À choisir sur un manque précis |
| Remplacer le moteur par DSH ou OpenHands | Peut mutualiser une partie de l’ingénierie d’exécution | Migration des sessions, outils, attentes et communications ; gain à démontrer | Prototype isolé seulement si nos mesures le justifient |
| Empiler un second harness sous chaque agent | Donne vite accès à un autre moteur | Doubles contextes, reprises, budgets et états ; diagnostic compliqué | Pas le choix par défaut pour ton objectif |

**Déclencheur d’une réévaluation :** si un moteur externe, dans des conditions comparables, réduit de manière répétée les échecs d’outillage et les interventions humaines, tout en permettant notre interaction collaborative, son adoption devient une option sérieuse. Inversement, sa richesse fonctionnelle seule ne justifie pas une migration.

Le prochain jalon pertinent est un petit ensemble de missions réussies et reprises de façon reproductible, avec moins de réparations manuelles. C’est ce qui permettra de distinguer un environnement de recherche utile d’un salon agréable autour d’agents fragiles.

## 11. Références de travail

### THELAB

- [Architecture actuelle](architecture.md) et [principes de mémoire](memory.md).
- [Runtime](../src/the_lab/runtime.py), [stockage](../src/the_lab/store.py), [API](../src/the_lab/api.py).
- [Contrat d’outils et Gemini](../src/the_lab/model.py), [adaptateur local](../src/the_lab/local_model.py).
- [Tests du contexte](../tests/test_context_window.py), [missions](../tests/test_missions.py), [cycle de vie](../tests/test_agent_lifecycle.py), [preuves de vérification](../tests/test_check_receipts.py).
- [Tests sandbox](../tests/test_sandbox.py), [ressources](../tests/test_resources.py), [intégrité des conversations](../tests/test_conversation_integrity.py).
- [Essai réel de coordination](../scripts/check_coordination_live.py), [essai réel de mémoire](../scripts/check_context_memory_live.py). Leur présence ne signifie pas qu’ils ont été réexécutés pour ce rapport.

### Projets externes

Les liens sont placés au niveau des affirmations correspondantes. Points d’entrée : [Codex open source](https://learn.chatgpt.com/docs/open-source), [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness), [Hermes](https://github.com/NousResearch/hermes-agent), [OpenCode](https://opencode.ai/docs/), [OpenHands SDK](https://docs.openhands.dev/sdk).

Avant une adoption technique, figer la version du composant et vérifier son contrat d’intégration ainsi que la licence des éléments effectivement réutilisés. Le périmètre d’une documentation produit peut dépasser celui de son dépôt ouvert.
