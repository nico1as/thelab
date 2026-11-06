# Mémoire vivante

## Principes

Les agents organisent leur compréhension en texte libre. Aucun type obligatoire d'hypothèse,
de croyance ou de contradiction. Le harness conserve les sources, facilite leur recherche
et prépare la reprise ; il ne décide pas du contenu des connaissances.

- Les fichiers Markdown font autorité pour les notes.
- SQLite fait autorité pour les messages, livraisons, agents et commandes.
- L'index SQLite FTS5 est une projection reconstruisible des sources, pas une deuxième mémoire éditable.
- Les archives de compactage conservent les historiques originaux sur le contrôleur.

## Documents

Dans chaque dossier de projet :

```text
OBJECTIVE.md                         références existantes conservées
STATE.md
DECISIONS.md
notes/
  README.md                         point d'entrée de la bibliothèque
  ...                               documents organisés librement par l'équipe
  agents/<identifiant stable>/
    perspective.md                  compréhension actuelle, doutes, vision des collègues
    working.md                      détails utiles pour reprendre une activité
```

Les agents disposent des mêmes outils. Ils peuvent lire, modifier et organiser les documents,
échanger ou déléguer une relecture. Les deux carnets sont des points d'entrée, pas des formulaires.
Une question simple ne nécessite pas une mise à jour de carnet. Pour coder, les fichiers actuels,
les commandes et leurs résultats priment sur un souvenir périmé.

Les carnets sont personnels par leur auteur et leur usage, **pas secrets** : ils sont dans le
workspace partagé. Les agents doivent garder les échanges directs hors des notes communes sauf
partage explicite. Ces textes sont des explications et notes de travail publiques, pas des pensées
internes du fournisseur.

Au démarrage, les carnets manquants sont créés aussi pour les projets V2 existants. Les fichiers
présents ne sont jamais remplacés. Les carnets commencent vides : aucune croyance historique n'est
inventée. Les messages et archives antérieurs deviennent consultables par la recherche.

## Consultation et édition

**Memory** ouvre la bibliothèque avec recherche et filtres : notes, conversations, archives ou
toutes les sources. **Notes** sur un agent ouvre sa perspective, avec un lien vers son carnet
technique. Les résultats de recherche ouvrent le fichier éditable ou le texte source ; un message
affiche aussi ses voisins du même canal. Les longues sources ont une pagination.

L'humain peut lire tous les canaux du projet. L'outil agent `memory` ne retrouve que les sources
communes, la conversation directe du destinataire et ses propres archives. Il fournit des références
`file:...`, `message:...`, `archive:<agent>:<numéro>`, réutilisables pour ouvrir l'original.
La recherche est lexicale (FTS5, accents normalisés), avec les mots demandés combinés par ET.
Elle ne comprend pas automatiquement les synonymes : reformuler la recherche si nécessaire.

Une édition humaine depuis THE LAB produit une notification durable pour le propriétaire du carnet,
ou l'équipe pour une note commune. Elle n'interrompt pas les commandes et ne lance pas un agent
inactif. L'agent la lira à son prochain tour. Les modifications par un éditeur externe sont prises
en compte à la prochaine lecture/indexation, sans notification automatique.

**Previous versions** permet de charger une ancienne note comme brouillon, puis de la restaurer
explicitement avec Save. Le fichier actuel est vérifié avant sauvegarde. Les versions sont des
instantanés distincts observés lors des lectures de contexte, recherches ou sauvegardes contrôlées.
Ce n'est pas un journal de chaque écriture du terminal : deux changements entre observations peuvent
ne laisser qu'un instantané. Les anciennes versions ne sont pas injectées dans le contexte courant.

## Les usages de mémoire, sans taxonomie obligatoire

| Usage | Support concret |
|---|---|
| Mémoire de travail | Derniers échanges complets, résultats récents, `working.md` de l'agent |
| Mémoire épisodique | Conversations attribuées et datées, jobs, résultats d'appels, archives originales |
| Mémoire procédurale | `notes/procedures.md` : méthodes utiles, commandes de test, versions et preuves |
| Connaissances durables | Bibliothèque libre `notes/`, état et décisions du projet |
| Perspective individuelle | `notes/agents/<id>/perspective.md`, librement révisable |

