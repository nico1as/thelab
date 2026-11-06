# MCP dans THE LAB — état et recommandation

Audit du code et de la documentation officielle, le 28 septembre 2026.
Ce document propose une évolution ; il n'installe pas de connecteur et ne modifie pas la boucle.

## État actuel

THE LAB n'est actuellement ni client ni serveur MCP. Le paquet `mcp` n'est pas installé dans
l'environnement inspecté. Le SDK `google-genai` installé est en version 2.25.0.

Les 13 outils natifs sont déclarés dans `src/the_lab/model.py` : fichiers, édition, commande,
suivi de processus, création d'agents, chat, mémoire, lecture du salon, question humaine,
fermeture d'agent, recherche web et fin d'intervalle. `Runtime.execute_pending` journalise
les appels et `Runtime.tool` les exécute. Les commandes passent par le conteneur persistant
du projet. Les outils fichiers et mémoire sont contrôlés directement par THE LAB.

L'exécution automatique d'outils par le SDK Gemini est explicitement désactivée. C'est cohérent
avec les garanties actuelles : identité de l'agent, résultats persistés, événements visibles,
prise en compte des interruptions et absence de rejeu aveugle d'une action incertaine.

## Intérêt de MCP

MCP standardise l'accès à des outils et à des sources de contexte exposés par des serveurs.
THE LAB pourrait devenir un client de ces serveurs, tout en gardant sa propre boucle d'agents.
L'intérêt principal est la réutilisation des intégrations, plutôt qu'un gain intrinsèque de raisonnement.

Exemples pertinents :

- GitHub : lire des dépôts, issues, PR et informations de CI avec le serveur officiel.
  Le Git local resterait une commande de la sandbox. Une API ou une CLI peut aussi convenir ;
  MCP facilite surtout l'intégration et l'exploitation du même connecteur par plusieurs hôtes.
- Navigateur : explorer une application, lire une page et vérifier des interactions avec
  Playwright MCP. Comparer avec Playwright en ligne de commande : le projet officiel présente
  les deux approches et souligne que la CLI peut être plus économe en contexte pour le codage.
- Services de données ou de calcul : intéressant si l'infrastructure possède déjà un serveur
  maintenu. MCP ne crée ni catalogue de datasets ni gestionnaire de GPU à lui seul ; un adaptateur
  vers le service réel reste nécessaire lorsqu'il n'existe pas.

Les outils de collaboration, la mémoire locale et le terminal ont déjà des contrats adaptés à
THE LAB. Leur conversion en MCP apporterait aujourd'hui surtout une couche de transport.

## Ce que MCP ne remplace pas

La mission globale, les objectifs intermédiaires, les affectations parent/enfant, la mémoire durable,
le compactage, les quotas et le dialogue humain restent des responsabilités de THE LAB.
Un serveur peut exposer de la mémoire comme ressource, mais le protocole ne décide pas quoi retenir
ni comment réconcilier une correction humaine et un ancien résumé.

MCP propose aussi des mécanismes et extensions pour les tâches longues, notifications et demandes
d'information selon les capacités des participants. Ils ne constituent pas notre politique de
reprise de mission, notre bus de conversation entre agents ou une garantie d'exécution exactement
une fois des effets externes.

Les réponses Gemini vides ne seraient pas corrigées par le passage à MCP : les appels au modèle
et la validation de ses réponses resteraient nécessaires. La qualité des connecteurs peut aider
à accomplir des tâches ; le protocole seul n'améliore pas le modèle.

## Architecture recommandée

```text
Agents / modèle
      |
Contrôleur THE LAB : missions, mémoire, limites, journal, interaction humaine
      |
      +-- catalogue d'outils natifs --> fichiers, sandbox, chat, délégation
      |
      +-- adaptateur client MCP ----> connecteurs externes sélectionnés
```

Une couche de connecteurs par projet suffit pour démarrer. Les agents restent généralistes et
peuvent utiliser les connecteurs disponibles au projet selon leur tâche. Aucune nouvelle classe
d'agent spécialiste ni serveur de conversation supplémentaire n'est nécessaire.

