# Audit du projet offghasdh — 29 septembre 2026

Analyse en lecture seule du projet `3b7e9c04a7d04df4`, des événements SQLite,
des archives du Director `605a4969ffbe40d9`, du serveur local et du code du harness.
Aucun appel modèle, aucune relance, aucun changement de configuration.

## Résultat observé

Le modèle de cette session est **Qwen3.8 27B quantifié UD-Q4_K_M**, avec Thinking
activé, et non Qwen3-Coder. Du message humain à 12:44:53 à la pause humaine à
13:08:30 (Europe/Paris), il ne produit ni solveur, ni scorer, ni test, ni sous-agent.

| Mesure | Observation |
|---|---:|
| Durée avant pause humaine | Environ 23 min 37 s |
| Commandes terminal | 15, toutes terminées avec exit 0 |
| Temps cumulé des processus terminal | 3,37 s |
| Appels d'outils | 16 : 15 command + 1 job |
| Réponses de génération enregistrées | 17 : 16 acceptées, 1 MAX_TOKENS |
| Compactages | 6 |
| Temps dans les phases de compactage | Environ 286 s |
| Temps dans les phases de génération, attente/reprise incluse | Environ 1126 s |
| Usage local enregistré | 220 129 tokens d'entrée, 35 325 de sortie |

L'usage enregistré n'inclut pas nécessairement la génération interrompue par la pause.
Les tokens d'entrée sont cumulés sur les appels, pas une taille de contexte simultané.
Les durées de phases mesurent le contrôleur, pas un profil GPU exclusif.

## Le terminal et les données fonctionnent

Le clone Git réussit. `pdftotext` fonctionne et produit un document de 452 lignes.
Les lectures retournent leur contenu avec `truncated=false`. Les commandes répétées
confirment que le fichier temporaire persiste. Aucun problème pip, réseau, espace
disque ou commande invalide n'explique cette session.

Les seuls fichiers propres au projet hors archive téléchargée sont les notes initiales
du harness. Le modèle n'a pas commencé l'implémentation.

## Défaut de continuité du harness

La configuration locale fixe un seuil à **48 000 caractères**, alors que llama.cpp
dispose de **32 768 tokens** de contexte. Ces unités ne sont pas équivalentes.
SYSTEM et les schémas TOOLS occupent déjà 20 501 caractères dans le calcul du seuil,
avant même le contexte projet. Il reste au maximum 27 499 caractères pour l'historique.

`Runtime.compact` ne réserve qu'un quart de ce budget aux échanges récents bruts.
`compaction_parts` cesse de les conserver dès que le dernier tour outil/résultat
dépasse ce quart. Rejouer cette fonction sur les six archives réelles, avec même
la borne maximale de 6 874 caractères, conserve **zéro tour récent dans les six cas**.
Le contenu original reste bien archivé, mais disparaît du contexte actif au profit
d'un résumé. Le commentaire « No trailing function-call pair is discarded » est
trompeur : les paires restent cohérentes, mais aucune paire récente n'est garantie.

Chronologie parlante :

- 12:55:14 : lecture des lignes 1–220, puis compactage à 12:56:07.
- 12:56:28 : nouvelle inspection des dossiers ; 12:56:41 : même lecture 1–220.
- 12:57:35 : nouveau compactage ; 12:59:56 : nouvelle inspection.
- 13:00:10 : troisième lecture identique 1–220, puis compactage à 13:00:43.
- 13:01:56 : lecture enfin des lignes 220–452, puis sixième compactage.

Le chat récent réinjecte également plusieurs annonces identiques de reprise : cela
peut renforcer la répétition, mais son effet causal n'est pas mesuré.

## Faiblesses du comportement du modèle

- Avant la première lecture du PDF, le Director présente le problème comme
  « The Game of Life », alors que le document retourné est **Santa Tracker**.
  Le premier résumé corrige ensuite ce point.
- Plusieurs résumés indiquent déjà les faits acquis et la suite à lire. Malgré cela,
  le modèle réinspecte les ressources et les fichiers au lieu de suivre la prochaine
  action. Le compactage explique une fragilité ; il n'excuse pas toute la répétition.
- Il choisit la finale parmi plusieurs épreuves sans clarifier ce choix avec l'humain.
  Le lien humain couvre toute l'année : la cible reste ambiguë.
- Les résumés durcissent « vérifier avant de communiquer » en une dépendance stricte
  scorer terminé → constitution de l'équipe, et suggèrent parfois une approbation
  supplémentaire. Cela contribue à l'absence de délégation malgré la demande d'équipe.

## Génération longue et reprise insuffisante

À 13:02:38 commence une génération qui se termine à 13:07:11 : **8192 tokens de
sortie**, `MAX_TOKENS`, **aucun texte exploitable et aucun appel outil**. Thinking est
activé ; le journal de diagnostic ne compte pas séparément les tokens de raisonnement.
On ne peut donc pas affirmer exactement comment ces 8192 tokens se répartissent.

Le serveur génère autour de 31 tokens/s dans ses journaux, cohérent avec plusieurs
minutes pour une longue réponse. Ce n'est pas un terminal bloqué.

`LocalModel.generate` retente avec une instruction de récupération mais garde le
même plafond et le même réglage Thinking. L'opérateur met le projet en pause pendant
cette reprise. Le harness devrait distinguer épuisement de génération, JSON invalide
et réponse vide, et afficher leur coût temporel. Augmenter aveuglément le plafond
ne suffit pas : cela peut simplement prolonger l'attente.

## Priorités proposées

1. Corriger la continuité : conserver le dernier tour complet, ajuster le budget
   de contexte à la requête effectivement envoyée et réserver la sortie nécessaire.
   Pour les sources trop longues, proposer des pages et références explicites,
   sans couper silencieusement leurs informations.
2. Éviter les compactages tous les deux outils ; réduire les répétitions de contexte
   fixe plutôt que supprimer les preuves récentes. Garder les archives intégrales.
3. Rendre l'inférence locale observable et sa récupération adaptée au motif d'échec.
   Mesurer séparément délai, génération, saturation de sortie et progression utile.
4. Rejouer une tâche bornée avec critère vérifiable : lire l'énoncé, écrire un scorer
   minimal, passer des tests. Comparer les modèles seulement après correction de
   la continuité et en gardant la même épreuve et les mêmes critères.

## Conclusion

Cette configuration n'est pas satisfaisante pour un Director autonome sur ce challenge.
Elle montre à la fois des erreurs du modèle et un défaut concret de gestion de contexte
qui le pénalise. Elle ne constitue pas un benchmark Qwen3-Coder contre Gemini et ne
permet pas de quantifier un écart intrinsèque de qualité entre familles de modèles.
Les anciens tests locaux étaient de courts tests de fonctionnement : ils validaient
les outils et le code simple, pas la continuité d'une mission de recherche.

Sources locales : `data/control.sqlite` (projet ci-dessus),
`data/history/605a4969ffbe40d9/0000.json` à `0005.json`,
`data/local-inference/server.log`, `src/the_lab/runtime.py:839–922`,
`src/the_lab/local_model.py:203–289`.
