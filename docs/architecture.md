# Principes de la V2

## L’humain participe au travail

Le salon, les mentions et les questions humaines sont des entrées opérationnelles de la boucle. Une idée ne devient pas implicitement un ordre ; une décision est conservée dans les fichiers. Les agents peuvent demander une précision sans immobiliser toute l’équipe. Les conversations directes ont leur propre canal, consultable par l’humain et fourni au destinataire.

## Une seule boucle, des missions temporaires

Tous les agents utilisent `Runtime.run` et le même jeu d’outils. Le directeur est un agent chargé de coordonner, pas une classe différente. La création d’un sous-agent est récursive, sous une capacité simultanée commune. La fermeture conserve les messages et fichiers et arrête les descendants/processus concernés.

## Frontières du code

- `api.py` : API locale, événements SSE, fichiers, interface.
- `runtime.py` : livraison, boucle modèle/outils, collaboration, reprise et limites.
- `model.py` : contrat d’outils et adaptateur Gemini ; aucun stockage fournisseur supplémentaire.
- `store.py` : SQLite WAL, transactions brèves et état opérationnel.
- `execution.py` : conteneur persistant et transport Unix vers le superviseur.
- `sandbox_daemon.py` : processus réels et journaux, indépendant du contrôleur.
- `files.py` : accès aux fichiers et bilan des changements.
- `static/` : interface HTML/CSS/JavaScript sans chaîne de build ni service frontend distinct.

Les sorties d’outils sont des données, pas des instructions de confiance. Les agents partagent une sandbox et des fichiers : cette séparation protège le contrôleur et ses identifiants, elle n’isole pas des agents mutuellement hostiles. Les contrôles d’accès de l’API supposent un opérateur local.

## Durabilité et résultats incertains

Le message et ses destinataires sont enregistrés atomiquement. La consommation de la boîte de réception et son insertion dans la session sont atomiques. La réponse du modèle contenant les outils est persistée avant les effets. Les résultats des outils terminés sont réutilisés ; une action en cours au moment du crash est déclarée incertaine, jamais rejouée aveuglément. Le lancement d’une commande est également idempotent par identifiant dans le superviseur.

Cette approche n’affirme pas une exécution exactement une fois pour des effets externes arbitraires. Un téléchargement, une modification ou une requête réseau peut avoir eu lieu avant que le résultat ait été enregistré. L’agent reçoit cette incertitude et doit vérifier.

## Mémoire et contexte

Les documents de projet font autorité sur les connaissances partagées. Le contexte contient aussi l’identité de l’agent, sa mission, l’équipe active, les questions ouvertes et les dernières commandes. Les extraits de documents sont bornés avec indication de troncature ; l’agent peut lire la suite par l’outil fichiers.

Les anciens tours peuvent être compressés par un appel Gemini dédié. Les historiques sont archivés avant remplacement. Une fenêtre de contexte plus longue ou une compression existante ne prouve pas la continuité intellectuelle : celle-ci devra être évaluée par des scénarios d’interruption, de divergence et de reprise sur plusieurs cycles.

## Délibérément hors de cette tranche

Pas de hiérarchie de métiers figés, d’objets expérience obligatoires, de pipeline scientifique prédéterminé, de queue distribuée, d’ADK ou de MLflow. Les projets peuvent être une investigation, du code ou un entraînement ; leurs fichiers et preuves définissent le travail.

Le prochain jalon doit être choisi à partir des essais réels : prévisualisation/test navigateur, coordination des modifications de code, ou continuité sur des sessions longues. Le nombre de classes et d’agents ne constitue pas un indicateur de progrès.