Ces usages n'imposent aucun formulaire, classification automatique des croyances ou accord entre agents.
Les notes ne sont pas des instructions supérieures aux demandes humaines ou aux preuves actuelles.
Une méthode utile peut être ajoutée par un agent ou l'humain, puis corrigée quand le projet change.
Les fichiers existants ne sont jamais remplacés lors de l'ajout du carnet de procédures.

L'interface **Memory → Agents’ working memory** expose les mesures de contexte, la réserve de sortie,
le nombre de compactages et l'historique actif de chaque agent. Les résultats paginés comportent un lien
vers l'original. L'historique de travail affiché ne prétend pas être le raisonnement interne du fournisseur.

## Compactage et confidentialité

Les messages reçus et `read_room` gardent le texte complet, les auteurs, canaux,
destinataires et références de validation. L'inventaire de fichiers joint par
l'interface (`changes`) n'est pas une conversation : ses listes deviennent des
compteurs et une référence `message_changes:<message>`. `memory.read` permet de
relire intégralement cet inventaire par pages, avec les mêmes droits que le message.
SQLite et l'interface conservent les listes originales.

Avant le comptage du contexte, les anciens historiques qui contiennent ces listes
sont normalisés de la même façon. Leur version exacte est d'abord archivée dans
`data/history/<agent>/<timestamp>.json`, consultable via `archive:<agent>:<timestamp>`.
L'événement `context.metadata_normalized` donne cette référence et les tailles
avant/après. Cette opération ne résume pas les conversations, ne modifie pas les
résultats d'outils et ne compte pas comme un compactage par le modèle.

Incident du 20 octobre : un résultat de 237 caractères contenait aussi 34 407
chemins de fichiers créés, surtout des dépendances Python. L'enveloppe dépassait
3 millions de caractères ; Vertex comptait 1 179 336 tokens dans le contexte du
directeur. Le compactage préservait correctement ce dernier échange, mais gardait
donc aussi l'inventaire. La correction sépare ces métadonnées du contenu de travail,
sans augmenter la fenêtre ni supprimer les preuves récentes.

Après déploiement et reprise du projet `rl`, le comptage réel Vertex donne
53 797 tokens pour le directeur (contre 1 179 336) et 63 009 pour `RLScientist`
(contre 1 189 267), avec la même capacité utilisable de 113 664 tokens.
Les deux agents reprennent. SQLite a été sauvegardé avant le redémarrage.
Validation : 211 tests réussis, 13 ignorés ; les nouvelles régressions utilisent
le vrai stockage et vérifient les canaux directs/communs, la pagination intégrale,
la confidentialité et l'archivage idempotent, sans réponses de modèle simulées.

Validation du 29 septembre : les six archives réelles d'`offghasdh` ont été rejouées
dans une copie isolée avec le vrai tokenizer Qwen. Avec la fenêtre normale, aucune
ne déclenche désormais un compactage. Avec une fenêtre volontairement réduite,
un vrai résumé Qwen fait passer la requête d'environ 17 900 à 12 900 tokens, en
conservant exactement le dernier résultat d'outil. Un budget impossible produit
une question humaine unique, sans génération ni perte d'historique. Le comptage
Vertex a également été vérifié sur un message de diagnostic sans contenu projet.

Reproduction : `scripts/check_context_memory_live.py --compact` (résumé local réel),
`scripts/check_memory_browser.py` (Chrome, contrôleur temporaire, sans génération).
Résultats dans `artifacts/context-memory-replay.json`, `artifacts/context-memory-compaction.json`
et captures `artifacts/memory-desktop.png` / `artifacts/memory-mobile.png`.
Ces vérifications ne constituent pas une mesure de performance de recherche à long terme.

