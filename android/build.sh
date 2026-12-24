#!/usr/bin/env bash
# Build the phone app on Linux and put it where the server serves it (/app/TenForward.apk): the port of build.ps1.
#
#   ANDROID_HOME=/path/to/android-sdk android/build.sh "What is new, in plain words"
#
# TF_KEYSTORE_DIR: the folder with keystore.properties, when that is not this one (a second checkout). Nothing is copied.
# Raise versionCode in app/build.gradle first, or no phone will see an update.
set -euo pipefail
cd "$(dirname "$0")"
NOTES="${1:?usage: build.sh \"what is new\"}"
: "${ANDROID_HOME:?set ANDROID_HOME to the Android SDK}"
KEYS="${TF_KEYSTORE_DIR:-$PWD}"
[ -f "$KEYS/keystore.properties" ] || { echo "no signing key in $KEYS: phones could not install this over the app they have"; exit 1; }

sh ./gradlew --console=plain -PtfKeystoreDir="$KEYS" :app:assembleRelease
apk=app/build/outputs/apk/release/app-release.apk
bt="$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)"
java -jar "$bt/lib/apksigner.jar" verify "$apk"
# what the build wrote down beside this very file, not what build.gradle says now
read -r code name < <(python3 -c 'import json,sys; e = json.load(open(sys.argv[1]))["elements"][0]; print(e["versionCode"], e["versionName"])' "$(dirname "$apk")/output-metadata.json")
[ -n "$code" ] && [ -n "$name" ] || { echo "could not read the version out of $apk"; exit 1; }

mkdir -p ../dist builds
cp -f "$apk" "builds/TenForward-v$name-$code-$(date +%Y%m%d-%H%M).apk"
# the file first, then the note that tells phones about it; each swapped in whole
cp -f "$apk" ../dist/TenForward.apk.new && mv -f ../dist/TenForward.apk.new ../dist/TenForward.apk
NOTES="$NOTES" python3 - "$code" "$name" <<'PY'
import json, os, sys, time
from pathlib import Path
d = Path("../dist")
meta = {"version": sys.argv[2], "build": int(sys.argv[1]), "size_mb": round((d / "TenForward.apk").stat().st_size / 1048576, 2),
        "built": int(time.time()), "notes": os.environ["NOTES"]}
(d / "app.json.new").write_text(json.dumps(meta, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
os.replace(d / "app.json.new", d / "app.json")
PY
echo "OK -> dist/TenForward.apk (v$name build $code)"
echo "The server hands it out at /app/TenForward.apk, and says so at /api/app/version"
