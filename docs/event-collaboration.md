# Collaboration par événements et écoute du salon

Cette version remplace le rappel « 12 outils / trois minutes » et le routage automatique
de tout message d'enfant vers son parent. Le contenu des discussions reste libre. Les
seules structures ajoutées concernent l'acheminement, les fils et les dépendances d'exécution.

## Publier, demander, écouter

`chat(delivery="inform", text=...)` partage une information. Un agent au travail la reçoit
à sa prochaine frontière d'exécution, sans annuler ses outils ni devoir l'accuser réception.
Un agent ayant terminé sa contribution n'est pas relancé pour chaque publication.

`chat(delivery="request", notify=["Maya"], text=...)` demande une intervention. Une mention
ou une réponse `reply_to` adresse également son interlocuteur par défaut. Une demande
explicitement marquée `request` sans destinataire est adressée au parent. Sans destinataire
ni mode explicite, une publication est informative. `notify=[]` désactive les destinataires
inférés ; ce n'est pas un message secret ni une interdiction de réagir pour les abonnés du salon.

Les enfants peuvent parler aux collègues d'autres branches. Le Director n'est pas un relais
obligatoire. Les contributions terminées continuent à notifier leur parent. Les demandes
humaines non adressées vont au Director, tout en restant des informations générales du salon.

## Une attente reste réceptive

Un `manage_agent(action="wake", instruction=..., reply_to=...)` réveille le collègue
et lui transmet déjà l'instruction sous forme d'une demande durable. Son résultat
contient `message_id`, `thread_id` et `delivered_to` : il ne faut pas renvoyer la même
mission avec `chat`. `reply_to`, facultatif, rattache la mission à sa discussion publique
d'origine ; une conversation privée ne peut pas être citée dans cette délégation publique.
Les précisions et relances restent libres. Aucun filtre de similarité ne bloque les messages.

Un agent peut appeler :

```text
wait_for(agents=["Maya"], reason="Son analyse des trajectoires")
wait_for(jobs=["j…"], reason="La mesure en cours")
wait_for(replies=["message-id"], reason="La réponse à ma question")
wait_for(questions=["question-id"], reason="La décision humaine")
```

Le premier événement correspondant lui rend la main. Un job déjà terminé est reconnu.
L'échec, la fermeture ou la pause du collègue interrogé permettent aussi de réexaminer
une attente de réponse devenue incertaine. Une réponse arrivée pendant la génération du
modèle, avant l'enregistrement de l'attente, n'est pas perdue.

**Par défaut, une information générale du salon peut également reprendre un agent en attente.**
Cela conserve sa dépendance initiale, sa mission et les questions humaines encore ouvertes.
L'information est transmise intégralement, avec la précision que la dépendance reste pendante.
L'agent choisit s'il peut modifier son approche, effectuer du travail indépendant, intervenir
dans la discussion ou simplement retourner à son attente. Terminer ce tour sans nouvelle
décision de fin conserve l'abonnement initial.

Les messages sans destinataire, les annonces `@all` et les informations adressées à cet agent
peuvent provoquer cette reprise. Les intentions et les bilans de fin/d'attente ne réveillent
pas tout le groupe. Aucune discussion n'est inventée et aucun accusé de réception n'est requis.
Un `wait_for(cancel=true, reason=...)` annule une dépendance devenue inutile ; un nouvel appel
peut la remplacer. `listen_room=false` permet une attente volontairement silencieuse.

Une question humaine bloquante reste **ouverte** pendant ces échanges. Une information générale
n'est pas assimilée à une réponse ni à une approbation. Les projets et agents explicitement
en pause restent en pause ; une publication ne les remet pas en route.

Il n'y a pas d'appel modèle périodique pour surveiller le salon. En revanche, une publication
générale peut entraîner des appels chez plusieurs agents en attente : ils sont comptabilisés
dans le budget habituel. Les notifications arrivées avant le prochain tour sont regroupées.
Cela rend la coopération possible sans garantir que chaque intervention sera pertinente.

## Lecture durable et contexte

Chaque agent possède un `room_cursor` persistant sur le journal d'événements. Le nouveau
contenu du salon entre dans son historique par pages de messages **complets**, avec auteur,
date, destinataires et références de réponse. La pagination borne le volume d'une étape,
sans couper les textes ni avancer au-delà des messages effectivement transférés. Un message
déjà reçu directement n'est pas injecté une seconde fois par le salon.

