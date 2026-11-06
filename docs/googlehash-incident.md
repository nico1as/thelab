# Arrêt de googlehash — 25 septembre 2026

Projet `74850efe0bb4422b`. Deux événements distincts :

- `j0bb08fef9ceb4e45` : `wget https://zibada.guru/hashcode/hashcode-archive-2014-2022.zip`
  reçoit HTTP 404 après résolution DNS et connexion HTTPS réussies. Le code 8 est l'échec de
  cette URL. Le directeur constate ensuite que son URL était une supposition et poursuit la recherche.
- `jb42ee054602c4d51` : `git clone https://github.com/google/coding-competitions-archive.git && ls -R coding-competitions-archive`.
  Le clone télécharge l'archive complète et son historique. À 6 314 375 723 octets mesurés pour
  un plafond de 5 000 000 000, l'événement `budget.paused` 8343 déclenche l'arrêt du projet.
  Le processus reçoit SIGTERM, d'où le code -15. Le journal indique « Clone succeeded, but checkout failed ».

Ce n'est ni une perte d'accès réseau ni une réponse Gemini invalide. La surveillance du disque est
périodique : le plafond peut être dépassé entre deux mesures, notamment pendant le checkout.

Au diagnostic, les six entrées de `hashcode/hashcode_2022_qualification_round/` sont présentes
(environ 5 Mo), ainsi que le PDF correspondant. Le répertoire Hash Code représente environ 82 Mio,
contre environ 6 Gio pour l'ensemble du projet ; `.git` représente environ 2,3 Gio.
Le téléchargement a donc une portée beaucoup plus large que les données nécessaires à la tâche.

## Défaut du contrôleur corrigé

La pause de quota réutilisait le chemin d'arrêt humain : activité « Paused at your request », raison
du superviseur « Stopped by operator », et aucun message explicatif de budget dans le salon.

Le contrôleur conserve maintenant la cause automatique sur le projet, les agents et les commandes
arrêtées. Il publie une explication du quota atteint, expose les volumes mesurés, et l'interface
affiche un bandeau avec accès aux limites. Le contexte des agents contient les budgets globaux et
la dernière mesure disque, sans procédure spécifique à GitHub ou Hash Code.

Une augmentation de limite n'entraîne pas de reprise implicite. Le bouton Resume reste explicite.
Aucun fichier utilisateur ni clone n'est supprimé par ce correctif, aucun plafond n'est augmenté.
Pour reprendre ce projet, il faut libérer de la place ou augmenter la limite dans Project settings.
Les fichiers nécessaires déjà présents doivent être inspectés avant tout nouveau téléchargement.

Validation : 62 tests locaux réussis (4 tests conteneur opt-in), puis un test conteneur réel réussi :
échec code 8 sans pause globale, commande longue arrêtée avec -15 après dépassement de quota,
cause correcte conservée dans le job et son message. Aucun appel Gemini requis.
