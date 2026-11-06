# Observation du harness THE LAB — googlehash

28 septembre 2026. Horaires Europe/Paris.

## Périmètre et méthode

Observation du projet actif `74850efe0bb4422b`, sans message aux agents, sans modification
du projet, sans arrêt ni redémarrage. Lecture de copies SQLite cohérentes, des journaux
du superviseur, du code du harness et des statistiques réelles du conteneur.
Les recommandations concernent le fonctionnement de THE LAB, pas l'algorithme du challenge.

La fenêtre quantitative va de **09:47:27 à 10:55:30**, après la création de la nouvelle équipe.
L'observation directe a commencé vers 10:55 et s'est terminée à 11:04.
Les 68 minutes de la fenêtre quantitative sont une analyse rétrospective, pas 68 minutes
d'observation en direct. Les compteurs détaillés figurent dans le JSON adjacent.

## Diagnostic

Au dernier relevé, à 11:04, le projet n'est pas en pause : les deux prototypeurs poursuivent
les tests, le directeur et le responsable recherche attendent. L'analyste, passé en échec
pendant l'observation, est revenu à l'état `idle` ; cet audit n'a pas déclenché sa reprise.

La collaboration fonctionne réellement : un agent produit des analyses, des collègues les
discutent, deux agents implémentent et testent, le directeur réoriente le travail. La mission
continue après plusieurs phases et compactages. Mais une part importante de l'activité sert
à relire, confirmer, attendre et réparer des malentendus produits par les outils eux-mêmes.

Il ne faut pas confondre abondance de messages et progression. Les défauts les plus urgents
sont des contrats d'outils ambigus et une mauvaise gestion des événements, avant une nouvelle
architecture de raisonnement ou davantage d'agents de supervision.

## Mesures

| Mesure, sur 68 minutes | Valeur |
|---|---:|
| Agents ouverts à la fin | 8 |
| Tentatives de génération journalisées | 919 |
| Compactages réussis | 87 |
| Commandes lancées | 74 |
| Commandes terminées avec code 0 / en échec / arrêtées | 47 / 8 / 19 |
| Appels `job.wait` | 123 |
| `job.wait` renvoyant encore « running » | 79 |
| Bilans publiés | 133 |
| Bilans exactement répétés par le même agent, au-delà de la première occurrence | 59 |
| Lectures réussies de `notes/brainstorming.md` | 126 |
| Lectures partielles de ce fichier / lectures vides | 86 / 12 |

Les 919 tentatives comprennent 60 premières réponses rejetées, toutes suivies d'une seconde
réponse acceptée dans cette fenêtre : 59 `STOP`, une `UNEXPECTED_TOOL_CALL`.
Les générations représentent 17,55 millions de tokens d'entrée et 331 213 de sortie comptabilisée,
hors compactages réussis et recherche web séparée. Ce n'est pas une estimation du gaspillage :
aucune part monétaire économisable n'est démontrée ici.

Les 1 068 messages persistés incluent 726 intentions publiques et 81 notifications techniques
de commandes ; ils ne correspondent donc pas à 1 068 bulles affichées dans le salon.

## 1. Fausse panne de synchronisation, puis vraie perte de contenu

**Constat confirmé.** `files.read` renvoie 16 000 caractères par défaut, avec `offset` et
`total_chars`, mais sans indicateur explicite de troncature ni offset suivant. La limite
demandée est plafonnée silencieusement à 24 000 caractères.

Plusieurs agents relisent le début du document et concluent que les ajouts des collègues
n'existent pas. Certains utilisent `total_chars` comme prochain offset : c'est la fin du fichier,
donc une réponse vide. Les agents parlent alors de synchronisation, alors qu'ils partagent le
même répertoire et que les résultats observés s'expliquent par la pagination.

Cas précis : à **09:59:43**, le directeur reçoit les 16 000 premiers caractères d'un fichier de
20 600 caractères. À **10:00:04**, il lance sa suppression, puis à **10:00:54** le réécrit avec
exactement les 16 000 caractères précédemment lus. L'égalité des contenus a été vérifiée dans
les appels enregistrés : **4 600 caractères ont ainsi été supprimés** dans cette opération.
Les échanges de réparation se prolongent jusqu'à 10:35 environ. Tout ce temps n'est pas
attribuable à ce seul incident ; le reste de l'équipe travaille simultanément.

