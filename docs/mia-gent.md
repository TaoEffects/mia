# mia.gent — première version locale

mia.gent crée et modifie des sites autonomes en HTML, CSS, JavaScript et SVG dans
des projets privés. Il utilise Gemma 12B par défaut quand ce modèle est autorisé
pour la personne. L'utilisateur peut choisir un autre modèle texte disponible
et trois budgets de réflexion : 256, 1 024 ou 3 072 tokens par appel.

## Accès et interface

Dans paramètres → mia : activer mia.gent, désactivé par défaut.
Les accès « mes images », « mes papiers » et « mia.gent » restent dans les
paramètres ; chaque personne choisit lesquels apparaissent aussi dans le menu.
Les deux anciens raccourcis gardent leur emplacement initial tant qu'il n'est
pas changé. Quitter mia.gent rétablit la conversation normale et son modèle.

Ordinateur : conversation à gauche, aperçu ou activité à droite.
Mobile : discussion / aperçu / activité. Même verre, Newsreader, couleurs
personnelles et transitions de déplacement ; pas d'opacité animée sur le verre.
Le clavier réduit l'espace de travail, et la préférence de mouvement réduit
est respectée.

L'activité présente contexte courant, entrée et sortie cumulées, cache lorsque
fourni, réflexion, débit, appels, fichiers, différences et vérifications.
Les données natives du moteur sont mesurées ; la réflexion est estimée quand
le serveur ne fournit pas son compteur séparé. Les estimations portent ≈,
les mesures absentes —. Les sorties incluent les appels d'outils et la réflexion.
L'entrée cumulée relue à chaque tour n'est pas le contexte actuellement occupé.

## Outils et commandes

Outils : list_files, read_file (120 lignes ou portion par offset), write_file,
replace_text, save_notes, run_checks. Ni terminal hôte, ni installation de paquet,
ni outil mail, ni accès arbitraire au système ne sont proposés au modèle.
Les noms de fichiers sont relatifs, sans chemin caché, traversal ou lien symbolique.

Commandes sans appel au modèle :

- /help : commandes ;
- /usage : compteurs de la tâche ;
- /compact : historique allégé, fichiers et mémoire conservés ;
- /files : fichiers du projet ;
- /stop : arrêt de la tâche.

Le système court se trouve dans server/prompts/agent.md (~1,1 ko).
La mémoire du projet est limitée à 2 400 caractères. L'agent relit les fichiers
au besoin ; la compaction conserve les échanges outils/appels valides, remplace
les longues anciennes sorties par un avis de relecture et garde des extraits des
demandes antérieures. Elle est aussi automatique avant dépassement du budget
estimé. Aucun faux résumé prétendument sans perte ni appel LLM supplémentaire.

## Exécution et vérifications

Les POST de lancement retournent 202 : le producteur appartient au serveur,
pas à la page. Les fichiers et l'activité sont enregistrés en continu.
Quitter le mode, fermer l'onglet ou perdre la connexion ne lance pas Stop.
Les appels du modèle partagent la file GPU existante avec le chat et les images.

Stop ferme uniquement la génération de cette tâche ; le créneau reste réservé
jusqu'à confirmation du repos par le routeur. Les conteneurs de test sont arrêtés
par leur nom unique. Un déploiement attend les tâches, comme les réponses/images
existantes. Après arrêt brutal du serveur, un travail inachevé est signalé
« à reprendre » : il n'est pas rejoué silencieusement.

run_checks copie le site dans un conteneur Podman rootless temporaire :

- image Playwright Python 1.64.1 + Chromium ;
- aucun réseau hôte, socket, secret, dossier personnel ou base Mia monté ;
- uniquement la copie du projet, en lecture seule ;
- 768 Mio, pas de swap additionnel, deux CPU, 256 processus, 80 secondes maximum ;
- fichiers racine en lecture seule, espaces temporaires bornés.

Le navigateur vérifie ouverture, titre, contenu, débordement horizontal, erreurs
JavaScript, ressources absentes et dépendances extérieures, à 1440×900 et 390×844.
Le modèle peut ajouter au maximum 12 étapes : cliquer, saisir, touche, recharger,
attendre texte/visibilité/nombre d'éléments. Aucun JavaScript arbitraire de test.

Un appel de test invalide provoque un retour et une reprise bornée ; il ne compte
pas comme test effectué. Si le modèle conclut sans vérification après modification,
le serveur la lance lui-même. Des erreurs restantes produisent « à vérifier »,
avec une conclusion serveur, plutôt qu'une annonce de réussite du modèle.
Les tests du modèle ne constituent pas une preuve complète de conformité métier :
les résultats restent inspectables et l'utilisateur doit vérifier son projet.

## Fichiers, aperçu et versions

Chaque projet possède sa propre conversation et ses fichiers. L'import de fichiers
texte est explicite ; les chemins absolus de l'ordinateur ne sont pas un accès disque.
L'exécution sur un ordinateur connecté et les connecteurs MCP/UE5 ne sont pas
implémentés dans cette première version.

L'aperçu utilise une capacité secrète limitée au projet. Son iframe et sa réponse
sont sandboxés sans allow-same-origin ; CSP interdit les connexions API, formulaires,
cadres imbriqués et ressources extérieures. Les modules/CSS relatifs du projet
fonctionnent. Les liens d'aperçu donnent accès à des fichiers privés du projet :
ne pas publier leurs URL. Désactiver mia.gent ou le compte invalide ces accès.

