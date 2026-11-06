# Pourquoi ghash stagne, et comment faire progresser THE LAB

Audit du 28 septembre 2026, en lecture seule. Projet **ghash**, ID
`2ce2bf073b6b41ef`, fenêtre **13:31:07–14:13:14 Europe/Paris**. Ne pas confondre
avec l'ancien projet `googlehash`, audité le matin. Aucun agent relancé, aucun
fichier du projet corrigé, aucune configuration changée, aucun appel Gemini.
Seuls les documents de cet audit ont été ajoutés. Le projet reste en pause humaine.

**Diagnostic : THE LAB sait lancer des agents, exécuter du code, communiquer et
conserver le travail. Il échoue ici à transformer les erreurs observées en
vérifications courtes et en décisions correctes. Ses outils amplifient ces erreurs ;
le modèle et la méthode de travail ont aussi une responsabilité réelle.**

**1. Une correction indispensable à notre comparaison**

Le lien fourni contient practice, qualification et final. À 13:31:38, le directeur
choisit la finale « as it's likely the main challenge » (message
`7139b093e2b240cc`). `ghash` traite **Santa Tracker**, avec traîneau, carottes et
livraisons. Notre essai traite **Mentorship and Teamwork**, la qualification.

J'avais également choisi la qualification sans vérifier cette correspondance avec
le dernier projet. Les 4 623 176 points de notre essai sont réels, mais ils ne
prouvent pas que nous avons résolu en quinze minutes le problème exact sur lequel
`ghash` bloque. Les modèles et les ressources diffèrent aussi : `ghash` journalise
Gemini 2.5 Pro ; notre essai a été exécuté par les agents de cette session, avec
Python, g++ et pdftotext déjà disponibles. THE LAB configure par défaut 2 CPU/4 Go
par sandbox ; le poste de notre essai expose 24 CPU/64 Go. Ce ne sont pas des
conditions expérimentales alignées.

Cette réserve ne disculpe pas les défauts ci-dessous : ils sont démontrables sur
de très petits cas, sans résoudre l'optimisation difficile de Santa Tracker.

**2. Ce que les traces établissent**

| Mesure | Valeur |
|---|---:|
| Agents | 3 : Director, Scorer, Algorithm |
| Tentatives de réponse modèle journalisées | 236 |
| Réponses acceptées / rejetées | 209 / 27 |
| Rejets | 25 réponses vides, 1 limite de sortie, 1 appel invalide |
| Appels d'outils | 209 |
| Commandes réelles | 44 |
| Commandes exit 0 / exit 1 / autres échecs / arrêtées | 23 / 12 / 4 / 5 |
| Appels `job` | 50 |
| Appels `edit_file` / erreurs | 34 / 5 |
| Erreurs de remplacement complet `write_file` | 2 |
| Compactages réussis | 12, dont 7 pour Algorithm |
| Messages persistés, toutes catégories | 270 |
| Appels explicites `chat` | 9 |
| Cinq gros logs | **8 950 145 667 octets** |
| Consommation comptabilisée projet | 4 775 143 tokens entrée ; 97 077 sortie |

Les 270 messages comprennent notifications et résultats ; ce n'est ni le nombre
exact de bulles visibles ni une mesure de collaboration utile. La consommation
projet inclut davantage que les seuls événements `model.response`, notamment les
résumés réussis. Aux tarifs configurés localement (1,25/10 USD par million), le
coût estimé est **6,94 USD**, pas une facture fournisseur vérifiée. Les arrêts
observés sont liés au disque et à l'humain, pas à l'épuisement des 30 USD.

Sources reproductibles : `metrics.json`, `evidence.json` (records et événements
sélectionnés), `handoffs.json` (résumés de travail), `source-hashes.json`.
Pour les gros logs, l'audit mesure leur taille et lit début/fin, sans rescanner neuf
Go de lignes répétitives. Les chemins complets et tailles figurent dans les preuves.

**3. Les défaillances concrètes**

**Le PDF : une mauvaise stratégie de récupération, pas une impossibilité.**

À 13:31, lecture UTF-8 d'un PDF, puis `pdftotext` absent, puis `apt-get` refusé sur
la racine en lecture seule. Le directeur en déduit trop largement qu'il ne peut
pas installer de packages. Il cherche un convertisseur SaaS et demande une clé
Cloudmersive à l'humain à 13:32:46. Après « no api key, use pip, find a way »,
`pip install PyPDF2` réussit en environ une seconde et l'extraction en moins d'une
seconde. À 13:35, le texte est disponible.

