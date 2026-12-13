#!/bin/sh
# Builds DataFluss for the App Store: an archive signed for distribution, exported as an .ipa
# (gen/apple/build/appstore/DataFluss.ipa) or, with --upload, sent to App Store Connect for TestFlight.
#   client/mobile/build-appstore.sh [--upload]
# Each upload needs a higher build number than the last: BUILD_NUMBER, else the date and time
# (2612131745 for 13 December 2026, 17:45). The version is the one of scripts/set-version.sh.
# Signing is automatic, with the team in gen/apple/project.yml. Xcode must be signed in with an Apple account
# of that team (Xcode → Settings → Accounts), or give an App Store Connect API key:
#   ASC_KEY_PATH=/path/AuthKey_ABC123.p8 ASC_KEY_ID=ABC123 ASC_ISSUER_ID=<issuer> client/mobile/build-appstore.sh --upload
# Without a matching Simulator runtime `npx tauri ios build` stops; this builds with cargo and xcodebuild.
set -e
# Rust from rustup, also when its toolchain is not on the PATH (no ~/.cargo/bin).
if ! command -v cargo >/dev/null 2>&1; then
  for dir in "$HOME/.cargo/bin" "$HOME"/.rustup/toolchains/stable-*/bin; do
    [ -x "$dir/cargo" ] && PATH="$dir:$PATH" && break
  done
fi
export PATH LANG="${LANG:-en_US.UTF-8}"
destination=export
[ "$1" = "--upload" ] && destination=upload
cd "$(dirname "$0")/src-tauri"
# As in project.yml, so that C parts of crates do not target a newer iOS than the app.
export IPHONEOS_DEPLOYMENT_TARGET=16.0
cargo build --lib --release --target aarch64-apple-ios --features tauri/custom-protocol
mkdir -p gen/apple/Externals/arm64/release
cp target/aarch64-apple-ios/release/libdatafluss_mobile_lib.a gen/apple/Externals/arm64/release/libapp.a
cd gen/apple
xcodegen generate --quiet

build="${BUILD_NUMBER:-$(date +%y%m%d%H%M)}"
team=$(sed -n 's/^ *DEVELOPMENT_TEAM: *//p' project.yml | head -1)
out=build/appstore
rm -rf "$out"
mkdir -p "$out"
set --
if [ -n "$ASC_KEY_PATH" ]; then
  set -- -authenticationKeyPath "$ASC_KEY_PATH" -authenticationKeyID "$ASC_KEY_ID" -authenticationKeyIssuerID "$ASC_ISSUER_ID"
fi

# Unsigned: signing while archiving would need a development profile, and that a registered device. The
# export signs it for distribution.
xcodebuild -quiet -project datafluss-mobile.xcodeproj -scheme datafluss-mobile_iOS -configuration release \
  -sdk iphoneos -destination "generic/platform=iOS" -archivePath "$out/DataFluss.xcarchive" \
  DATAFLUSS_RUST_PREBUILT=1 CURRENT_PROJECT_VERSION="$build" CODE_SIGNING_ALLOWED=NO archive

cat > "$out/ExportOptions.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>method</key><string>app-store-connect</string>
  <key>destination</key><string>$destination</string>
  <key>teamID</key><string>$team</string>
  <key>signingStyle</key><string>automatic</string>
  <key>uploadSymbols</key><true/>
  <key>manageAppVersionAndBuildNumber</key><false/>
</dict>
</plist>
PLIST

xcodebuild -exportArchive -archivePath "$out/DataFluss.xcarchive" -exportPath "$out" \
  -exportOptionsPlist "$out/ExportOptions.plist" -allowProvisioningUpdates "$@"
if [ "$destination" = upload ]; then
  echo "Build $build sent to App Store Connect; TestFlight shows it once Apple has processed it."
else
  echo "$PWD/$out/DataFluss.ipa (build $build)"
fi
