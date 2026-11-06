# ghash2 — silence, collaboration et sélection du modèle

**Évolution suivante :** le rappel chronométré et le routage implicite de toutes les
publications vers le parent décrits ici sont remplacés par la
[collaboration par événements et l'écoute du salon](../event-collaboration.md).

Relevé en lecture seule du 29 septembre 2026, 09:18 UTC. Projet
`6de1908c8bc64aca`. Les compteurs exacts et états observés sont dans
[observations.json](observations.json). Aucune modification de la solution du challenge.

## Ce qui se passait

Le silence existe dans le journal source : ce n'est pas seulement un filtre du navigateur.
Le relevé compte 1 015 réponses modèle, 481 commandes lancées, 134 compactages et
seulement **quatre messages conversationnels des sous-agents** : trois de SearchEngineer,
un de DomainOptimizer. SearchEngineer a également publié un bilan final. Le Director a
publié onze messages, sept bilans et deux affectations. Aucun appel `read_room`.
Les 480 notifications techniques de fin de commande sont correctement cachées du chat,
mais continuent à être remises à leur propriétaire : elles ne constituent pas des échanges d'équipe.

Après son message de coordination de 16:06 le 28 septembre (heure de Paris), le Director
ne publie plus de message conversationnel dans ce relevé. Les sous-agents continuent pourtant
à exécuter des commandes. Plusieurs bilans précédents du Director suivaient immédiatement
une question humaine. Une question le réveille ; elle peut donc provoquer une nouvelle
inspection des fichiers et un message adressé aux collègues, donnant l'impression que
toute l'équipe ne fonctionne qu'après une intervention humaine.

La livraison des messages explicitement adressés fonctionne. En revanche :

- Un `chat` sans destinataire ni mention restait dans le salon sans réveiller le parent.
- Le parent reçoit les contributions **terminées**, mais un enfant qui travaille longtemps
  sans publier de résultat intermédiaire peut le laisser attendre indéfiniment.
- « Publier aux étapes importantes » était une consigne générale, sans rappel fondé sur
  la durée de silence et le travail réellement effectué. Les agents peuvent enchaîner
  beaucoup de variantes, lectures et tests en restant isolés.
- Les aperçus du salon sont dans le contexte, mais leur présence n'exécute pas un tour
  chez un agent en attente. Partager un contexte et notifier un interlocuteur sont distincts.

Le 29 septembre à 10:54, le renouvellement du jeton Google échoue temporairement en DNS
sur `oauth2.googleapis.com`. L'exception `google.auth.exceptions.TransportError` n'était
pas reconnue par le mécanisme de reprise, qui gérait les erreurs HTTPX et les réponses
API transitoires. Director et DomainOptimizer passent donc en `failed`. SearchEngineer
continue. Il s'agit d'un incident de transport/authentification, pas d'un refus de Gemini
de résoudre le problème.

## Changements

1. Un message d'équipe sans destinataire explicite notifie désormais le parent de son auteur.
   Les mentions et `notify` explicites conservent leur priorité. `notify=[]`, les intentions
   et les réponses destinées à l'humain ne déclenchent pas ce routage implicite. Pas de
   diffusion automatique à tous les agents ni de boucle d'accusés de réception.
2. Après au moins 12 outils et trois minutes sans publication publique, le contexte du
   **prochain appel déjà prévu** contient un rappel de coordination : partager un résultat,
   une hypothèse réfutée ou un blocage, avec preuve et prochaine vérification, et solliciter
   les collègues concernés. Compteurs persistés, préservés au compactage ; une conversation
   privée ne les réinitialise pas. Aucun appel modèle périodique ajouté pour meubler le chat.
   Une attente de commande n'est pas interrompue uniquement pour générer un compte rendu.
3. Les erreurs de transport Google Auth utilisent la récupération différée existante,
   bornée à trois reprises. Les identifiants invalides (`RefreshError`) ne deviennent pas
   des erreurs à réessayer aveuglément. Les agents déjà en échec dans l'ancien contrôleur
   restent à reprendre explicitement.
4. L'interface affiche les agents interrompus dans le suivi près du chat, le but et la durée
   d'une commande active, et l'âge du dernier message public. Les événements déclenchent
   un rafraîchissement borné plutôt qu'un debounce qui pourrait être repoussé par un flux
   continu. Une réconciliation de secours intervient après dix secondes sans snapshot.
   Ce risque d'affichage est corrigé, mais les logs ne permettent pas de l'attribuer au
   silence précis observé ici.
5. Le choix du modèle et de la réflexion est accessible directement sous la saisie.
   Le changement attend la fin des tours modèle/outils déjà engagés, puis remet les agents
   en route avec la configuration choisie. Les commandes ne sont pas tuées. Une demande
   en attente est annulable ; les pauses et états des projets ne sont pas modifiés.
   Le sélecteur est global à tous les projets, ce qui est indiqué dans l'interface.

## Réglages de réflexion

| Modèle | Choix | Paramètre réel |
|---|---|---|
| Gemini 3.7 Flash | Auto, Low, Medium, High | `thinking_level`, omis pour Auto |
| Gemini 2.5 Pro | Auto, Low, Medium, High | budget automatique, 1 024 / 4 096 / 8 192 tokens |
| Qwen3.8 27B | Off, On | `enable_thinking` du template local |
| Qwen3-Coder 30B-A3B Instruct | Off uniquement | modèle sans mode thinking |

Les niveaux 2.5 Pro sont des correspondances du harness, pas des niveaux natifs Gemini 3.
Ils ne sont pas un affichage des pensées privées. Les intentions publiées par les agents
restent accessibles séparément. Les modèles futurs peuvent être configurés dans Advanced
settings ; Auto évite de supposer leurs capacités.
Références : [contrôles Gemini](https://ai.google.dev/gemini-api/docs/generate-content/thinking),
[capacités Qwen Coder](https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct).

## Points à améliorer ensuite, sans imposer un protocole de recherche

- **Valeur des essais et comparaison indépendante** : beaucoup de variantes et de lectures,
  peu de résultats comparés dans le salon. Le rappel encourage une revue des échecs et
  un second avis, mais ne démontre pas que la stratégie sera meilleure. Mesurer le temps
  jusqu'au premier résultat vérifié et le nombre de variantes apportant une preuve utile.
- **Pression de contexte** : 134 compactages pour 1 015 réponses. Les grosses lectures de
  code et réécritures sont coûteuses. Préférer des modifications ciblées quand approprié,
  mesurer les tailles avant/après et les relectures inutiles. Ne pas supprimer les archives
  ni recouper les sources pour rendre les compteurs artificiellement meilleurs.
- **Onze refus de remplacement de fichier** sans lecture complète/révision, dix timeouts,
  trois erreurs de chemin et une référence de réponse dans le mauvais canal. La traduction
  de `/project` était déjà corrigée sur disque, mais le contrôleur actif au relevé utilisait
  encore la version précédente. Conserver les protections contre l'écrasement et utiliser
  les erreurs pour revoir l'action plutôt que retirer les contrôles.
- **Prudence sur les résultats annoncés** : les affirmations de « world record » ou de
  « score validé » présentes dans le chat ne sont pas revérifiées par cet audit du harness.
  L'exit code et un compte rendu convaincant ne remplacent pas un test indépendant.

## Validation et limites

117 tests de stockage/routage/API passent : contrôle des modes supportés, changement différé et
annulation sans pause du projet. Sept tests d'exécution dans de vrais conteneurs passent séparément.
Le navigateur vérifie les choix cloud, leur persistance, l'indisponibilité de thinking
pour Qwen Coder, le mode custom, le mobile et l'absence d'erreurs JavaScript.

Trois appels Vertex AI réels acceptent Gemini 3.7 Low, Gemini 3.7 High et Gemini 2.5 Pro
Medium. Le test final de collaboration utilise les vraies boucles Gemini : seul l'enfant
est lancé ; son message réveille le parent, qui répond à l'humain sans nouvelle question.
Mesure : **35 215 tokens d'entrée, 869 de sortie, environ 0,033 USD** pour ce test.
Résultat conservé dans `artifacts/coordination-live.json`.

Les premières variantes du diagnostic étaient trop restrictives : objectif du parent vide,
attente d'une réponse immédiate ou outils de notes interdits. Elles n'ont pas validé le
comportement attendu. Le test final donne une mission humaine concrète et exerce le vrai
ordonnancement, sans remplacer les réponses du modèle ni simuler un succès.

Cela valide le mécanisme de notification et de reprise, pas une garantie de collaboration
pertinente sur plusieurs heures. Une nouvelle observation d'une session longue reste nécessaire.

## Activation

Code et vérifications prêts. L'ancien contrôleur reste en service pendant l'investigation.
Son redémarrage en présence du travail actif de `ghash2` nécessite l'autorisation explicite
demandée après validation, conformément au refus précédent du contrôle d'approbation.
