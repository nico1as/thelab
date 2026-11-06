# qwenghash : où passe le temps ?

Lecture seule du projet `bceae5fd26104b0c`, Director `d4afb949f7904bbd`.
Instantané principal : 29 septembre 2026, 14:38:24 Europe/Paris.
Modèle : `qwen3.8-27b`, UD-Q4_K_M, Thinking activé. Pas Qwen3-Coder.
Aucun changement du projet, du modèle ou du contrôleur pendant cet audit.

## Mesures

Depuis la demande de 13:44:13, 3251 secondes se sont écoulées :

| Phase | Temps observé |
|---|---:|
| Génération (requêtes, préparation du prompt et reprises incluses) | 3016 s, soit 50 min 16 s |
| Trois compactages | 193 s, soit 3 min 13 s |
| Vérifications du contexte | 5 s |
| Neuf processus terminal | 3,40 s cumulées |

Les durées de phases viennent des événements `model_request` du contrôleur ; elles
incluent l'appel en cours. Elles ne constituent pas un profil matériel exclusif.
Les neuf jobs ont exit 0. Une lecture `files` de `/tmp/final.txt` a été refusée car
ce chemin est hors du workspace accessible par cet outil ; l'agent a correctement
réextrait le PDF vers `/project/final_round.txt`.

Au moment de la mesure : aucun sous-agent, solveur ou test enregistré. Les avancées
sont le clone de l'archive, l'extraction de l'énoncé, l'inspection du classement et
un script terminal de statistiques sur les jeux de données.

## Saturation de sortie et réessais

Cinq réponses atteignent `MAX_TOKENS`, chacune à 8192 tokens. Elles représentent
40 960 tokens de sortie sans action acceptée. Quatre n'ont aucun texte ni outil
exploitable ; une contient 317 caractères mais un appel outil invalide.

Après la lecture de 14:19:49, trois tentatives échouent à 14:24:41, 14:29:15 et
14:33:48. Le runtime attend 30 secondes puis reprend avec les mêmes paramètres.
À 14:38:39, une réponse de 7229 tokens finit par proposer une nouvelle recherche
de scorer officiel dans les fichiers. Aucune implémentation à cette étape.

`LocalModel.generate` garde le plafond et le réglage Thinking lors des trois
tentatives. `Runtime.defer_model_response` peut ensuite réengager un cycle, sans
limite totale propre à cette saturation de sortie. La récupération traite donc
un problème potentiellement systématique comme une erreur transitoire.

## Réglage implicite découvert

Le corps de requête envoie `enable_thinking=true`, sans niveau explicite.
Un appel **sans génération** à `/apply-template`, avec un texte diagnostic et les
mêmes options, confirme que le template installé injecte :

> Reasoning effort is set to xhigh.

L'interface « On » masque donc actuellement un niveau implicite `xhigh`. Cela
explique plausiblement une partie de la longueur, mais aucun essai comparatif
avec un autre niveau n'a été exécuté pendant cet audit. Les diagnostics ne
comptent pas séparément les tokens de raisonnement : leur part exacte est inconnue.

Le serveur journalise environ 30 tokens/s. Produire 8192 tokens prend donc environ
4 min 33 s hors préparation du prompt. La mesure GPU montre 97 % d'utilisation,
17403 MiB utilisés sur 24463 MiB et un seul processus modèle. Rien ici n'indique
un terminal bloqué ou une multiplication de modèles concurrents.

## Le compactage corrigé conserve bien les derniers résultats

Les trois événements réduisent les entrées : 23244 → 11286, 23591 → 13983,
24070 → 16048 tokens. Ils gardent respectivement 2, 6 et 5 tours récents.
Une comparaison des archives successives et de l'historique actif confirme que
ces suffixes sont identiques aux originaux. Le défaut précédent « aucun tour
récent conservé » n'est donc pas reproduit ici. La fidélité sémantique de tous
les résumés anciens n'est pas pour autant garantie.

Le modèle relit néanmoins plusieurs fois l'énoncé et annonce de nouvelles
vérifications avant de commencer. Une exécution techniquement correcte ne suffit
pas à assurer une bonne décision de prochaine action.

## Suites pertinentes

- Exposer et régler le niveau de réflexion local réel, au lieu d'un simple On/Off
  laissant le template choisir xhigh. Tester avant de conclure au bon niveau.
- Borner la récupération totale des saturations répétées et proposer une décision
  explicite, plutôt que recommencer les mêmes générations de plusieurs minutes.
- Afficher l'avancement local de génération si disponible, sans publier le raisonnement interne.
- Pour comparer à Gemini, conserver la même épreuve : ici **Santa Tracker, finale 2022**.
  Le lien fourni contient également qualification et entraînement.

Conclusion : cette configuration locale est très peu productive comme directeur
sur cette tâche. Le temps est principalement dépensé en inférence Qwen, aggravée
par le réglage implicite xhigh et la récupération trop permissive du harness.
Ce n'est pas une mesure générale de l'écart entre tous les modèles Qwen et Gemini.