Le sandbox doit exposer ses capacités et fournir une voie documentaire simple.
L'agent doit aussi savoir distinguer « apt interdit » de « aucune installation
possible ». Ajouter un autre agent n'aurait pas résolu cette confusion.

**Le scorer : tests verts, contrat incomplet.**

Quatre tests passent à 13:37:48, mais la première version du fichier n'a pas de
point d'entrée CLI. Les appels `python3 scorer.py INPUT OUTPUT` terminent sans
rien faire ; Algorithm doit ajouter lui-même le point d'entrée. Le contrat de
livraison n'incluait donc pas une invocation complète prouvée.

Ces vérifications sont reproductibles avec `python -B docs/ghash-audit-2026-09-28/check_scorer.py` depuis `the-lab-io` ; la sortie capturée est dans `check_results.txt`. Le script utilise un dossier temporaire et ne lance pas le solveur.

Des vérifications isolées confirment ensuite que le scorer accepte une commande
inconnue, un nombre d'actions incorrect, des carottes négatives, `Float 0` et une
accélération négative. `test_invalid_distance_load` passe parce que l'accélération
précédente n'a pas de carottes, pas parce que la distance de chargement est testée.
L'assertion ne vérifie qu'un `ValueError` quelconque. Un autre test annonce quatre
actions et en écrit cinq. Le scorer sait néanmoins calculer **16** sur la vraie
soumission d'exemple : il est partiellement correct, sa couverture ne l'est pas.

Sources : `data/projects/2ce2bf073b6b41ef/scorer.py:33`,
`test_scorer.py:39`, jobs `jdc6fa8dc50114fd4`, `j2b9ae3cbf3224eff`,
`j80da217d3d6e4a1a`. Les résultats d'un oracle doivent être vérifiés avant qu'il
serve de vérité à tout le reste de l'équipe.

**Le solveur : une hypothèse connue, mais pas transformée en test décisif.**

La version finale charge **1 000 carottes** (`greedy_agent.py:124`), ajoute le
cadeau Bob de 15 kg, alors que le dernier seuil d'accélération de l'exemple est
**60 kg**. Poids 1 015 → accélération maximale 0 → vitesse 0 → position constante.
La boucle `move()` attend la destination exacte sans borne de temps, de progrès
ou de carburant. La limite de temps extérieure ne s'applique jamais puisque
`move()` ne retourne pas. Le poids n'est pas réduit lorsque les carottes sont
consommées ; des actions s'accumulent aussi en mémoire.

Les corrections successives portent sur les positions, les accélérations ou des
réécritures, sans verrouiller une reproduction minimale de ce cas. La possibilité
d'un poids trop élevé figure déjà dans certains résumés : posséder l'information
n'a pas suffi à prendre la bonne décision suivante. Le dernier test imprime enfin
`current_max_acc: 0`, mais continue à produire des gigaoctets.

Le code contient également une téléportation à la cible (`77–78`), peut accélérer
sur les deux axes sans `Float` intermédiaire et compte du temps pour des actions
instantanées. Le constructeur et le scorer représentent différemment la physique.
Avant l'optimisation, un trajet devait être construit puis rejoué avec comparaison
des états. Aucun test de `move()` n'existe dans les fichiers examinés.

**Le disque : le harness laisse un incident local arrêter l'équipe.**

| Job | Taille du log |
|---|---:|
| `j6a4155c1121c4ea9` | 4 843 731 597 octets |
| `j52d480fa266e471a` | 2 795 828 307 octets |
| `je8805b00e3274bfe` | 856 888 655 octets |
| `j50b9f72bdd49433d` | 280 553 018 octets |
| `j68614975f522470c` | 173 144 090 octets |

Le clone complet de l'archive est inutilement large, mais les fichiers ci-dessus
suffisent à expliquer l'essentiel des neuf Go. Supprimer les anciennes années ne
traite donc pas la cause principale. Les traces de clone indiquent environ
48,72 MiB d'objets transférés ; ce n'est pas une mesure de sa taille extraite.

Le superviseur conserve stdout sans budget propre au job, puis le contrôleur
applique le quota global. Il faut conserver les données produites et rendre leur
accès explicite, tout en arrêtant le processus responsable avant qu'il sature le
projet. Préserver l'information ne signifie pas autoriser une émission infinie.

