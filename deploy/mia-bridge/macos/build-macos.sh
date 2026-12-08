#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DIST_DIR="$(cd "$SCRIPT_DIR/.." && pwd)/dist"
BUILD_DIR="$SCRIPT_DIR/build"
APP_DIR="$BUILD_DIR/Mia Bridge.app"

rm -rf "$BUILD_DIR"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources" "$DIST_DIR"

echo "Compilation de Mia Bridge.app (Swift natif macOS)..."
/usr/bin/swiftc -O \
    -framework Cocoa \
    -framework CryptoKit \
    "$SCRIPT_DIR/MiaBridge.swift" \
    -o "$APP_DIR/Contents/MacOS/MiaBridge"

cat > "$APP_DIR/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>fr</string>
    <key>CFBundleExecutable</key>
    <string>MiaBridge</string>
    <key>CFBundleIdentifier</key>
    <string>local.mia.bridge</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>Mia Bridge</string>
    <key>CFBundleDisplayName</key>
    <string>Mia Bridge</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>2.1.0</string>
    <key>CFBundleVersion</key>
    <string>210</string>
    <key>LSMinimumSystemVersion</key>
    <string>13.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsLocalNetworking</key>
        <true/>
        <key>NSAllowsArbitraryLoads</key>
        <true/>
    </dict>
    <key>CFBundleURLTypes</key>
    <array>
        <dict>
            <key>CFBundleURLName</key>
            <string>Mia Bridge Pairing</string>
            <key>CFBundleURLSchemes</key>
            <array>
                <string>miabridge</string>
            </array>
        </dict>
    </array>
</dict>
</plist>
PLIST

# Ad-hoc signature so macOS accepts the bundle cleanly
codesign --force --deep --sign - "$APP_DIR" >/dev/null 2>&1 || true

rm -f "$DIST_DIR/MiaBridge-macOS.zip"
(cd "$BUILD_DIR" && /usr/bin/ditto -c -k --sequesterRsrc --keepParent "Mia Bridge.app" "$DIST_DIR/MiaBridge-macOS.zip")
ls -lh "$DIST_DIR/MiaBridge-macOS.zip"
echo "OK : $DIST_DIR/MiaBridge-macOS.zip"
