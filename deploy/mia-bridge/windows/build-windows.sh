#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DIST_DIR="$(cd "$SCRIPT_DIR/.." && pwd)/dist"
STAGE="$SCRIPT_DIR/build/MiaBridge-Windows"

rm -rf "$SCRIPT_DIR/build"
mkdir -p "$STAGE" "$DIST_DIR"
cp "$SCRIPT_DIR/MiaBridge.ps1" "$SCRIPT_DIR/MiaBridge.cmd" "$STAGE/"
cat > "$STAGE/LISEZ-MOI.txt" <<'TXT'
Mia.bridge pour Windows (v2.1.0)
================================
Aucune installation de Python ni terminal requis.

1. Double-cliquez sur MiaBridge.cmd.
2. Mia est détecté automatiquement sur le réseau local.
3. Dans Mia -> Réglages -> Mia.bridge, cliquez sur « Générer un code »
   puis saisissez le code à 6 caractères dans Mia.bridge.
TXT

rm -f "$DIST_DIR/MiaBridge-Windows.zip"
(cd "$SCRIPT_DIR/build" && /usr/bin/zip -rq "$DIST_DIR/MiaBridge-Windows.zip" "MiaBridge-Windows")
ls -lh "$DIST_DIR/MiaBridge-Windows.zip"
echo "OK : $DIST_DIR/MiaBridge-Windows.zip"