Sources : `src/the_lab/sandbox_daemon.py:94`, `runtime.py:1401`.
Un exit -9 observé ne prouve à lui seul ni timeout ni OOM ; les agents ont parfois
présenté une hypothèse de timeout comme un fait.

**Les petits outils imposent des tours de modèle évitables.**

35 des 44 commandes durent moins d'une seconde ; leur durée médiane est d'environ
47 ms. Pourtant `command` rend toujours seulement un job ID : une nouvelle
réponse du modèle doit demander sa sortie. Un retour direct pour les commandes
courtes supprimerait une partie de cette latence sans changer le raisonnement.

Les cinq erreurs d'édition ne représentent pas toute l'impasse, mais le même
message confond texte vide, absent et ambigu. Autre défaut précis : lors de deux
attentes interrompues, le message de récupération fabrique un job ID à partir de
l'identifiant de l'appel `job.wait`, au lieu de rappeler le vrai job attendu
(`runtime.py:859`, appels `c22217800a7440b8` et `31e1ca3a146e4fa7`). Il faut rendre
les références de reprise exactes, pas demander au modèle de deviner l'état.

**Le contexte : une croyance erronée devient la mémoire de référence.**

- 13:36:14 et 13:36:17 : Algorithm lit les deux pages de `problem_statement.txt`.
- 13:36:31 : il dit avoir lu et compris l'énoncé.
- 13:40:08 : il cherche le même fichier dans un mauvais sous-répertoire.
- 13:40:15 : il conclut « I can't read the PDF problem statement » et utilise le
  scorer comme substitut aux règles officielles.
- Les résumés suivants répètent qu'il n'a pas pu lire l'énoncé et doit inférer les
  règles depuis le scorer. `0002.json` disait encore lecture terminée ;
  `0003.json` contient désormais cette fausse description.

L'erreur apparaît dans la réponse de l'agent avant d'être consolidée par le
résumé : ce n'est pas la preuve que le compacteur a inventé seul le problème.
Les archives et les pages complètes existent toujours. Leur simple disponibilité
ne garantit pas que l'agent les retrouve ni qu'il corrige une fausse conclusion.

La fenêtre locale est réglée à **100 000 caractères**, pas tokens. Le système
soustrait prompt/outils/contexte avant de garder l'historique. Les signatures du
fournisseur et la sérialisation contribuent aussi à la taille JSON : ce seuil est
une approximation opérationnelle, pas la fenêtre native réellement utilisée par
le modèle. Augmenter aveuglément ce seuil ne garantit pas une meilleure mémoire.

**La collaboration : beaucoup de narration, peu de travail indépendant utile.**

Les agents peuvent déjà discuter. Mais le directeur assigne « greedy d'abord,
génétique ensuite », impose initialement d'attendre le scorer et n'ouvre pas une
seconde voie indépendante lorsque le constructeur se bloque. Le scorer annonce
son livrable terminé sans CLI validée. Plus tard, son aide reste hypothétique et
attend le retour du même programme bloqué. Le directeur arrête certains jobs,
conseille plus de logs, puis attend.

À 14:08, le scorer propose notamment les flottants pour corriger le mouvement,
alors que les règles demandent des valeurs entières. Le problème n'est donc pas
seulement la quantité des échanges : un avis non testé peut ajouter une nouvelle
fausse piste. Ni davantage de broadcasts ni un agent d'audit permanent ne garantissent
une amélioration. Il faut partager une observation qui permet une action précise.

**4. Ce qui a fonctionné dans notre essai — et ce qu'il ne faut pas copier**

| Notre pratique | Effet concret | Transfert générique |
|---|---|---|
| Validateur indépendant, CLI et 13 cas adverses | Un score n'est accepté qu'après rejeu | Livrable exécutable et critères de correction explicites |
| Analyse des tailles et structures des données | Distingue les jeux avant de choisir une méthode | Examiner les données et contraintes avant les bibliothèques |
| Deux constructions complémentaires | Évite une unique chaîne « baseline puis tout le reste » | Délégations indépendantes, fichiers et interfaces clairs |
| Coordinateur qui code et mesure aussi | Intègre, compare, réoriente sans attendre passivement | Directeur libre de contribuer techniquement |
| E : mentorat croisé découvert dans les données | Débloque des projets supplémentaires | Favoriser une observation vérifiable, pas un nom d'algorithme prestigieux |
| D : approche de déblocage moins bonne que choix des apprentis | Abandonne l'idée plus sophistiquée | Laisser les mesures décider |
| F : formation excessive diagnostiquée | Réoriente vers la disponibilité des experts | Regarder ce que fait réellement la variante |
| Sorties séparées et meilleur résultat conservé | Un échec n'efface pas les acquis | Préserver une version validée et sa provenance |
| Rejeu final déterministe | Six sorties identiques octet par octet | Livrer une commande permettant de vérifier |

