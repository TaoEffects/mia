# Contrat entre l'interface et le serveur (lot 1)

Toutes les routes sont sous `/api`. Réponses en JSON, sauf l'envoi d'un message (flux SSE).

## Règles communes

- **Session** : cookie `mia_session`, avec ces propriétés :
  - HttpOnly, SameSite=Lax, valable 365 jours ;
  - Secure seulement si `MIA_SECURE_COOKIES=1`, c'est-à-dire derrière HTTPS ;
  - la base ne garde que le sha256 du jeton.
- **Protection intersites** : chaque POST/PUT/PATCH/DELETE doit porter l'en-tête `X-Mia: 1`. Sans lui, le serveur répond 403.
- **Erreurs** : `401` = pas connecté ; `404` = conversation inexistante **ou appartenant à quelqu'un d'autre** (même réponse dans les deux cas) ; `400` = requête invalide ; `403` = en-tête `X-Mia` manquant.
- **Mot de passe** : plus de 72 octets (limite de bcrypt, et règle d’Open WebUI à l’inscription) → 401, comme un mot de passe faux.

## Routes

| Méthode | Chemin | Corps | Réponse |
|---|---|---|---|
| POST | `/api/login` | `{login, password}` (`login` = prénom ou e-mail ; « lina » devient `lina@example.org`) | `User` et cookie |
| POST | `/api/logout` | — | `{ok}` ; la session est supprimée côté serveur |
| GET | `/api/me` | — | `User` |
| GET | `/api/chats` | — | `[{id, title, updated_at}]`, la plus récente d'abord |
| POST | `/api/chats` | `{title?}` | `{id, title, updated_at}` |
| GET | `/api/chats/{id}` | — | `{id, title, current_id, messages: Message[]}` |
| DELETE | `/api/chats/{id}` | — | `{ok}` |
| POST | `/api/chats/{id}/messages` | `{content, parent_id?, model?, options?: {internet, reflexion}}` | flux SSE (voir plus bas) |
| GET | `/api/settings` | — | `Settings` (seulement ce que la personne a le droit d'avoir) |
| PUT | `/api/settings` | morceau de `{features: {nom: bool}, web_mode, extra_models: {id: bool}, model}` | `Settings` ; 403 si non permis, 400 si invalide, 422 si réglage inconnu |
| GET | `/api/models` | — | `[{id, name, kind, state}]` du menu de la personne ; `state` = `asleep` / `loading` / `ready` |
| POST | `/api/models/{id}/load` | — | `{state}` ; lance le chargement (préchargement du menu) ; `waiting` si quelqu'un utilise l'IA (rien n'est chargé) ; 404 si hors du menu |

Types :
- `User = {id, name, email, role: "admin"|"user", locale: "fr-FR"|"ja-JP", color, fill, on_color}` (couleurs de `famille.toml`)
- `Settings = {features: {web?, reflexion?, images?, pdf?, mail?, files?, photos?: bool}, web_mode: "button"|"auto", extra_models: [{id, name, on}], menu: [{id, name, kind: "text"|"image"}], model}`
- `Message = {id, parent_id, role: "user"|"assistant", content, model, status: "done"|"partial"|"error", created_at, sources: [{title, url}]}`

**Arbre des messages** : chaque message pointe vers son parent. Une conversation peut donc avoir des branches, par exemple quand on modifie une ancienne question. La branche affichée va de la racine jusqu'à `current_id`.

Si `parent_id` est omis, la réponse se place après `current_id`. S'il est donné, il doit appartenir à la même conversation, sinon le serveur répond 400. Le titre est fixé au premier message (ses 40 premiers caractères) ; un titre généré par le modèle viendra plus tard.

## Flux d'une réponse (`text/event-stream`)

Une ligne `data: {json}` par événement, suivie d'une ligne vide :

| type | champs | sens |
|---|---|---|
| `start` | `user_message_id`, `assistant_message_id` | ids définitifs des deux messages |
| `status` | `code: "waiting"` | une autre demande utilise l'IA : on attend son tour (une seule inférence à la fois, `llm.Slot`) |
| `status` | `code: "waking"` | le modèle dort : il se charge avant de répondre |
| `status` | `code: "thinking"` | Réflexion : le modèle réfléchit avant de répondre (son raisonnement n'est pas envoyé) |
| `status` | `code: "searching", query` | Internet : Mia cherche `query` (au plus 3 recherches par réponse) |
| `sources` | `items: [{title, url}]` | les pages trouvées jusqu'ici ; gardées avec la réponse (`Message.sources`) |
| `delta` | `text` | morceau suivant de la réponse |
| `done` | `message_id` | réponse complète, enregistrée en `done` |
| `error` | `message` | échec ; ce qui a été écrit est enregistré en `error` |

Si on arrête la réponse (fermeture de la page ou bouton Arrêter), la connexion est coupée. Le serveur enregistre alors ce qui a été écrit en `partial`.

Le message de réponse existe en base (vide, `partial`) **avant** l’envoi de `start` : son id est donc toujours utilisable comme parent, même si la connexion est coupée avant le premier mot.

Si la conversation est supprimée (depuis un autre onglet) pendant l’attente ou l’écriture, le flux se termine par `error` (`"chat deleted"`), sans rien recréer. Un `error` peut arriver sans `start` si la conversation a disparu avant le début de la réponse. L’interface interdit la suppression pendant une réponse.

## Droits (lot 2)

`server/famille.toml` fixe, par personne : couleur, fonctions permises, modèles du menu, mode Internet par défaut (et éventuellement des modèles supplémentaires). Chacun allume ou éteint ensuite ce qu'il veut dans Réglages. Tout est revérifié à chaque requête :
- modèle hors du menu → 403 ;
- `options.internet` sans la fonction `web` allumée → 403 ;
- `options.reflexion` sans `reflexion` allumée → 403.

Un modèle d'images n'est dans le menu que si la fonction `images` est allumée. En mode Internet `auto`, le serveur considère Internet comme demandé, et c'est le modèle qui décidera (lot 4).

## Modèles et consignes (lot 3)

- `MIA_LLM=router` : les vrais modèles. États et chargement via le routeur llama.cpp (`MIA_ROUTER_URL`, 8080), réponses via la file `ps5-llm-file` (`MIA_QUEUE_URL`, 8081), avec la clé de `MIA_LLM_KEY_FILE`.
- Chaque message part avec les consignes de la personne (`server/prompts/`, voir son README), puis l'historique de la branche qui tient dans le contexte du modèle (`context` dans `famille.toml`). Les réponses arrêtées et vides ne sont pas envoyées au modèle.
- Les réponses sont affichées en Markdown nettoyé (`web/src/lib/markdown.ts`) : pas de script, de style, de formulaire ni d'image extérieure ; les liens s'ouvrent dans un nouvel onglet.

## Internet (lot 4)

- `options.internet` : en mode « bouton », `true` force une recherche au premier tour ; en mode « automatique », le modèle décide (outil `chercher_sur_internet` toujours offert). Sans la fonction `web`, aucun outil n'est offert.
- Le serveur cherche avec le SearXNG de la PS5 (`MIA_SEARX_URL`) et lit les 4 meilleures pages publiques (jamais d'adresse privée ou locale, même après redirection). Il donne au modèle les passages utiles, présentés comme du texte de sites et non comme des instructions.

## Pas encore là

- images, pièces jointes, mail, documents ;
- titre généré, Markdown, appli iPhone (manifest, icônes) ;
- import des conversations ;
- limitation des essais de connexion.

## Mes papiers et rangement en masse (lot 11)

Session et `X-Mia` habituels ; fonction `papiers` requise côté serveur. Toutes les lectures et modifications
sont limitées au propriétaire, y compris pour un administrateur ; les fichiers privés restent `no-store`.

| Méthode | Chemin | Corps / résultat |
|---|---|---|
| GET | `/api/papers?q=…` | métadonnées des papiers privés ; recherche dans le texte et les métadonnées, sans retourner le texte intégral |
| GET | `/api/papers/{file_id}/open` | original privé ouvert en ligne ; téléchargement via `/api/files/{file_id}` |
| DELETE | `/api/papers/{file_id}` | supprime l'entrée et sa copie archivée ; ne supprime pas une éventuelle pièce jointe d'une conversation |
| POST | `/api/papers/imports` | `{file_ids: string[], batch_id?: string}` ; fichiers déjà validés par `/api/files`, réponse `{batch_id, accepted}` |
| GET | `/api/papers/imports` | travaux privés : `{id, batch_id, name, state, error, file_id}`, états `pending/running/done/error` |

20 fichiers par requête de mise en file ; 50 travaux actifs par compte, 200 globalement. Les quotas existants
(20 Mio par fichier, 500 fichiers et 256 Mio par compte, copies comprises) s'appliquent. Historique borné à environ
500 travaux terminés par compte. Les fichiers en attente restent protégés du nettoyage des dépôts abandonnés.

Un worker par base, protégé entre processus, traite un fichier à la fois et attend que le Slot soit libre.
Chaque fichier rend le Slot aux réponses déjà en attente avant le suivant. OCR local partagé avec le lot 6b,
puis modèle texte du menu personnel ; aucun outil sortant n'est offert ni exécuté. Titre, catégorie, date connue
et résumé sont bornés et stockés dans l'index existant. Un classement JSON invalide échoue pour ce fichier seul.

La fermeture de la page n'arrête pas les fichiers déjà mis en file. Au redémarrage serveur, les travaux interrompus
reprennent ; une publication déjà faite est reconnue par son fichier source. L'arrêt normal attend le fichier en
cours et laisse le reste en attente. Une sélection dont l'envoi n'est pas terminé doit être refaite après fermeture.
Scans limités à 4 pages, documents à 60 000 caractères (un document tronqué à l'arrivée est refusé) ; classement
sur les 24 000 premiers caractères au plus, texte archivé conservé en entier dans cette limite. Les erreurs sont des codes publics traduits en français et japonais,
visibles par fichier ; on peut sélectionner à nouveau les fichiers concernés.
