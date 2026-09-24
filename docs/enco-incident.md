# Fin du projet enco — 24 septembre 2026

Projet `716f32ef43604f5a`. Deux défauts indépendants ont été constatés.

## Publication du résumé après clôture

Le dernier appel Gemini (événement 5897, réponse `izC1apvKCrqe1PIPjs_84Ak`) était valide : `STOP`, 1 313 caractères de texte, aucun outil. `finish` conservait ce résumé dans l’état du directeur, puis `message` cherchait à livrer toute mention `@agent` contenue dans ce texte. `@NewEncoder` étant fermé, la résolution du destinataire levait une exception et le runtime passait le directeur en échec. Deux réponses précédentes avaient échoué de la même manière avec `@NewUnpacker`. Ce n’était pas une réponse Gemini vide ou invalide.

Les mentions des bilans et des mises à jour sont désormais narratives. Les conversations et destinataires explicites assurent la livraison ; citer un agent fermé ne le réveille pas et ne bloque pas le message. Les destinataires explicites invalides restent signalés au demandeur.

## Actions empêchées par les messages ordinaires

`execute_pending` abandonnait une action dès qu’une boîte de réception était non vide. `job(wait)` rendait aussi immédiatement la main à tout message entrant. Les historiques contiennent de nombreuses écritures et autres actions marquées `interrupted`, même lorsque la communication n’exigeait aucun changement de plan. Les notifications et félicitations en chaîne aggravaient cette situation.

Les messages humains gardent leur priorité. Les échanges ordinaires des agents et notifications système sont lus au prochain tour, sans annuler les actions prévues ni écourter les attentes de commandes. Tous les agents disposent du même champ `chat(interrupt=true)` pour signaler une correction urgente qui invalide les actions en attente. `yield_work(summary="")` permet de rendre la main sans publier de message superflu. Les instructions déconseillent de notifier l’équipe pour de simples félicitations ; cela ne constitue pas une garantie d’absence de bavardage du modèle.

## Résultat établi

La commande finale `python3 -m unittest test_project.py`, job `j6a0dd20a15514ff8`, a terminé avec le code 0. Elle exécute un test d’aller-retour du pipeline sur 11 sous-cas, dont texte vide, répétitions et Unicode. Cela valide ces cas, sans démontrer une robustesse générale ou les performances de compression. Les tests de modules montrent aussi de vraies erreurs corrigées : fichier de test manquant et invocation unittest sur un module utilisant pytest.

Validation du correctif : 54 tests réussis, dont publication d’un bilan citant un agent fermé, écriture réelle malgré des messages ordinaires, interruption sur correction urgente, absence de réveil par mentions narratives et attente silencieuse. Les deux tests conteneur inchangés n’ont pas été relancés. Aucun nouvel appel Gemini requis.

Un test conteneur supplémentaire a réussi : une commande réelle `sleep 1; echo completed` est attendue jusqu’à sa fin malgré un message de collègue en attente, lequel reste disponible dans la boîte de réception. Le contrôleur corrigé est actif sur 8001. Le résumé original de 1 313 caractères a été republié avec la référence de sa réponse Gemini ; aucun outil n’a été rejoué. L’API confirme le directeur disponible, sans erreur courante, et le résumé récupéré dans le salon. Les anciennes erreurs restent dans l’historique.