Les 126 lectures réussies ont renvoyé au total 1 664 884 caractères du même document.
31 opérations d'écriture/édition portent sur ce fichier dans la fenêtre.

**À changer :** résultats de lecture explicites (`truncated`, plage réellement renvoyée,
`next_offset`, révision), recherche dans un fichier, lecture de la fin et listing d'un dossier.
Éviter de remplacer un fichier entier à partir d'une lecture partielle. Ajouter un contrôle
optimiste de révision aux remplacements complets, avec relecture si le fichier a changé.
Cela permet de continuer à collaborer sur le même fichier, sans imposer de worktrees.
Ce contrôle ne couvrira pas à lui seul les écritures libres via le terminal.

Code concerné : `runtime.py`, branche `files` vers 909 et écriture vers 919 ;
schémas dans `model.py` vers 137.

## 2. La circulation des confirmations réveille inutilement les agents

**Constat confirmé.** Sur 133 bilans, 59 sont des répétitions exactes d'un bilan du même agent.
Le directeur répète onze fois un bilan d'investigation des interruptions et onze fois un autre
bilan concernant la restauration d'un document. Les variantes paraphrasées ne sont pas comptées.

Entre **10:53:32 et 10:55:30**, un résultat de profilage est successivement confirmé ou relayé
par le responsable recherche, les deux stratèges et le directeur, puis suivi de bilans d'attente.
Il existe un résultat utile au départ ; sa répétition produit plusieurs réveils sans nouvelle mesure.

Le mécanisme : les notifications ciblées réveillent leur destinataire ; chaque bilan non vide
d'un enfant est livré au parent, même s'il signifie seulement « toujours en attente ». Une
mention `@agent` dans un message conversationnel peut également réveiller cet agent, en plus
des destinataires explicitement désignés. Les intentions ne réveillent pas tout le monde :
ce n'est pas un broadcast automatique de chaque message à chaque agent.

**À changer :** distinguer publication consultable et notification nécessitant une réaction,
permettre une attente liée à un message/résultat précis, regrouper les notifications non urgentes,
et rendre les états d'attente visibles sans en faire systématiquement une nouvelle conversation.
Conserver les découvertes, objections et questions dans le salon. Ne pas supprimer silencieusement
des messages parce qu'une heuristique les juge semblables.

Les consignes de concision et l'attente silencieuse existent déjà dans `SYSTEM` et `yield_work`.
Ajouter uniquement une nouvelle phrase au prompt ne semble pas suffisant.

## 3. Attendre un processus consomme encore des tours de modèle

**Constat confirmé.** `job.wait` rend la main après vingt secondes. Dans 79 appels de la fenêtre,
le processus est encore actif. Le modèle produit fréquemment « Still running. Waiting. » puis
appelle à nouveau l'outil. Le superviseur et les notifications de fin existent pourtant déjà.

**À changer :** une attente persistante sur un job, sans nouvel appel LLM tant qu'il n'y a ni
fin, ni évolution pertinente, ni intervention humaine. Le terminal et les compteurs peuvent
continuer à se rafraîchir sans génération de texte. L'agent doit pouvoir demander un point
intermédiaire ou travailler sur autre chose.

## 4. Des tests se chevauchent sans maîtrise de leurs ressources

**Constat confirmé.** Le même agent lance la même commande de test à **10:01:00, 10:04:50 et
10:07:04**, alors que les précédentes tournent encore. Trois exécutions se chevauchent.
Un second chevauchement survient à 10:28:22 pour une autre commande.

Une commande identique peut être légitime après modification du code : l'audit ne considère
pas toutes les répétitions comme des doublons. En revanche, l'agent devrait connaître les
exécutions déjà actives, leur version de code et leurs sorties avant de décider de relancer.
Les runners observés écrivent aussi dans le même dossier `output/`, ce qui rend des résultats
concurrents difficiles à attribuer et expose à des écrasements.