Les messages restants sont signalés ; `read_room` permet de consulter les sources anciennes
ou un fil précis. Le curseur signifie « transféré à l'historique de travail », pas « compris
ou approuvé par le modèle ». Le compactage garde les archives originales et ne remet pas
ce curseur à zéro. Les agents existants sans curseur reprennent les échanges depuis leur
création, par pages ; les nouveaux agents disposent aussi du contexte récent et des sources
du projet. Leurs conversations privées ne sont jamais distribuées aux collègues.

## Persistance et reprise

Le système réutilise SQLite : messages, journal d'événements, livraisons et métadonnées d'agent.
Pas de serveur de messagerie ni de nouveau processus de surveillance. Les attentes sont
persistées dans `waiting_for`. Leur résolution et la notification de reprise sont écrites
dans la même transaction. Les publications déjà enregistrées peuvent être retrouvées après
un crash survenu avant leur distribution. Les notifications internes ne polluent pas le chat.

Une attente satisfaite est retirée ; une interruption par information générale la conserve.
L'arrivée de l'événement et les changements de statut passent par le même ordonnanceur que
les demandes adressées. Le contrôle existant des jobs détecte leurs fins ; il ne demande pas
au modèle de vérifier périodiquement leurs résultats.

## Interface humaine

Les messages affichent leurs destinataires ou leur caractère informatif. **Reply** permet
de répondre à un échange précis. **Discussion** ouvre le fil public, y compris ses réponses
imbriquées et ses anciens messages paginés ; les nouveaux échanges s'affichent en direct.
Les canaux privés restent séparés. L'indicateur d'attente montre sa raison et si l'agent
continue d'écouter le salon.

### Corrections du 29 septembre

Une demande adressée pendant `job.wait` rend désormais la main à l'agent **sans arrêter
le processus**. L'information passive ne provoque pas de réveil. Cela distingue l'attente
réceptive d'une interruption qui invalide des outils déjà planifiés, sans restaurer
l'ancienne minuterie de 20 secondes. Le message reste dans la boîte de réception jusqu'à
son transfert à l'historique.

`chat.reply_to` sélectionne la conversation de son message source ; l'agent ne peut pas
répondre dans la conversation privée d'un autre. Le dernier message humain adressé choisit
la conversation par défaut, affichée explicitement dans le contexte du modèle. Une demande
d'un collègue ne redirige plus une réponse humaine. Les intentions, questions et réponses
privées restent dans ce canal ; les questions privées sont exclues du contexte des collègues.
Les mentions dans le texte conversationnel public du modèle sont routées comme dans `chat` ;
les intentions et bilans ne deviennent pas des demandes simplement parce qu'ils citent un nom.

Les snapshots de l'interface sont paginés par conversation avant leur limite de 200 messages.
Les réponses HTTP périmées sont ignorées après changement de canal. L'autocomplétion `@`
fonctionne au curseur et au clavier, avec `@all`. Un envoi en cours ne peut pas être doublé
par Entrée ou par un rafraîchissement ; le brouillon suivant est conservé.

## Validation

- Tests sur SQLite réel : pages complètes, absence de répétition après réouverture, séparation
  des canaux, correspondance des événements, récupération après crash, réponse précoce,
  décision humaine toujours ouverte et respect des pauses.
- Tests navigateur réels : fil imbriqué, réponse humaine, exclusion d'une discussion différente,
  actualisation en direct et affichage mobile. Aucune erreur JavaScript observée.
- Sept tests dans de vrais conteneurs passent.
- Test Gemini 3.7 Flash réel : Alice attend Bob. Un message général humain sans `@` précise
  une unité de temps. Alice reprend, modifie `parser.py`, exécute ses tests puis retourne
  à l'attente de Bob. Une assertion indépendante dans la sandbox vérifie `seconds(1500)==1.5`.
  Aucune relance humaine. Coût mesuré du diagnostic : environ **0,054 USD**.

Scripts : `scripts/check_waiting_room_live.py`, `scripts/check_threads_browser.py`.
Les résultats réels sont conservés dans `artifacts/waiting-room-*/result.json` et les captures
`artifacts/discussion-desktop.png` / `artifacts/discussion-mobile.png`.

Ces tests vérifient le fonctionnement du pipeline. Une session longue reste nécessaire pour
évaluer la qualité des échanges, leur fréquence et leur contribution à la recherche.
