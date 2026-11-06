# Consignes de Mia (prompts)

La consigne envoyée au modèle est assemblée par `mia/prompts.py` :

1. `models/<modèle>.<langue>.md` : présentation du modèle choisi (le Mao, Mao code). Le Mia.ou n'en a pas besoin.
2. `people/<prénom>.md` : qui est la personne et comment lui parler. Ce fichier est dans sa langue (japonais pour un compte configuré en japonais).
3. `common.<langue>.md` : la date du jour, le modèle utilisé, les règles d'exactitude.

Variables remplacées dans les fichiers :
- `{{DATE}}` : la date du jour, heure de Paris ;
- `{{MODEL}}` : le nom et le moteur du modèle ;
- `{{WHO}}` : le prénom ;
- `{{MENU}}` : les modèles texte que la personne peut choisir maintenant (`famille.toml` et ses réglages), avec `about`, le contexte et la vitesse indicative. Les modèles d'images n'y sont pas tant que le dessin n'est pas branché.

Les instructions des outils (recherche web, devis, mails, papiers, démarches…) seront ajoutées par chaque outil quand il sera branché (lots 4 à 6). Elles ne sont pas ici, pour que le modèle n'essaie pas d'appeler un outil absent. Les textes d'origine restent dans `src/llm/owui_models.py`.