Mesures directes : le conteneur a une limite de **2 CPU et 4 Gio de RAM**. Vers 10:58, il utilise
2,80 Go de mémoire ; vers 11:00, **4 294 881 280 / 4 294 967 296 octets**, presque toute la limite,
avec deux calculs CPU actifs. Le drapeau `OOMKilled` du conteneur est faux à cette mesure :
ce n'est pas une preuve qu'aucun processus enfant n'a subi de pression mémoire ou d'OOM.
La limite disque de 7 Go du projet est indépendante de cette limite RAM.

**À changer :** présenter les jobs actifs lors d'un lancement similaire ; permettre à l'agent
de choisir réutilisation, attente, arrêt ou nouvelle exécution. Fournir des répertoires de sorties
par exécution et une référence au code utilisé. Ajouter la RAM/CPU réelles dans Activity et le
contexte opérationnel, et une file d'attente configurable pour les tâches lourdes. Ne pas
transformer arbitrairement le nombre d'agents en nombre de calculs autorisés.

## 5. Le succès d'une commande ne suffit pas à valider un résultat

**Constat confirmé.** Quatorze commandes du runner terminées avec code 0 ont pourtant
`Solver failed`, une traceback ou une erreur de scoring dans leur sortie. Exemple :
`j22bf33617dbf4541` à 09:51:46. Le runner du projet absorbe les échecs ; le superviseur
reporte correctement le code du processus qu'il surveille.

Par ailleurs, **aucun des 112 appels `yield_work` ne fournit `evidence_jobs`**, bien que le
contrat le permette. Ce n'est pas la preuve qu'aucun test n'a été fait ; les commandes montrent
le contraire. La liaison entre affirmation, test et résultat n'est simplement pas utilisée.

**À changer dans le harness :** conserver la distinction « processus terminé » / « résultat
vérifié », faciliter l'attachement d'un job ou artefact à un bilan et la consultation de sa sortie.
Afficher couverture et caractère partiel quand l'agent les rapporte. Ne pas inventer un
validateur universel à partir de mots-clés dans stdout, ni imposer un objet « expérience » à tout projet.

## 6. L'humain n'obtient pas toujours la bonne réponse au bon endroit

**Constat confirmé.** À **10:18:37**, une véritable réponse en français à la question sur
l'avancement est classée `update`, car la génération comporte aussi un appel d'outil.
Le frontend replie tous les `update` dans les intentions. Le texte visible suivant est un
bilan d'attente répétitif. Le phénomène se reproduit à 10:20:24 pour l'explication demandée.

À 10:25, le directeur annonce qu'il va répondre à la question sur son objectif mais publie
à nouveau un bilan relatif au document partagé. La question sur les scores de **10:48:23**
obtient une réponse explicite à **10:53:16**, après plusieurs lectures de logs incomplets.

**À changer :** séparer explicitement réponse à l'humain, message aux collègues, intention
publique et état d'activité. La présence d'un appel d'outil ne permet pas de classer le texte.
Conserver un lien entre question et réponse, visible jusqu'à réponse effective ; l'agent peut
répondre brièvement puis poursuivre sa recherche. La priorité humaine existe à l'interruption
des outils, mais la présentation et la clôture conversationnelle restent insuffisantes.

Code : `runtime.py` vers 724 ; `static/app.js`, `groupMessages` vers 231.

## 7. La mémoire est disponible, mais son actualisation est inégale

**Constat confirmé.** `STATE.md` dit encore qu'aucun sous-agent n'a été créé alors que huit
agents sont ouverts. Le carnet `working.md` du directeur ne contient qu'un titre. Ni
`STATE.md` ni `DECISIONS.md` ne sont actualisés dans la fenêtre étudiée. Les carnets de certains
agents sont en revanche utilisés, et les conversations/historiques sont conservés.

Les 87 compactages montrent que ce mécanisme tourne ; leur nombre ne prouve pas une défaillance
du résumé. Les grandes relectures et les échanges répétés augmentent cependant sa fréquence.
Le directeur publie aussi comme son propre bilan un texte identique à celui d'un stratège.
Ce texte figure dans les arguments `yield_work` générés : ce n'est pas seulement un mauvais
nom affiché par l'interface. L'origine exacte de cette confusion de rôle reste à isoler.

