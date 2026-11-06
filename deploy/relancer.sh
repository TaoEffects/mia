#!/bin/bash
# Installs the code sent to the PS5 (claude-mia-server.tgz, claude-mia-web.tgz, claude-mia-requirements.txt, all
# optional) and restarts the two test instances of the new app:
#   Tao, home network : 0.0.0.0:$PORT_TAO (3000, ia.local)   data/mia.db  (real accounts)
#   Claude's tests    : 127.0.0.1:$PORT_TESTS data/essai.db (dev-* accounts)
# Open WebUI is not touched.
#
# Safety (Sol's review of d13c29f):
# - every failure stops the script (set -euo pipefail, curl -f, pip checked) — nothing is announced as done
#   unless both instances answer;
# - the new version is prepared and checked (files, dependencies, `import mia.main`) in a separate folder BEFORE
#   the running one is touched; the running one is kept aside and comes back automatically if the new one does
#   not answer;
# - new dependencies go into a separate environment, prepared and checked aside; the running one is kept and
#   comes back with the previous version (Sol's review of c3766e9, P2-1);
# - stopping: the exact processes are listed and sent SIGTERM only. uvicorn then refuses new requests and lets
#   the open answers end, and the app waits for its drawings in progress to be confirmed over
#   (mia.main.finish_background_work) before exiting. This script waits for that, never forces it (STOP_WAIT), and
#   replaces nothing until the instances are gone (P2-2). The image-server check before is only a quick refusal;
#   an instance that does not say it waits for its drawings (/api/health: older code, or not answering) is never
#   stopped by this script (Sol's counter-review of c5212e1).
#
# Settings for a test copy: MIA_APP, PORT_TAO, PORT_TESTS, IMAGE_URL, IMAGE_LOCK, STOP_WAIT.
set -euo pipefail
umask 077