Le site peut être téléchargé en ZIP. Les fichiers avant et après chaque demande
sont récupérables. Restaurer remet aussi à zéro l'ancien contexte de fichiers.
Une restauration conserve une copie de l'état qu'elle remplace.
Import, restauration, export et suppression sont bloqués pendant une tâche.

Limites : 12 projets/personne, 40 demandes/projet, 100 fichiers et 4 Mo par site,
100 ko/fichier, réserve de 256 Mo par personne pour fichiers/versions et de
512 Mio libres sur le disque. 32 tours, 48 000 tokens de sortie et 40 minutes
par tâche ; une tâche active par personne, huit dans l'instance.
Ce sont des plafonds, pas des objectifs de consommation.

## Données et installation du navigateur

Les préférences utilisent le JSON personnel existant. Aucun changement de schéma
de la base de conversations. Projets et journal sont dans un répertoire séparé :
agent-<nom de la base>/ à côté de la base, avec agent.sqlite et les versions.
L'instance d'essai et celle de Tao n'utilisent donc pas le même espace.

Préparer l'image sous le compte de service de Mia (sans systemd, port ouvert ni
installation d'un service) :

    podman build -t localhost/mia-agent-browser:1.64.1 server/agent-browser

Sources officielles de l'image et configuration :
https://playwright.dev/python/docs/docker

Si Podman/l'image/le navigateur sont indisponibles, la tâche garde ses fichiers
et affiche « à vérifier » ; elle ne prétend pas que les tests ont réussi.
L'image a été construite et réellement exécutée sur la PS5 pendant le développement.

## Validation

Tests serveur synthétiques : permissions, opt-in, emplacements, isolation, imports,
ZIP, limites, chemins/liens, versions, compteurs, contrôle de réussite, commandes,
compaction, tâche HTTP persistante, arrêt et récupération après redémarrage.
Tests UI Chrome isolé : desktop, 390×844 et 375×667 ; activation, raccourcis,
navigation, aperçu, /help, envoi, reprise et clavier.
Vérification navigateur de la CSP : modules/CSS relatifs chargés, accès au parent
et fetch vers l'API bloqués.

Essais réels Gemma + navigateur sur PS5 et leurs limites :
benchmarks/mia-gent-2026-11-07/rapport.md.

## Finitions du 7 novembre

La marque « mia. » du menu devient « mia.gent » par un glissement/fondu du texte,
avec flèche au survol, si le raccourci agent est activé dans le menu. En mode agent,
le menu affiche les projets ; en conversation, il affiche les conversations.
Le panneau droit PC partage exactement le composant/verre du menu gauche.
Sur mobile, les onglets restent au-dessus du composer, qui reste accessible dans
les trois vues. Titre et noms des modèles partagent BarName et ses métriques Newsreader.
Premier prompt sans projet : nom court dérivé localement du prompt, création puis
lancement. Aucun appel de modèle pour fabriquer ce nom. /help marche sans projet.

Une précision envoyée pendant une tâche reçoit HTTP 202 et reste dans inbox
(table ajoutée uniquement dans agent.sqlite, pas mia.db), jusqu'à sa lecture par
la boucle avant l'appel suivant. L'historique et l'accusé de lecture sont écrits
atomiquement. Réception aussi vérifiée avant de conclure et après le navigateur.
Un appel de modèle en cours conserve son contexte jusqu'à sa fin ; il n'est pas
possible d'injecter dans les tokens déjà calculés. 8 précisions en attente maximum.
Stop annule aussi les précisions non lues ; un redémarrage les conserve pour une
reprise explicite. Les précisions lues restent visibles dans les anciennes tâches.
Le prompt demande une annonce brève de la prochaine action et des points d'étape ;
l'interface affiche les véritables outils et chemins, sans publier la réflexion interne.

## Uniformisation et transitions — 7 novembre, deuxième retour

Les contrôles de titre utilisent `button.bar-button` dans app.css ; les deux
modes partagent aussi `textarea.composer-input`, resizeComposer() et
`--composer-bottom`. La saisie grandit jusqu'à 200 px et reste bornée par la
hauteur visible quand le clavier est ouvert. Les marges du composer et de la
rangée projet mobile suivent celles du header.

Dernière disposition mobile demandée par Tao : projet + PS5 à gauche, discussion /
aperçu / activité à sa droite. Cela remplace les onglets au-dessus de la saisie.
Un nom long se tronque ; le choix du projet affiche son nom complet.
Sans projet, la saisie se centre au repos et rejoint le clavier au focus.
L'inset inférieur de sécurité n'est pas ajouté une deuxième fois au clavier.

L'ouverture du sélecteur et son contenu sont deux états distincts : fermer
conserve modèle/réflexion jusqu'à la fin de l'animation, sans afficher l'autre vue.
La marque mia./mia.gent utilise deux libellés CSS, avec un seul actif/accessible,
un fondu/glissement réversible et une largeur mesurée selon la police réelle.

La bascule affiche directement la géométrie de destination, y compris sur PC.
Le titre fait un fondu de 160 ms avec un déplacement de 3 px. Le retour vers
l’agent attend le projet pour afficher la saisie à sa position finale.
Les menus ancrés suivent la géométrie de leurs ancêtres via ResizeObserver.