## Modifications concrètes

1. **Séparer le catalogue d'outils de l'adaptateur Gemini.** Aujourd'hui, les déclarations et
   la validation des noms utilisent la constante `TOOLS` dans `model.py`. Une greffe naïve
   ferait rejeter un appel MCP pourtant valide comme outil inconnu. Le catalogue doit fournir
   les schémas proposés pour chaque requête et le routage natif/MCP correspondant.
2. **Faire passer les appels MCP par `execute_pending`.** Garder la persistance avant l'effet,
   le résultat après l'effet et la gestion des états incertains. Conserver le serveur et le
   nom d'outil associés à un appel en attente, même si le catalogue évolue entre-temps.
3. **Ajouter un petit adaptateur MCP compatible avec les serveurs choisis.** Découverte des
   outils, conversion des schémas pour Gemini, appels explicites, délais, reconnexion et gestion
   des résultats texte, structurés ou fichiers. Utiliser un SDK maintenu et vérifier les versions
   réellement prises en charge ; ne pas coder le protocole à la main.
4. **Rendre les connecteurs visibles.** Configuration et état par projet ; dans Activity,
   agent appelant, service, opération, durée et résultat. Les demandes d'information d'un serveur
   doivent rejoindre le mécanisme existant de questions humaines lorsqu'elles sont prises en charge.
5. **Préserver les frontières d'exécution.** Les identifiants restent côté contrôleur/connecteur,
   hors du contexte modèle et de la sandbox de code. Un serveur local dispose des accès du
   processus qui l'héberge : MCP n'est pas une sandbox. Les outils locaux exécutables doivent
   être placés dans l'environnement prévu. Les sessions navigateur doivent éviter que plusieurs
   agents naviguent simultanément dans le même onglet sans coordination.
6. **Limiter le contexte aux outils utiles.** Charger les connecteurs nécessaires, puis prévoir
   une découverte progressive si le catalogue grandit. Ne pas injecter tous les schémas et de
   longs résultats dans chaque tour ; conserver les sorties volumineuses comme artefacts consultables.

Attention au raccourci SDK : l'exemple MCP de Google utilise l'exécution automatique d'outils.
L'adopter tel quel pourrait faire exécuter des actions au sein de l'appel SDK, avant que notre
contrôleur ne les journalise ou ne les autorise selon l'état du projet. La recommandation est
de garder la sélection d'outils par Gemini et l'exécution explicite par THE LAB.

## Priorité et validation

Commencer par le catalogue commun et un seul connecteur répondant à un besoin réel, par exemple
GitHub. Ajouter ensuite le navigateur si les essais montrent un avantage sur la CLI.
Ne pas migrer le terminal, la mémoire ou les communications internes simplement pour uniformiser
leur transport. Exposer THE LAB lui-même en serveur MCP pourra se discuter si un autre logiciel
doit piloter ses projets ; ce besoin est distinct de l'utilisation de connecteurs par ses agents.

Comparer des tâches identiques avec et sans MCP : résultat correct, interventions humaines,
latence, taille du contexte et comportement lors d'une coupure. Vérifier aussi qu'un appel externe
interrompu n'est pas rejoué aveuglément et que les résultats restent attribués au bon agent/projet.
Aucun gain chiffré de performance n'est démontré par cet audit.

## Sources officielles

- [Architecture MCP](https://modelcontextprotocol.io/docs/learn/architecture)
- [Outils MCP](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)
- [Évolution de la spécification et extension Tasks](https://blog.modelcontextprotocol.io/posts/2026-07-28/)
- [SDK Google Gen AI : intégration MCP](https://github.com/googleapis/python-genai#model-context-protocol-mcp-support-experimental)
- [Serveur GitHub officiel](https://github.com/github/github-mcp-server)
- [Playwright MCP et comparaison avec la CLI](https://github.com/microsoft/playwright-mcp#playwright-mcp-vs-playwright-cli)