APP=${MIA_APP:-/srv/mia-app}
PORT_TAO=${PORT_TAO:-3000}  # lot 9 (06/11) : Mia remplace Open WebUI sur :3000 ; Open WebUI en secours sur :3010
PORT_TESTS=${PORT_TESTS:-3002}
IMAGE_URL=${IMAGE_URL:-http://127.0.0.1:7861}
IMAGE_LOCK=${IMAGE_LOCK:-/run/ps5-image/generating}
STOP_WAIT=${STOP_WAIT:-1800}  # seconds left to the instances to end their answers and drawings
cd "$APP"
if [[ -d "$APP/data" ]]; then
  chmod 700 "$APP/data"
  find "$APP/data" -type d -exec chmod 700 {} +
  find "$APP/data" -type f -exec chmod 600 {} +
fi

say() { echo "relancer : $*"; }
die() { echo "relancer : ÉCHEC : $*" >&2; exit 1; }

instances() { pgrep -f "uvicorn mia.main:app --host [0-9.]+ --port ($PORT_TAO|$PORT_TESTS)\b" || true; }

start() {  # $1 = folder holding server/ and web/
  # Each instance: a subshell whose output is redirected as a whole and which becomes uvicorn (exec), so no
  # intermediate shell stays behind holding the caller's terminal (an ssh session would never end).
  local dir=$1
  (cd "$dir/server" && exec nohup env MIA_DB="$APP/data/mia.db" MIA_WEB_DIR="$dir/web" MIA_LLM=router \
      MIA_LLM_KEY_FILE="$APP/data/api-key" "$APP/.venv/bin/python" -m uvicorn mia.main:app \
      --host 0.0.0.0 --port "$PORT_TAO") > "$APP/data/server-tao.log" 2>&1 < /dev/null &
  (cd "$dir/server" && exec nohup env MIA_DB="$APP/data/essai.db" MIA_WEB_DIR="$dir/web" MIA_LLM=router \
      MIA_LLM_KEY_FILE="$APP/data/api-key" MIA_LOG_LEVEL=DEBUG "$APP/.venv/bin/python" -m uvicorn mia.main:app \
      --host 127.0.0.1 --port "$PORT_TESTS") > "$APP/data/server.log" 2>&1 < /dev/null &
}

answering() {  # both instances answer within 20 s
  for _ in $(seq 20); do
    if curl -fsS -o /dev/null "http://127.0.0.1:$PORT_TAO/" && curl -fsS -o /dev/null "http://127.0.0.1:$PORT_TESTS/"; then
      return 0
    fi
    sleep 1
  done
  return 1
}

drains() {  # every running instance says it waits for its drawings when stopped (/api/health, c5212e1 and later)
  local port
  for port in "$PORT_TAO" "$PORT_TESTS"; do
    pgrep -f "uvicorn mia.main:app --host [0-9.]+ --port $port\b" > /dev/null || continue  # not running: nothing to wait for
    curl -fs --max-time 5 "http://127.0.0.1:$port/api/health" \
      | python3 -c "import sys, json; sys.exit(json.load(sys.stdin).get('stop') != 'waits')" 2>/dev/null || return 1
  done
}

stop() {  # SIGTERM only: each instance ends its answers and drawings first (see the header); never forced
  local pids waited=0
  pids=$(instances)
  [ -z "$pids" ] && return 0
  say "arrêt des instances (elles finissent d'abord leurs réponses et dessins) : $(echo $pids)"
  kill -TERM $pids
  while [ -n "$(instances)" ]; do
    [ "$waited" -ge "$STOP_WAIT" ] && die "instances toujours en train de finir après $STOP_WAIT s (l'arrêt est demandé, elles s'arrêteront d'elles-mêmes) : rien n'a été remplacé ; relancer ce script une fois qu'elles sont arrêtées"
    [ $((waited % 30)) -eq 29 ] && say "encore en train de finir… ($waited s)"
    sleep 1
    waited=$((waited + 1))
  done
}

# ---------------------------------------------------------------- 1. prepare and check the new version
STAGE=$(mktemp -d "$APP/.nouvelle.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT
cp -a server web "$STAGE/"
if [ -f claude-mia-server.tgz ]; then
  rm -rf "$STAGE/server"
  tar -xzf claude-mia-server.tgz -C "$STAGE" 2>/dev/null || die "archive du serveur illisible"
fi
if [ -f claude-mia-web.tgz ]; then
  rm -rf "$STAGE/web" && mkdir "$STAGE/web"
  tar -xzf claude-mia-web.tgz -C "$STAGE/web" --strip-components=1 2>/dev/null || die "archive de l'interface illisible"
fi
[ -f "$STAGE/server/mia/main.py" ] && [ -f "$STAGE/server/famille.toml" ] && [ -f "$STAGE/web/index.html" ] \
  || die "nouvelle version incomplète"
PYTHON="$APP/.venv/bin/python"
if [ -f claude-mia-requirements.txt ] && ! cmp -s claude-mia-requirements.txt requirements.txt; then
  say "nouvelles dépendances : environnement séparé, installation vérifiée par empreinte"
  python3 -m venv "$STAGE/.venv" || die "création de l'environnement"
  "$STAGE/.venv/bin/python" -m pip install -q --disable-pip-version-check --require-hashes \
    -r claude-mia-requirements.txt || die "installation des dépendances (l'environnement en service n'a pas changé)"
  PYTHON="$STAGE/.venv/bin/python"
fi
(cd "$STAGE/server" && "$PYTHON" -c "import mia.main") || die "la nouvelle version ne s'importe pas"
[ -f data/api-key ] || sudo install -m 600 -o "$(id -un)" -g "$(id -gn)" /srv/llm/api-key data/api-key

# ---------------------------------------------------------------- 2. nothing running on the GPU
if [ -e "$IMAGE_LOCK" ]; then die "un dessin est en cours ($IMAGE_LOCK) : relance refusée, réessayer après"; fi
jobs=$(curl -fs --max-time 5 "$IMAGE_URL/sdapi/v1/progress" \
       | python3 -c "import sys, json; print(json.load(sys.stdin)['state']['job_count'])" 2>/dev/null) \
  || die "serveur d'images injoignable : impossible de vérifier qu'aucun dessin n'est en cours"
[ "$jobs" = "0" ] || die "$jobs dessin(s) en cours sur le serveur d'images : relance refusée, réessayer après"
# The check above is only a quick refusal: a drawing may start right after it. What makes stopping safe is each
# instance waiting for its own drawings (see the header); one that does not say it does is not stopped here.
drains || die "une instance en service ne dit pas attendre ses dessins avant de s'arrêter (ancienne version, ou elle ne répond pas sur /api/health) : relance refusée ; l'arrêter à la main quand aucun dessin n'est en cours, puis relancer"

# ---------------------------------------------------------------- 3. switch, with the previous version kept aside
stop
rm -rf .precedente && mkdir .precedente && mv server web .precedente/
mv "$STAGE/server" "$STAGE/web" .
if [ -d "$STAGE/.venv" ]; then mv .venv .precedente/.venv && mv "$STAGE/.venv" .venv; fi
start "$APP"
if ! answering; then
  say "la nouvelle version ne répond pas : retour à la précédente"
  stop
  rm -rf server web && cp -a .precedente/server .precedente/web .
  if [ -d .precedente/.venv ]; then rm -rf .venv && mv .precedente/.venv .venv; fi
  start "$APP"
  answering || die "même la version précédente ne répond pas (voir data/server-tao.log)"
  die "nouvelle version refusée (voir data/server-tao.log), version précédente relancée"
fi
rm -f claude-mia-server.tgz claude-mia-web.tgz
[ -f claude-mia-requirements.txt ] && mv claude-mia-requirements.txt requirements.txt
say "Tao (:$PORT_TAO) et essais (:$PORT_TESTS) répondent ; version précédente gardée dans .precedente/"
