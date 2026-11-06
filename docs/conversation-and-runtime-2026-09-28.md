# Conversation et stabilité du harness

Les discussions se déroulent dans le salon. Les notes restent des synthèses libres et des
carnets de travail, avec des références vers les messages, plutôt qu'un fichier partagé
à réécrire pour chaque réponse. Cela reste une consigne de collaboration : les agents
conservent la liberté d'écrire un document lorsqu'il sert réellement leur travail.

## Historique et interaction

- Chaque nouveau message conserve l'identifiant et le nom de son auteur au moment de l'envoi,
  sa date, ses destinataires et, s'il répond à un échange, `reply_to`.
- `read_room` recherche tout l'historique, y compris au-delà des 500 derniers messages.
  Les pages contiennent des messages complets et des curseurs `next_before` / `next_after`.
- Le bouton **Conversation history** permet de parcourir et chercher les échanges anciens.
  **Download raw record · JSONL** exporte le canal sélectionné, sans tronquer les messages.
  SQLite reste le journal source ; l'export n'est pas un second système de synchronisation.
- Les conversations directes restent distinctes du salon. Une réponse publique ne peut pas
  pointer vers un message d'un canal privé. Les agents ne peuvent consulter par `read_room`
  que le salon ; leur mémoire conserve les règles d'accès aux échanges directs.
- `chat` accepte `reply_to`, `audience=human|team|intention` et `notify`.
  Un tableau `notify=[]` publie sans réveiller les agents mentionnés. Sans ce paramètre,
  les mentions continuent à notifier. Les réponses humaines sont visibles ; les intentions
  explicitement publiées restent repliables.
- La présence d'un appel d'outil ne transforme plus automatiquement une vraie réponse en
  intention cachée. Les anciennes intentions restent consultables dans l'historique brut.
- Un bilan d'attente ne réveille plus systématiquement le parent. Une attente identique
  ne republie pas le même bilan ; les appels originaux restent dans les traces de travail.
  Pour demander une décision, l'agent utilise le chat. Un résultat terminé notifie toujours le parent.

## Informations complètes et lectures explicites

Les fichiers et la mémoire renvoient la plage lue, `truncated`, `next_offset`, la longueur
totale et une révision. Les extraits de contexte indiquent qu'ils sont des aperçus et donnent
une source à consulter. La pagination limite la taille d'un appel, pas les informations
conservées ou accessibles. Les textes des pages du salon ne sont pas coupés.

Remplacer un fichier existant exige une lecture complète de sa version actuelle et son
`expected_revision`. Une lecture partielle ne permet plus de réécrire le fichier entier.
Les modifications ciblées utilisent toujours `edit_file`. Les lectures sont suivies en mémoire :
après un redémarrage, une relecture peut être nécessaire. Ce contrôle n'interdit pas les écritures
libres du terminal et ne remplace pas la coordination sur un fichier partagé.

Les listings acceptent un répertoire et paginent explicitement. Les sorties de commandes
indiquent leur plage en octets et permettent de récupérer le début ou la suite avec
`job.output_offset`. Les journaux complets restent sur disque.

## Attente, reprise et nettoyage

- `job.wait` attend désormais la fin du processus, ou une intervention humaine/correction urgente,
  sans revenir au modèle toutes les vingt secondes. `wait_seconds` permet un point intermédiaire
  volontaire. Les messages ordinaires des collègues n'interrompent pas cette attente.
- Une commande identique déjà active est signalée avant un nouveau lancement. L'agent peut
  l'inspecter, l'attendre, l'arrêter, ou demander explicitement `allow_parallel=true`.
- Les erreurs de transport et les réponses HTTP transitoires du fournisseur utilisent une
  reprise différée bornée à trois reprises, sans rejouer les effets des outils.
- Le superviseur a un processus init qui récupère les descendants orphelins. Les objets des
  commandes terminées sont libérés ; leurs états et leurs logs restent consultables sur disque.
- Les anciennes sandboxes passent au superviseur v2 uniquement quand aucune commande ne tourne.
  Le contrôleur vérifie cette possibilité périodiquement. Les répertoires montés sont conservés.
- Les tâches asyncio terminées ne restent plus dans la table des tâches actives.
- Le moniteur interroge les jobs actifs indépendamment de la pagination historique, ce qui
  évite de perdre de vue un vieux service au-delà des 500 dernières commandes.

## Coût du contrôleur et de l'interface

L'historique, les outils en attente et les captures de fichiers des agents sont stockés séparément
de leurs métadonnées. La migration est transactionnelle et préserve les données. Les mises à jour
de statut et les listes de l'équipe ne rechargent plus ces gros documents. Les lectures complètes
d'un agent continuent à réunir les deux parties pour l'exécution et la reprise.

Les comparaisons de fichiers s'exécutent hors de la boucle asyncio. Les fichiers de plus de
256 Ko participent au suivi des fichiers modifiés, mais pas au calcul des lignes ; le bilan
signale alors des comptes partiels. La comparaison évite également le cas quadratique provoqué
par des lignes répétitives.

Le navigateur reprend les événements depuis le curseur du snapshot initial, sans rejouer tout
le passé du projet. Les rafraîchissements simultanés sont regroupés.

Mesure sur une copie réelle de la base, cinq lectures des vingt agents de `googlehash` :
483,87 ms médianes pour extraire les métadonnées depuis les anciens documents, contre 0,17 ms
depuis les métadonnées séparées. Cette mesure porte sur une opération du contrôleur, pas sur
une accélération globale garantie de l'interface ou des générations Gemini.

## Validation

- 97 tests passés avec les vrais tests de conteneurs activés, dont pagination de 511 messages,
  conservation des échanges longs, isolation des canaux, migration/reprise des historiques,
  protection contre les écrasements, recherche des vieux jobs actifs, récupération d'orphelins
  et attente réelle de plus de vingt secondes interruptible par l'humain.
- Vérification dans Chrome sur un serveur et une base temporaires : recherche, auteur,
  référence à un message, rendu et export intégral d'un texte de 19 020 caractères ; aucune
  erreur JavaScript observée.
- Aucun fournisseur de modèle simulé et aucun appel Gemini requis pour ces validations.

Ces corrections facilitent des échanges utiles ; elles ne garantissent pas à elles seules
la qualité des idées, la fraîcheur de toutes les notes ou la pertinence de chaque débat.

## Mise en service

Contrôleur redémarré sur le port 8001 après sauvegarde SQLite
`data/backups/pre-conversation-upgrade-20260928-113355.sqlite`.
Le projet `googlehash` était en pause, sans commande active : cette pause est conservée.
Son superviseur a été mis à niveau au repos. Vérification après migration : deux processus
init/superviseur, **zéro zombie**. L'API du projet répond en 12,18 ms lors du relevé ponctuel
après redémarrage ; il ne s'agit pas d'une mesure de latence garantie.