Les sous-agents avaient les mêmes capacités générales et ont changé de mission :
le validateur a ensuite traité E ; le spécialiste d'ordonnancement a travaillé D.
Nous avons partagé diagnostics, fichiers et scores, pas une conversation continue
obligatoire. Le dépôt ne conserve pas tous nos échanges bruts : il ne permet pas
d'en chiffrer honnêtement le nombre ni le coût.

Notre méthode reste principalement **constructive et greedy, avec mentorat,
apprentissage et portefeuille de paramètres**. Le résultat ne justifie pas le
préjugé « une méthode classique ne peut pas marcher ». La qualité vient beaucoup
de la modélisation, des tests et du choix des expériences.

Notre essai a aussi gaspillé quarante secondes sur A après avoir atteint 33 points
à la deuxième construction : 13 283 662 constructions au total. Les premiers
processus détachés n'ont pas survécu à la commande ; nous avons changé le mode
supervision rapidement. Le code expérimental est compact, dupliqué entre variantes
et pas une base de production exemplaire. Le budget de cette conversation n'était
pas accessible. Il faut copier la boucle de décision, pas prétendre que tout y
était optimal.

Sources : `test_challenge/README.md`, `portfolio_notes.md`, `results.json`,
`reproduce.py`, `runs/solver_events_a_1.log`, `runs/f_curriculum_1291.log`.

**5. Feuille de route proposée, sans nouvelle usine à agents**

**Étape A — constituer des régressions qui reproduisent les vrais incidents.**

Garder les traces figées et préparer des cas isolés : PDF local, ajout de texte,
remplacement avec révision, commande très courte, boucle bavarde, scorer qui ne
fait rien en CLI, test négatif qui échoue pour une autre raison, résumé qui oublie
le chemin d'une source déjà lue. Aucun correctif ne doit être évalué uniquement
sur « la page charge » ou « le service répond ». Les tests d'infrastructure peuvent
être déterministes ; les évaluations du comportement utilisent un vrai modèle,
sans fournisseur simulé présenté comme une preuve d'autonomie.

**Étape B — supprimer les obstacles mécaniques et contenir les incidents.**

- `command` attend brièvement : renvoie directement sortie et code si terminé,
  sinon un job durable. `job.wait` sans polling LLM existe déjà, on le conserve.
- Donner un manifeste court et réel du sandbox : outils, Python, chemins,
  installation possible, droits et ressources. PDF disponible d'emblée.
- Erreurs d'édition précises : texte vide, absent, ambigu, révision périmée. Ajouter
  un append/patch fiable ; conserver le contrôle empêchant une réécriture issue
  d'un extrait. Ne pas deviner silencieusement quelle occurrence modifier.
- Budget de logs configurable par job, alerte sur croissance, puis arrêt du job
  responsable avant épuisement global. Garder tout ce qui a été enregistré, la
  raison d'arrêt et des curseurs de lecture ; aucune coupe silencieuse. Les agents
  restent en mesure d'inspecter et de discuter l'incident.
- Afficher timeout, volume de sortie et ressources réels ; rendre les smoke tests
  courts simples à demander et les calculs longs explicitement configurables.

Critères d'acceptation : pas de génération supplémentaire obligatoire pour lire
la sortie d'une commande instantanée ; pas de clé externe pour un PDF local ; une
boucle bavarde ne peut plus immobiliser tout le projet par saturation disque.

**Étape C — rendre les preuves et les diagnostics faciles à exploiter.**

- Les agents choisissent leurs propres checks. Pour revendiquer un résultat, ils
  peuvent joindre la commande, les assertions attendues, le résultat et la version
  des fichiers testés. Le harness distingue « déclaré » et « vérification exécutée » ;
  il n'invente pas la validité métier à partir d'un exit 0.
- Pour un outil livré à un collègue, partager une invocation complète qui marche,
  ses entrées/sorties et limites. Forme libre, pas une nouvelle classe par métier.
