#!/bin/bash
# Déploie CE dossier (mia-app ou mia-app-sol) sur la PS5 : construit l'interface, envoie le serveur et l'interface,
# relance les instances (relancer.sh attend la fin des réponses en cours et garde la version précédente dans
# /srv/mia-app/.precedente/). Usage : bash tools/deployer.sh
set -euo pipefail
cd "$(dirname "$0")/.."
: "${PS5:?Définir PS5=utilisateur@serveur avant tout déploiement}"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
(cd web && npm run build >/dev/null)
(cd server && uv export --frozen --no-dev --format requirements-txt --no-emit-project > "$T/requirements.txt")
export COPYFILE_DISABLE=1
tar --exclude __pycache__ -C server -czf "$T/srv.tgz" mia prompts famille.toml pyproject.toml uv.lock
tar -C web/dist -czf "$T/web.tgz" .
scp -q "$T/srv.tgz" "$T/web.tgz" "$T/requirements.txt" "$PS5:/tmp/"
ssh "$PS5" 'set -euo pipefail; cd /srv/mia-app && rm -rf web.new && mkdir web.new && tar xzf /tmp/web.tgz -C web.new && rm -rf web && mv web.new web && tar xzf /tmp/srv.tgz -C server && cp /tmp/requirements.txt claude-mia-requirements.txt && bash relancer.sh'
echo "déployé : $(git rev-parse --short HEAD)$(git status --short | grep -q . && echo ' + modifications non committées' || true)"
