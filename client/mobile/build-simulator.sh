#!/bin/sh
# Builds DataFluss for the iOS Simulator (Apple Silicon) and, with --run, installs and starts it on the
# booted Simulator. Unlike `npx tauri ios build`, it does not need a Simulator runtime of the same version as
# Xcode's SDK: it builds the Rust library with cargo and the app with xcodebuild.
#   client/mobile/build-simulator.sh [--run]
# With several Simulators booted, name one: SIMULATOR=<name or UDID> client/mobile/build-simulator.sh --run
set -e
# Rust from rustup, also when its toolchain is not on the PATH (no ~/.cargo/bin).
if ! command -v cargo >/dev/null 2>&1; then
  for dir in "$HOME/.cargo/bin" "$HOME"/.rustup/toolchains/stable-*/bin; do
    [ -x "$dir/cargo" ] && PATH="$dir:$PATH" && break
  done
fi
export PATH LANG="${LANG:-en_US.UTF-8}"
cd "$(dirname "$0")/src-tauri"
# As in project.yml, so that C parts of crates do not target a newer iOS than the app.
export IPHONEOS_DEPLOYMENT_TARGET=16.0
cargo build --lib --target aarch64-apple-ios-sim --features tauri/custom-protocol
mkdir -p gen/apple/Externals/arm64/debug
cp target/aarch64-apple-ios-sim/debug/libdatafluss_mobile_lib.a gen/apple/Externals/arm64/debug/libapp.a
cd gen/apple
xcodegen generate --quiet
xcodebuild -quiet -project datafluss-mobile.xcodeproj -scheme datafluss-mobile_iOS -configuration debug \
  -sdk iphonesimulator -destination "generic/platform=iOS Simulator" -derivedDataPath build/sim \
  DATAFLUSS_RUST_PREBUILT=1 build
app="$PWD/build/sim/Build/Products/debug-iphonesimulator/DataFluss.app"
echo "$app"
if [ "$1" = "--run" ]; then
  xcrun simctl install "${SIMULATOR:-booted}" "$app"
  xcrun simctl launch --terminate-running-process "${SIMULATOR:-booted}" com.rana-gmbh.datafluss
fi
