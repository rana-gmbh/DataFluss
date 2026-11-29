#!/bin/sh
# A quick local build of the macOS app for trying changes: no notarization, no disk image, no update feed,
# no GitHub workflow. Writes client/release/test/DataFluss Test.app; `--open` starts it afterwards.
#
# It is a separate app, "DataFluss Test" (de.rana.datafluss.test), with its own databases folder
# (~/Library/Application Support/de.rana.datafluss.test). The installed DataFluss and its databases are
# never touched, so a migration in the test build cannot put them ahead of their server. It does not look
# for updates by itself.
#
# Signed with the Developer ID when it is in the login Keychain, else ad hoc; either way it runs on this
# Mac only (not notarized). For a release use release-macos.sh.
# The steps "Sidecar into the app" and "Signing" follow release-macos.sh: change both together.
set -e
cd "$(dirname "$0")/.."
OPEN=
[ "$1" = "--open" ] && OPEN=1
ID=de.rana.datafluss.test
NAME="DataFluss Test"
IDENTITY=${CODESIGN_IDENTITY:-"Developer ID Application: Rana GmbH (D6P24X5377)"}
TIMESTAMP=--timestamp=none  # no round trip to Apple's timestamp server; only notarization needs it
if ! security find-identity -v -p codesigning | grep -qF "\"$IDENTITY\""; then
  echo "No \"$IDENTITY\" in the Keychain: signing ad hoc."
  IDENTITY=-
fi
OUT=client/release/test
APP="client/shell/src-tauri/target/release/bundle/macos/$NAME.app"
export PATH="/opt/homebrew/opt/rustup/bin:$HOME/.cargo/bin:$PATH"
START=$(date +%s)

step() { printf '\n== %s\n' "$*"; }

step "Sidecar"
for attempt in 1 2 3 4 5; do
  rm -rf client/dist/schule-sidecar 2>/dev/null && [ ! -e client/dist/schule-sidecar ] && break
  sleep 1
done
if [ "$IDENTITY" = - ]; then client/build-sidecar.sh; else CODESIGN_IDENTITY="$IDENTITY" client/build-sidecar.sh; fi

step "Sparkle"
client/fetch-sparkle.sh

step "App"
rm -rf "$APP"
(cd client/shell && { [ -d node_modules ] || npm ci --silent; } &&
  npx tauri build --bundles app --config "{\"identifier\": \"$ID\", \"productName\": \"$NAME\"}")

step "Sidecar into the app"
SIDECAR="$APP/Contents/Resources/sidecar"
rm -rf "$SIDECAR"
rsync -a --exclude .DS_Store client/dist/schule-sidecar/ "$SIDECAR/"
# The app's name has a space, so no for loop over find's output.
find "$SIDECAR" -name "*.framework" -type d -prune -exec codesign --force $TIMESTAMP --options runtime --sign "$IDENTITY" {} +

step "No automatic update checks"
/usr/libexec/PlistBuddy -c "Set :SUEnableAutomaticChecks false" "$APP/Contents/Info.plist"

step "Signing"
FW="$APP/Contents/Frameworks/Sparkle.framework"
rm -rf "$FW/Versions/B/XPCServices" "$FW/XPCServices"
codesign --force $TIMESTAMP --options runtime --sign "$IDENTITY" "$FW/Versions/B/Autoupdate"
codesign --force $TIMESTAMP --options runtime --sign "$IDENTITY" "$FW/Versions/B/Updater.app"
codesign --force $TIMESTAMP --options runtime --sign "$IDENTITY" "$FW"
codesign --force $TIMESTAMP --options runtime --sign "$IDENTITY" "$APP"
codesign --verify --strict --deep "$APP"

step "Done in $(( ($(date +%s) - START) / 60 )) min"
mkdir -p "$OUT"
osascript -e "if application \"$NAME\" is running then tell application \"$NAME\" to quit" >/dev/null 2>&1 || true
rm -rf "$OUT/$NAME.app"
ditto "$APP" "$OUT/$NAME.app"
echo "$PWD/$OUT/$NAME.app"
[ -n "$OPEN" ] && open "$OUT/$NAME.app"
exit 0