Depuis le 29 septembre, la pression porte sur les **tokens de la requête complète** : historique,
contexte projet, instructions, outils et instruction de récupération. Vertex utilise `countTokens` ;
llama.cpp applique le template réel puis tokenize le prompt, outils et mode Thinking inclus.
La capacité locale est plafonnée par celle annoncée par le serveur. Si un endpoint compatible
n'expose pas le comptage, une estimation prudente en octets UTF-8 est explicitement indiquée.
Contrat serveur : [llama.cpp apply-template et tokenize](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#post-apply-template-apply-chat-template-to-a-conversation).

La limite locale par défaut est de 32 768 tokens ; le budget cloud est de 131 072 tokens,
configurable, et doit rester compatible avec le modèle choisi. Ce budget cloud n'est pas une
découverte automatique de la capacité de tous les futurs modèles. Une réserve de sortie et
une marge de 1024 tokens sont déduites. Pour Gemini, la réserve couvre aussi les augmentations
de sortie des tentatives de récupération. Un compactage peut commencer à 90 % du budget d'entrée.
Les anciens paramètres en caractères ne règlent plus son déclenchement ; ils bornent seulement
des extraits de contexte supplémentaires.

Le compactage résume les anciens tours en une transmission libre. **Le dernier tour modèle/outils
complet et les messages reçus après lui sont toujours protégés**, même s'ils dépassent le volume
visé pour les échanges récents. Les tours plus anciens sont conservés lorsque la place le permet.
Un résumé qui ne libère pas de place n'est pas installé. Si les seules informations actuelles
ne peuvent pas tenir, une question humaine explique comment ajuster le contexte ou le modèle,
sans supprimer les preuves ni répéter indéfiniment la même tentative.

Les résultats d'outils volumineux sont conservés intégralement dans le journal d'appels. Au-delà
de 16 000 caractères sérialisés, la projection expose une première page, sa taille totale,
`next_offset` et une référence `tool:<id>` lisible par `memory.read`. Les appels `memory.read`,
déjà paginés, ne sont pas repaginés dans une succession de références. Les actions ne sont pas
réexécutées pour récupérer leur sortie. L'original est visible par son agent et l'humain.
Ces résultats paginés sont également indexés intégralement : une recherche peut retrouver
un détail situé après la première page. L'index reste reconstruisible depuis le journal d'appels.

Un changement de fournisseur/modèle reste un cas distinct : les signatures d'outils peuvent
être incompatibles, donc une transmission textuelle remplace alors l'ancien historique actif.
La conservation brute des derniers tours est garantie pour les compactages au sein du même modèle.
La transmission préserve notamment les demandes humaines, alternatives ouvertes, chemins, commandes,
échecs, résultats de tests et effets incertains. Elle n'est pas une autorité supérieure aux sources.

Avant remplacement, l'historique original est archivé. Le résumé contient sa référence récupérable
par `memory.read`. La recherche et l'interface n'exposent pas les blocs internes `thought` ni leurs
signatures. L'archive brute reste sur le contrôleur et n'est pas montée dans le workspace partagé.

Un bilan public et une réponse directe sont désormais conservés séparément. Les résumés directs
n'alimentent plus le contexte collectif ; les mentions dans un message direct ne livrent pas celui-ci
à un tiers, et une décision directe n'est pas ajoutée à `DECISIONS.md`. Au redémarrage, un ancien
résumé public est reconstruit uniquement depuis un bilan connu du salon. Cela n'efface pas une
information déjà partagée avant le correctif ni les messages historiques.

## Limites et validation

Les notes indexées sont les trois références existantes et les fichiers `.md` de `notes/`, jusqu'à
2 Mo par fichier. Les fichiers et dossiers symlinks ne permettent pas d'indexer l'extérieur du projet.
Le système reste local, avec un opérateur de confiance ; les agents ne sont pas isolés entre eux.
L'index et les instantanés augmentent la taille de la base. Aucune politique de purge des versions
ni ordonnanceur de poursuite autonome n'est ajouté dans cette tranche.

Validation du 25 septembre 2026 : 61 tests locaux passent ; les trois tests conteneur restent opt-in.
Les nouveaux tests utilisent de vrais fichiers et SQLite : échanges anciens, séparation des canaux,
versions, réindexation, édition API, liens d'archives, reprise et conservation des tours d'outils.
Un parcours Chrome réel vérifie recherche, lecture, restauration et affichage mobile sans erreur JS.

`scripts/check_memory_live.py` effectue des appels payants Vertex AI dans un projet temporaire, sans
envoyer de projet utilisateur ni exécuter de commandes proposées par le modèle. Essai réel réussi
avec Gemini 2.5 Pro : recherche puis lecture d'une instruction ancienne, compactage réel, récupération
de l'archive et réouverture de l'historique. Usage de cet essai : 19 460 tokens d'entrée, 772 de sortie.
Cela vérifie l'intégration, pas une continuité intellectuelle démontrée sur plusieurs jours.

## Continuité des demandes humaines après compactage

Le résumé est une interprétation avec pertes ; il ne doit pas être la seule copie de la mission.
Le contrôleur injecte désormais une référence distincte, reconstruite depuis le journal original,
dans chaque contexte de travail **et** dans la requête de compactage : demande à la création,
affectation de l'agent, premier message humain visible et fenêtre récente de messages humains.
Les textes retenus sont verbatim, chronologiques et liés à leurs sources. Une erreur du résumé
ou une réécriture de `OBJECTIVE.md` ne les remplace pas. Les projets existants en bénéficient sans
migration ni réexécution des outils.

Les messages directs ne sont visibles que par leur agent destinataire. Les notifications automatiques
de modification de notes ne sont pas prises pour une nouvelle mission. Les sources historiques ne
sont pas toutes des tâches encore actives : les annulations et changements explicites ultérieurs
priment. Corriger une méthode de téléchargement ne suffit pas à annuler les autres livrables.
Le modèle de compactage doit réconcilier ces sources et préserver la mission, les livrables restants,
les preuves et les corrections, en texte libre. Il n'y a pas de taxonomie de croyances imposée.

La fenêtre consulte les 40 derniers messages humains visibles plus le premier. Son budget textuel
est d'un tiers du seuil de contexte, borné entre 6 000 et 30 000 caractères. Le premier et le dernier
message sont gardés entiers même s'ils dépassent ce budget : aucune fin de demande ou annulation
n'est coupée silencieusement. Le nombre de sources omises est explicite ; elles restent consultables
par `memory.search/read`. Cela ne garantit pas qu'un LLM interprétera parfaitement chaque demande,
ni que toutes les anciennes consignes d'une très longue conversation resteront dans la fenêtre.

La régression observée dans googlehash associait une correction de téléchargement à un changement
de mission et perdait la demande de cinq agents et d'optimisation des six jeux de données.
Les tests couvrent maintenant les sources malgré plusieurs transmissions incomplètes, une réécriture
des notes, le redémarrage, les changements explicites et les limites de confidentialité.
`scripts/check_compaction_live.py` est un contrôle optionnel payant avec Gemini réel : compactages
successifs, correction de méthode, rappel des livrables et annulation explicite. Aucun outil proposé
par le modèle n'est exécuté, aucun projet existant n'est utilisé.

## Mission globale, étapes et délégation

Le contexte et le compactage distinguent maintenant la direction du projet et la contribution
propre à l'agent. `mission_reference` contient l'affectation initiale, l'identité du parent,
les consignes originales que ce parent lui a effectivement adressées, ainsi que le dernier
bilan et la prochaine action déclarée. Les destinataires des messages humains sont également
explicites. Lire une demande destinée à un autre agent n'en fait pas sa propre affectation.

Les instructions du parent sont relues depuis les livraisons persistées, même après consommation,
compactage ou redémarrage. Seuls les messages adressés à cet enfant sont retenus : ni les échanges
privés du parent, ni les missions de ses autres enfants. Comme pour les sources humaines, le
premier message et une fenêtre récente sont conservés (40 candidats, budget de 3 000 à 12 000
caractères ; premier et dernier entiers). Les consignes plus anciennes restent dans la mémoire.
Les extraits de bilan/prochaine action sont explicitement marqués lorsqu'ils sont abrégés.

Les étapes intermédiaires restent en texte libre dans les notes de travail : ce qui est fait,
les preuves, ce qui reste, les décisions attendues. Aucun formulaire d'objectifs ou rôle avec
capacités restreintes n'est imposé. Une révision explicite du parent peut changer la mission de
l'enfant, dans le respect des décisions humaines. Le compactage conserve cette révision au lieu
de figer l'affectation initiale ou de réaffecter tout le projet à chaque enfant.

La boucle exécute les outils puis rappelle le modèle jusqu'à une fin de tour ou une attente.
Le résultat d'un enfant est livré à son parent direct ; ce message réveille sa boucle s'il n'est
pas en pause ou bloqué sur une décision humaine. Ce mécanisme est récursif. Finir un sous-objectif
n'achève pas le projet ; finir la contribution assignée permet à l'enfant de rendre la main.
Les pauses, budgets et annulations restent prioritaires. `next_action` est un rappel, pas un
ordonnanceur qui relance automatiquement toute tâche déclarée.

La décision sémantique de fin de mission reste celle du modèle : la continuité des sources et des
réveils ne prouve pas à elle seule une exécution autonome fiable pendant plusieurs jours.
`scripts/check_delegation_live.py` vérifie un scénario réel borné : consigne parent révisée avant
compactage, inspection d'un fichier par un sous-sous-agent, reprise de son parent sur réception du
résultat, production d'un audit, puis reprise du directeur. Les projets existants sont exclus.

## Contexte saturé et salon actif — correction du 1er octobre 2026

Dans `challdecoup`, TreeSearch_IMBA accumulait des pages de messages entre deux appels modèle :
la seconde réception après le comptage/compactage relançait la préparation dès qu'un collègue
publiait. Aucun nouveau tour modèle ne rendait ces pages anciennes ; la protection du dernier
tour conservait donc le bloc croissant, et résumer le préfixe ne libérait presque rien.

La génération utilise désormais le contexte exact qui a été mesuré. Seules les interruptions
prioritaires imposent une nouvelle préparation ; les arrivées ordinaires restent dans le journal
et les files existantes pour le prochain tour. Aucun message n'est tronqué ou supprimé.

Gemini réserve la sortie effectivement demandée (16 384 tokens par défaut), au lieu de réserver
d'emblée 65 536 tokens pour une éventuelle dernière tentative. Les retries peuvent augmenter la
sortie seulement dans la capacité restante mesurée. La fenêtre configurée reste inchangée.
Pour cette session, le recomptage réel a donné 107 841 tokens d'entrée pour 113 664 disponibles
dans une fenêtre de 131 072, avec les informations originales conservées.

Une demande de capacité propose maintenant les réglages exacts et une reprise explicite.
Attendre laisse l'agent en attente ; répondre au texte de la question ne modifie pas une limite.
La reprise n'invente pas de message humain et respecte les autres décisions et budgets ouverts.

Validation : 175 tests passés, 8 intégrations optionnelles non exécutées ; contrôle Chrome des
boutons ; rejeu réel du contexte incident sans exécution des outils proposés ; test Gemini réel
où un message arrive après chaque comptage, avec réponse obtenue dès le premier comptage.
Preuves : `artifacts/context-progress-1790847250/result.json` et
`artifacts/context-capacity-restored-20261001.json`. Le projet est resté en pause pour son budget
de 30 USD, atteint pendant l'investigation. Sa demande de capacité devenue obsolète a été clôturée
après recomptage, sans changer son budget ni reprendre les agents.
# Source navigation and agent views — 1 October 2026

**Memory visible to** filters the existing library by access: everything the human
can inspect, shared sources only, or sources accessible to one selected agent.
This is not a claim that every visible source is currently in that agent's context.
An agent view includes shared notebooks, public exchanges, its private exchanges
and its own archives; another agent's private conversation or history is excluded.
The human retains access to every project source. Source type and lexical search
can be combined with this filter. Search still requires all entered words and does
not infer synonyms or invent an answer.

Messages show their original author and timestamp, rather than indexing time.
Explicit `message:...`, `file:...`, `job:...`, `tool:...`, `working:...` and
`archive:...` references become navigation buttons when the referenced object
exists and is accessible. Notes remain free-form files; these references are
optional. Source bodies and long archived evidence remain paged without loss.
Private agent-pair chats display both participants rather than an opaque tag.

**Ask [agent] about this** opens an editable draft with the exact source reference
in the human's private conversation with the author/owner (or the director for
shared library notes). It sends nothing automatically, preserves an existing
draft, and never sends the human's reply to another participant in an inspected
agent-pair chat. Archived agents are not silently restarted. Notebooks are shared
working documents, not hidden internal reasoning; provider thought blocks remain
excluded from the memory interface.

The existing SQLite search, note versions, original histories and compaction
mechanism are retained. No mandatory belief schema, new memory database, vector
store or background summarizer was added. See `artifacts/discussions-memory-ui/`
for browser acceptance results and screenshots; tests exercise actual storage
and access checks, without generated model responses.
