#!/bin/bash
# Optional companion to deployer.sh: installs task-specific running-image cancellation.
# Requires Tao's explicit approval for the image service update/restart.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${PS5:?Définir PS5=utilisateur@serveur}"
candidate_sha=$(shasum -a 256 tools/ps5-image-server | awk '{print $1}')
scp -q tools/ps5-image-server "$PS5:/tmp/mia-ps5-image-server-stop"
ssh "$PS5" bash -s -- "$candidate_sha" <<'REMOTE'
set -euo pipefail
candidate_sha=$1
current_sha=$(sha256sum /usr/local/bin/ps5-image-server | awk '{print $1}')
if [[ "$current_sha" == "$candidate_sha" ]]; then
    echo "service d'images déjà à jour"
    exit 0
fi
if [[ "$current_sha" != 8b7abff71a9c9a60a9b600b8c4e7c23f3dc4cdd37724ef8bf3aa9076d3505563 ]]; then
    echo "refus : le serveur d'images a changé depuis la version relue" >&2
    exit 1
fi
python3 - <<'PY'
import json, urllib.request
with urllib.request.urlopen('http://127.0.0.1:7861/sdapi/v1/progress', timeout=5) as response:
    count = json.load(response)['state']['job_count']
if count:
    raise SystemExit('refus : un dessin est encore en cours')
PY
backup="/usr/local/bin/ps5-image-server.before-stop-$(date +%Y%m%d-%H%M%S)"
sudo -n cp -p /usr/local/bin/ps5-image-server "$backup"
restore() {
    echo "échec : restauration du service d'images précédent" >&2
    sudo -n install -m 755 "$backup" /usr/local/bin/ps5-image-server
    sudo -n systemctl restart ps5-image.service
}
trap restore ERR
sudo -n install -m 755 /tmp/mia-ps5-image-server-stop /usr/local/bin/ps5-image-server
sudo -n systemctl restart ps5-image.service
for attempt in $(seq 1 30); do
    if python3 - <<'PY'
import json, urllib.request
try:
    with urllib.request.urlopen('http://127.0.0.1:7861/mia/capabilities', timeout=2) as response:
        assert json.load(response).get('cancel_running') is True
except Exception:
    raise SystemExit(1)
PY
    then
        echo "service d'images prêt ; sauvegarde : $backup"
        exit 0
    fi
    sleep 1
done
false  # ERR trap restores the previous script if readiness never succeeds
REMOTE
