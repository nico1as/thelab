# Arrêt Gemini dans palin2 — 24 septembre 2026

Le directeur `f3b839c6fa1d4f1b` du projet `8b4e9b68470a4ca7` a échoué avec `Gemini returned no usable content`. La dernière opération terminée était la lecture de `directeur_solution.py`. L’échec suivant se situe dans la génération Gemini, avant toute nouvelle commande ou modification de fichier.

## Cause établie et incertitude

L’adaptateur rejetait immédiatement une réponse sans candidat, sans contenu ou sans parties, puis le runtime marquait l’agent en échec. Le motif fournisseur (`finish_reason`, feedback de filtrage, consommation et identifiant de réponse) n’était ni persisté ni inclus dans l’erreur. Il est donc impossible d’identifier avec certitude le motif précis de cette réponse historique. Les événements persistés ne suffisent pas à distinguer une limite de génération, un appel de fonction mal formé ou un autre cas.

Le rejeu de l’historique, explicitement autorisé par l’utilisateur, a donné une réponse valide avec `finish_reason=STOP`, 3 680 tokens de réflexion et 3 902 tokens de sortie au total. Il proposait `edit_file`, qui n’a **pas** été exécuté. La panne n’est pas systématiquement reproductible avec l’état actuel. Métadonnées : `artifacts/palin2-diagnostic/replay.json`.

## Correctif

- Classification des réponses vides (y compris texte vide), tronquées, refusées ou portant un appel d’outil invalide.
- Jusqu’à trois générations au total pour un incident récupérable, sans ajouter de réponse partielle à l’historique ni exécuter d’outil avant acceptation.
- Aucun nouvel essai pour un blocage explicite du fournisseur.
- Plafond de génération initial porté de 8 192 à 16 384 tokens. En cas de `MAX_TOKENS`, il augmente pour la tentative suivante, dans une limite de 65 536. Cela ne modifie pas les limites globales du projet.
- Événement durable `model.response` pour chaque réponse et consommation comptabilisée même si elle est vide. Aucune pensée interne, signature ou sortie brute dans ce diagnostic.
- Activité visible pendant la récupération et erreur finale indiquant le motif, le nombre de tentatives et l’identifiant fournisseur.

Les 30 tests locaux passent (le test de conteneur, sans rapport avec ce correctif, n’a pas été relancé). Les tests de protocole couvrent ces classifications sans simuler d’exécution réussie.

L’essai réel aux plafonds volontairement faibles de 1 024, 2 048 puis 4 096 tokens a produit trois `MAX_TOKENS`, avec arrêt borné après la troisième tentative. Métadonnées dans `artifacts/palin2-diagnostic/recovery.json`. Un dernier appel avec le nouveau plafond normal de 16 384 a réussi au premier essai : `STOP`, 5 357 tokens de sortie dont 5 041 de réflexion, proposition `edit_file`. Métadonnées dans `artifacts/palin2-diagnostic/default-limit.json`. Aucun outil proposé n’a été exécuté.

Ces essais valident la classification, les nouvelles tentatives bornées et une réponse réelle avec la configuration corrigée. Ils ne prouvent pas que l’incident historique avait pour motif `MAX_TOKENS`.

## Problème distinct dans les résultats du projet

Le dernier validateur affiche `input='abaxyzzyxf', expected='axyzzy', got='xyzzyx'` tout en sortant avec le code 0. `axyzzy` n’est pas un palindrome ; `xyzzyx` est bien le plus long palindrome de cette entrée. Cette attente erronée a amené le directeur à chercher un défaut dans un résultat correct. Elle explique une partie des tours improductifs, mais pas le défaut de transport/gestion de réponse Gemini. Les fichiers du projet n’ont pas été modifiés pendant ce diagnostic.

Référence fournisseur : [GenerateContentResponse et motifs d’arrêt](https://cloud.google.com/vertex-ai/generative-ai/docs/reference/rest/v1/GenerateContentResponse).
