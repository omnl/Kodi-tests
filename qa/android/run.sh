#!/usr/bin/env bash
# A fresh API 29 x86 AVD on a hosted x86_64 KVM VM. Existing devices are never selected.
set -euo pipefail
: "${ANDROID_HOME:?Android SDK is required}"
archives=$(realpath "${1:-dist}")
output=$(realpath -m "${2:-android-results}")
mkdir -p "$output"
[[ -z "$(ls -A "$output")" ]] || { echo 'Choose an empty evidence directory.' >&2; exit 1; }
work=$(mktemp -d)
export ANDROID_AVD_HOME="$work/avd"
export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH"
export ANDROID_SERIAL=emulator-5582
[[ -e /dev/kvm ]] || { echo 'KVM is required.' >&2; exit 1; }
if [[ ! -w /dev/kvm ]]; then sudo setfacl -m "u:$(id -un):rw" /dev/kvm; fi
if adb devices | awk '{print $1}' | grep -Fxq "$ANDROID_SERIAL"; then
    echo 'Emulator port already in use.' >&2; exit 1
fi
image='system-images;android-29;default;x86'
sdkmanager --install 'platform-tools' 'emulator' 'build-tools;35.0.0' 'platforms;android-35' "$image"
mkdir -p "$ANDROID_AVD_HOME"
echo no | avdmanager create avd --force --name tacto-qa --package "$image" --device pixel
apk="$work/kodi.apk"
curl --fail --location --proto '=https' --proto-redir '=https' --retry 3 \
  'https://mirrors.kodi.tv/releases/android/x86/kodi-21.3-Omega-x86.apk?https=1' -o "$apk"
# Independent file digest and signer identity, also recorded in qa/android/README.md.
echo "cf53a43522743f937ec0644991c625da0796d5705fb2081bd005430927fe7755  $apk" | sha256sum --check
"$ANDROID_HOME/build-tools/35.0.0/apksigner" verify --print-certs "$apk" > "$output/apk-signer.txt"
grep -Fiq 'certificate SHA-256 digest: f517b44b5db5e62a6c1ec55ba47526db7de0d61f6ba26a7987520e293499b8d5' "$output/apk-signer.txt"
emulator -avd tacto-qa -port 5582 -accel on -gpu swiftshader_indirect -skin 720x1280 \
    -no-window -no-audio -no-snapshot -no-boot-anim -camera-back none -camera-front none \
    -cores 2 -memory 2048 > "$output/emulator.log" 2>&1 &
emulator_pid=$!
cleanup() {
    adb logcat -d -t 2500 > "$output/logcat.txt" 2>/dev/null || true
    adb pull /sdcard/Android/data/org.xbmc.kodi/files/.kodi/temp/kodi.log "$output/kodi.log" >/dev/null 2>&1 || true
    adb emu kill >/dev/null 2>&1 || true
    kill "$emulator_pid" 2>/dev/null || true
}
trap cleanup EXIT
timeout 90 adb wait-for-device
for tick in $(seq 1 120); do
    [[ "$(adb shell getprop sys.boot_completed | tr -d '\r')" == 1 ]] && break
    kill -0 "$emulator_pid"; sleep 2
done
[[ "$(adb shell getprop sys.boot_completed | tr -d '\r')" == 1 ]]
adb shell input keyevent 82
adb shell wm size 720x1280
adb shell settings put system accelerometer_rotation 0
adb shell settings put system user_rotation 1
adb shell settings put global policy_control 'immersive.full=*'
adb shell svc power stayon true
adb install -g "$apk"
bash "$(dirname "$0")/input/build.sh" "$work"
adb install -t "$work/input.apk"
adb shell am instrument -w dev.tacto.qa/.TouchDriver > "$output/android-input.log" 2>&1 &
touch_port=$(adb forward tcp:0 localabstract:tacto_qa_touch)
export TACTO_TEST_INPUT_PORT="$touch_port"
adb forward tcp:8080 tcp:8080
/usr/bin/python3 "$(dirname "$0")/smoke.py" "$archives" "$output" "$work"