**À changer :** montrer l'auteur, la date et la source des notes et résumés ; distinguer les
anciens souvenirs de l'état opérationnel actuel ; conserver les destinataires des messages
dans le contexte condensé du salon. Encourager une mise à jour du carnet lors d'un vrai
changement de phase. Garder des textes libres : aucune ontologie de croyances ni structure
rigide de recherche n'est nécessaire pour cela. Réduire d'abord les données répétées avant
d'augmenter arbitrairement la fenêtre de contexte.

## 8. Les erreurs réseau et les processus longs nécessitent un durcissement

**Constats confirmés.** Cinq `ReadError` sans détail et un `RemoteProtocolError` passent un
agent en échec dans la fenêtre. Pendant l'observation directe, `Data_Analyst_new` passe aussi
en échec sur `504 DEADLINE_EXCEEDED`. La récupération des réponses Gemini vides fonctionne
dans l'échantillon, mais ne couvre pas ces catégories d'erreurs de transport de la même façon.

La sandbox contient **133 processus zombies** au second relevé, sur 138 processus au total.
Le superviseur est PID 1 et récupère les processus qu'il a lancés directement ; le nettoyage
des descendants réadoptés doit être vérifié et corrigé. Les zombies ne font pas de calcul,
mais occupent des entrées de processus : c'est une faiblesse pour un conteneur vivant plusieurs jours.

**À changer :** reprise bornée avec délai et état explicite pour les erreurs transitoires
réseau/504, sans rejouer d'outils ; diagnostic incluant la classe d'erreur quand le texte est vide.
Ajouter un init/reaper approprié et tester le cycle lancement, timeout, arrêt et disparition
de tous les descendants. Ne pas attribuer les erreurs Vertex à la RAM du conteneur : ces
deux observations n'établissent aucun lien causal.

## Lecture du point de vue du directeur humain

La réorganisation en chercheurs/stratèges/prototypeurs répond à la demande humaine de
09:26:52 : ce n'est pas un rôle rigide imposé par le harness. Elle permet de vrais échanges,
mais le directeur et le responsable recherche remplissent souvent la même fonction de relais.
Plusieurs collègues attendent une confirmation de coordination alors qu'ils pourraient simplement
attendre l'artefact ou le test dont ils dépendent.

La bonne intervention serait : « Qui produit quelle nouvelle information maintenant ? Qui en
a besoin ? Quelle décision changera en fonction du résultat ? » Cela peut rester une pratique
de travail et un affichage léger, sans workflow obligatoire ni agent auditeur supplémentaire.

Le tableau de bord devrait permettre de voir : deux agents calculent, deux attendent ces résultats,
un agent a une erreur réseau, le dernier résultat fiable date de telle heure, une question humaine
attend une réponse. Les états actuels et les longs bilans rendent cette lecture difficile.
Un agent dormant ne consomme pas nécessairement de modèle : il n'est pas utile de le fermer
automatiquement seulement parce qu'il attend. Le parent ou l'humain garde cette décision.

## Ordre de priorité proposé

1. **Fiabiliser les outils de fichier et les réponses humaines.** Corriger les lectures partielles,
   les remplacements dangereux et le classement des vraies réponses dans les intentions.
2. **Attendre sans générer et notifier à bon escient.** Jobs suspendus jusqu'à événement,
   distinction information/réveil, bilans d'attente sans ping-pong.
3. **Rendre les exécutions et leurs ressources lisibles.** Chevauchements, sorties par job,
   mémoire réelle, attribution des arrêts ; reprise réseau et nettoyage des descendants.
4. **Consolider les bilans et la mémoire.** Sources, fraîcheur, résultat lié à ses preuves,
   questions humaines suivies, visibilité des dépendances.

Validation proposée : pagination d'un document partagé long ; édition concurrente avec relecture ;
commande longue sans polling LLM ; notification informative sans cascade ; réponse humaine visible
malgré un appel d'outil ; erreur réseau récupérable ; timeout sans descendants zombies.
Pour un nouvel essai réel, comparer la latence des réponses humaines, les tours de modèle passés
à attendre, les bilans répétitifs et les résultats effectivement consultables. Ne pas mesurer
la qualité d'une équipe au seul nombre de messages, de fichiers ou de commandes.

Aucune correction ni migration n'a été appliquée pendant cet audit.