- Après répétition d'une erreur, afficher les tentatives, changements, durées et
  sorties utiles. Inviter l'agent à isoler un cas minimal ou demander une revue.
  L'agent garde le choix du diagnostic ; aucun « trois échecs ⇒ tel algorithme ».
- Conserver un acquis validé avant d'essayer une variante. Versions/hashes ciblés,
  pas un git/worktree obligatoire par sous-agent ni un objet « expérience » universel.

Critères : un faux test négatif doit être détecté ; un CLI vide n'est pas livré
comme fonctionnel ; sur le microcas 1015/60/0, le modèle produit un diagnostic et
une vérification bornée avant de relancer une boucle globale.

**Étape D — améliorer la continuité sans structurer la pensée.**

Conserver SQLite pour les événements et historiques ; conserver les notes libres
pour les idées. Ajouter surtout des **références stables aux sources et artefacts
utiles** : chemin réel, révision, lecture complète/partielle, test qui les utilise.
Ces faits mécaniques ne devraient pas dépendre d'un résumé narratif récursif.

Avant/après compactage, garder facilement accessibles l'objectif humain, la mission
courante, les sources choisies, le dernier résultat vérifié, le blocage et les
hypothèses déjà testées. Le contenu intellectuel reste du texte libre. Les dernières
traces déterminantes ne sont pas remplacées uniquement par leur interprétation.
Évaluer le budget de contexte avec les usages réels et la charge du prompt/outils.

Critères : après plusieurs compactages et redémarrage, l'agent retrouve le vrai
énoncé, distingue un chemin erroné d'une source inaccessible, conserve son résultat
validé et peut répondre « pourquoi avons-nous abandonné cette piste ? » avec sources.
Cela n'exige ni graphe de croyances ni ontologie imposée.

**Étape E — améliorer la coopération et la place de l'humain.**

Une délégation indique l'objectif, les entrées, le livrable attendu et les points de
coordination. Les agents restent polyvalents et peuvent demander de l'aide,
redéléguer ou proposer une approche alternative. Le directeur peut coder, comparer,
faire vérifier une brique fragile ou libérer un collègue inactif.

Le salon garde découvertes, objections, résultats et demandes de décision visibles.
Les micro-intentions et états d'attente peuvent être repliés. Une question humaine
reste identifiable jusqu'à réponse ; une correction humaine doit modifier le travail
en cours, pas simplement provoquer un redémarrage. On mesure l'utilité des échanges,
pas leur nombre. Les agents choisissent quand notifier un collègue ; la publication
consultable ne signifie pas réveil automatique de tous.

**Étape F — tester le modèle et le harness séparément, dès le début.**

Ne pas attendre une nouvelle refonte pour tester Gemini sur quelques cas bornés :

1. Même modèle, dossier minimal et règles exactes : trouve-t-il la surcharge et
   écrit-il un test décisif ?
2. Même modèle avec le contexte actuel puis le contexte nettoyé : le résultat
   change-t-il ?
3. Même problème, fichiers, ressources et budget, avec les améliorations des outils.
4. Puis seulement changer de modèle dans le même harness, si nécessaire et autorisé.

Si le modèle échoue encore sur un diagnostic clairement exposé, ajouter mémoire
ou agents n'est pas une réponse suffisante. Il faut améliorer sa configuration,
sa stratégie de travail ou permettre un modèle plus adapté. Cela n'impose pas de
faire de Codex le moteur de THE LAB.

L'évaluation finale doit fixer explicitement **qualification ou finale**, isoler
les anciennes solutions pour éviter toute fuite, et mesurer sur plusieurs essais :
temps au premier résultat valide, corrections sans information nouvelle, qualité
des tests, capacité à améliorer la baseline, reprise après compactage, réponse à
l'humain, consommation et robustesse des processus. Inclure aussi des tâches hors
Hash Code afin de ne pas optimiser le harness pour un challenge particulier.

**Décision architecturale recommandée**

Conserver la boucle de modèle, les agents polyvalents, le workspace partagé, le
salon, SQLite et les carnets libres. Prioriser les primitives d'exécution, les
preuves consultables et la récupération après erreur. Ne pas ajouter maintenant
MCP, MLflow, catégories d'agents rigides, worktrees systématiques, audit permanent
ou nouveau système complet de mémoire.

La réussite à viser n'est pas « plus d'agents qui parlent ». C'est une équipe qui
sait vérifier un fait, changer d'hypothèse, garder ses acquis et demander une
décision utile à l'humain sans se perdre dans la mécanique de ses outils.
