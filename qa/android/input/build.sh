#!/usr/bin/env bash
# Build a small, temporary instrumentation APK using the hosted Android SDK.
set -euo pipefail
work=$1
src=$(cd "$(dirname "$0")" && pwd)
build="$ANDROID_HOME/build-tools/35.0.0"
android="$ANDROID_HOME/platforms/android-35/android.jar"
mkdir -p "$work/classes" "$work/dex"
javac --release 8 -classpath "$android" -d "$work/classes" "$src/TouchDriver.java"
jar cf "$work/classes.jar" -C "$work/classes" .
"$build/d8" --min-api 29 --lib "$android" --output "$work/dex" "$work/classes.jar"
"$build/aapt" package -f -M "$src/AndroidManifest.xml" -I "$android" -F "$work/input-unsigned.apk"
(cd "$work/dex" && zip -q "$work/input-unsigned.apk" classes.dex)
keytool -genkeypair -alias emulator -keyalg RSA -keysize 2048 -validity 3 \
  -dname 'CN=Disposable Tacto CI' -keystore "$work/input-key.p12" -storepass fixture -keypass fixture
"$build/apksigner" sign --ks "$work/input-key.p12" --ks-pass pass:fixture --out "$work/input.apk" "$work/input-unsigned.apk"
