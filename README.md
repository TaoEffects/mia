# Mia

Mia est un assistant familial auto-hébergé sur une PS5 sous Linux. Les modèles tournent avec **llama.cpp**, sur le GPU via Vulkan. L’interface est disponible en français et en japonais, sur ordinateur et téléphone (PWA). Ce dépôt souvenir ne contient pas de captures d’écran.

Le serveur **FastAPI + SQLite** gère les comptes, les conversations et la file des modèles. L’interface **Svelte 5 + TypeScript** est compilée en fichiers statiques servis par FastAPI. Les outils ajoutent recherche Internet (SearXNG), lecture de documents et OCR, images (FLUX), papiers privés, PDF, devis et mails avec confirmation avant envoi. Ces services et leurs modèles s’installent séparément ; ils ne sont pas fournis ici.

## Essayer en local

Prérequis : Python 3.14+, [uv](https://docs.astral.sh/uv/) et Node.js avec npm. Depuis la racine :

```bash
(cd server && uv sync --frozen)
(cd web && npm ci && npm run build)
cd server
export MIA_FAMILY="$PWD/famille.exemple.toml"
export MIA_LOGIN_DOMAIN=example.org
export MIA_DB=../data/dev.db
uv run --frozen python -m mia.dev_seed
MIA_WEB_DIR=../web/dist MIA_LLM=fake uv run --frozen uvicorn mia.main:app --host 127.0.0.1 --port 8765
```

Ouvrir `http://127.0.0.1:8765`. Les comptes fictifs et leurs mots de passe aléatoires sont indiqués dans `data/dev-credentials.txt` : le premier compte est administrateur. `MIA_DEV_JA_LOGIN=mika` choisit le compte de démonstration japonais. Ne jamais versionner ces identifiants ni réutiliser cette base pour de vraies données.

`MIA_FAMILY` choisit le fichier de famille ; sans variable, le serveur lit `server/famille.toml` s’il existe, sinon `server/famille.exemple.toml`. `MIA_LOGIN_DOMAIN` complète les connexions par prénom ; sinon le domaine de la première adresse configurée est utilisé. Les réglages sont lus au démarrage. La configuration ne crée pas de compte.

## Sur la PS5

Pour les vrais modèles : `MIA_LLM=router`, `MIA_ROUTER_URL=http://127.0.0.1:8080`, `MIA_QUEUE_URL=http://127.0.0.1:8081` et `MIA_LLM_KEY_FILE=/chemin/prive/api-key`. `MIA_SEARX_URL`, `MIA_IMAGE_URL` et `MIA_OCR_ENGINE` règlent les services annexes. `MIA_DB` choisit la base et `MIA_WEB_DIR` l’interface compilée.

`deploy/relancer.sh` est le script de relance de l’installation existante : il attend les réponses et dessins, vérifie les services et conserve la version précédente. Il attend un dossier `server/`, un dossier `web/` déjà compilé, un environnement `.venv/` et `data/`. Variables : `MIA_APP` (défaut `/srv/mia-app`), `PORT_TAO` (3000), `PORT_TESTS` (3002), `IMAGE_URL`, `IMAGE_LOCK`, `STOP_WAIT`. Les variables `MIA_*` de configuration sont héritées par les serveurs ; utiliser des chemins absolus.

`PS5=utilisateur@serveur bash tools/deployer.sh` construit puis **envoie** le code par SSH à cette installation dans `/srv/mia-app` et appelle son `relancer.sh`. Ce script suppose un `server/famille.toml` privé déjà préparé dans la copie de travail. Ce n’est pas un installateur initial ; relire les scripts avant utilisation.

Les consignes personnelles sont facultatives (`server/prompts/people/<login>.md`). Pour de vrais devis, configurer `MIA_PDF_FOOTER_FILE` vers un fichier JSON privé contenant une liste de lignes d’identité et de coordonnées, ainsi que `MIA_PDF_LOGO` vers le logo privé. Sans cette configuration, les PDF portent un pied de page **fictif**, impropre à une facture réelle.

## Confidentialité et export

L’inférence et le stockage sont locaux ; chaque compte a ses fichiers privés. La recherche web, la lecture de sites et les mails établissent des connexions externes lorsqu’ils sont utilisés. Ne pas exposer directement le serveur à Internet. Derrière un accès HTTPS, activer `MIA_SECURE_COOKIES=1`.

Pour le dépôt GitHub **privé**, exporter une révision relue avec `git archive`, puis appliquer `EXPORT-EXCLURE.txt` à l’extraction (motifs de chemins pour `tar --exclude-from`). **`git archive` seul n’applique pas cette liste**, et `.gitignore` ne retire pas les fichiers déjà suivis. Ne pas pousser l’historique existant. Vérifier le contenu final avant tout envoi : aucune base, clé, consigne personnelle, identité d’entreprise ou journal. L’export conserve la famille fictive et les tests indépendants des données privées.

## Crédits

Créé par **Tao**, avec **Claude d’Anthropic** pour la conception et le design, et **ChatGPT « Sol »** pour une partie du développement et les relectures.

Modèles personnels : `prompt_file = "projet.md"` dans une table de modèle charge des instructions privées depuis `prompts/` à côté de la base (`data/prompts/` par défaut), configurable par `MIA_PROMPTS_DIR`. Chemins absolus et sorties de ce dossier (liens compris) refusés ; fichier absent ou illisible : modèle masqué et avertissement au démarrage. Réserver son identifiant aux modèles de la personne concernée, hors `defaults`. `temperature` est facultative (0 à 2). Ne jamais versionner ces fichiers ; exclure aussi tout dossier privé choisi via la variable de tout export. Les règles et outils de Mia restent prioritaires.
