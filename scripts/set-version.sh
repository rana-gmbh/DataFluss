#!/bin/sh
# Sets the DataFluss version everywhere it is written: VERSION (server, sidecar, modules),
# tauri.conf.json and Cargo.toml (the desktop app, client/shell, and the iPhone and iPad app, client/mobile),
# and the iOS project (client/mobile/src-tauri/gen/apple). The release workflows refuse a tag that differs.
#   scripts/set-version.sh 0.4.0
set -e
cd "$(dirname "$0")/.."
version="$1"
echo "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || { echo "Usage: scripts/set-version.sh X.Y.Z" >&2; exit 1; }
printf '%s\n' "$version" > VERSION
python3 - "$version" <<'PY'
import json, re, sys
from pathlib import Path
version = sys.argv[1]
for app, crate in (("client/shell", "schulverwaltung"), ("client/mobile", "datafluss-mobile")):
    conf = Path(f"{app}/src-tauri/tauri.conf.json")
    data = conf.read_text()
    conf.write_text(re.sub(r'("version":\s*")[^"]+(")', rf"\g<1>{version}\g<2>", data, count=1))
    assert json.loads(conf.read_text())["version"] == version
    for name in (f"{app}/src-tauri/Cargo.toml", f"{app}/src-tauri/Cargo.lock"):
        path = Path(name)
        text = path.read_text()
        if name.endswith(".toml"):
            text = re.sub(r'(?m)^(version = ")[^"]+(")', rf"\g<1>{version}\g<2>", text, count=1)
        else:
            text = re.sub(rf'(name = "{crate}"\nversion = ")[^"]+(")', rf"\g<1>{version}\g<2>", text, count=1)
        path.write_text(text)
# The iOS app: `tauri ios build` writes these itself, client/mobile/build-simulator.sh does not.
apple = Path("client/mobile/src-tauri/gen/apple")
project = apple / "project.yml"
text = project.read_text()
text = re.sub(r"(CFBundleShortVersionString: )\S+", rf"\g<1>{version}", text, count=1)
text = re.sub(r'(CURRENT_PROJECT_VERSION: )"[^"]*"', rf'\g<1>"{version}"', text, count=1)
project.write_text(text)
plist = apple / "datafluss-mobile_iOS/Info.plist"
text = plist.read_text()
# CFBundleVersion is $(CURRENT_PROJECT_VERSION), the build number.
text = re.sub(r"(<key>CFBundleShortVersionString</key>\s*<string>)[^<]*(</string>)", rf"\g<1>{version}\g<2>", text, count=1)
plist.write_text(text)
PY
echo "Version $version in VERSION, tauri.conf.json, Cargo.toml, Cargo.lock and the iOS project"
