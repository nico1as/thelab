# Décisions humaines sur les limites

Une limite atteinte produit une question durable du directeur dans le salon, accompagnée d'une
carte de décision. Elle est générée par le contrôleur, ce que la carte indique explicitement :
aucun appel modèle n'est nécessaire pour demander une augmentation quand le budget est épuisé.

Quatre limites sont concernées : stockage du projet, coût estimé, agents ouverts et commandes
concurrentes. Elles sont communes à tous les agents et descendants du projet. Les capacités
d'agents/commandes sont désormais modifiables dans Project settings ; les projets existants utilisent
les valeurs de configuration tant qu'aucune valeur propre n'a été enregistrée.

## Choix proposés

- **Increase limit / Increase & resume** : montant proposé mais éditable ; l'accord porte sur la
  valeur affichée. La limite et la décision sont enregistrées atomiquement. Pour une pause de budget,
  la reprise a lieu seulement si toutes les limites stockage/coût le permettent. Un arrêt manuel
  intervenu depuis la demande reste respecté.
- **Keep current limit** : aucune augmentation. L'équipe est informée qu'elle doit s'adapter et
  ne doit pas redemander la même augmentation. Une pause stockage/coût reste en place tant que le
  quota bloque ; l'opérateur peut libérer de la place, modifier les réglages puis reprendre.
- **Pause project** : conserver la limite et mettre explicitement le projet en pause.

Une réponse textuelle ambiguë comme « oui » ne modifie pas un budget : la carte demande une valeur
précise. Il reste possible de discuter dans le salon et de modifier les réglages manuellement.

## Continuité et absence de répétitions

Un dépassement de stockage/coût arrête le travail comme auparavant, avec sa cause explicite.
Un manque de places pour un agent ou une commande refuse seulement la nouvelle création : les
collègues et processus existants continuent. Le demandeur reçoit un résultat d'outil indiquant la
question, et peut attendre, réutiliser les ressources ou faire un autre travail.

Une seule demande ouverte existe par limite et projet. Plusieurs demandeurs sont regroupés et
informés de la décision. Un refus est conservé au redémarrage et n'est pas redemandé pour la même
valeur de plafond ; les réglages restent accessibles à l'humain pour revenir sur son choix.
Une question devenue inutile après libération de capacité ou changement de réglage est résolue.
Une commande interrompue n'est jamais relancée aveuglément par l'augmentation : l'agent reçoit
l'instruction de vérifier l'état avant de reprendre.

Les plafonds techniques locaux existants restent 32 agents et 64 commandes. Les quotas externes
de Vertex AI, l'espace physique de l'hôte et les ressources du conteneur ne sont pas augmentés par
ces boutons. Le coût reste une estimation avec les tarifs configurés ; les tokens restent sans plafond.

Validation : 68 tests locaux réussis, puis deux tests avec de vrais conteneurs (pause disque et
capacité de commandes). Vérification Chrome desktop/mobile : montant éditable conservé pendant un
rafraîchissement, accord et reprise, refus sans répétition, réglages agents/commandes.
