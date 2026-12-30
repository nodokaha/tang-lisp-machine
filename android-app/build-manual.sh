#!/bin/sh
# Manual APK pipeline (same SDK tools AGP drives) — Gradle daemon is
# unreliable in this VM ("Could not receive a message from the daemon"),
# so build by hand: aapt2 -> kotlinc -> d8 -> zipalign -> apksigner.
# Version fields live in app/build.gradle.kts; keep them in sync here.
set -e
cd "$(dirname "$0")"
BT=$HOME/workspace/android-sdk/build-tools/34.0.0
AJ=$HOME/workspace/android-sdk/platforms/android-34/android.jar
AAR=app/build/manual/aar/classes.jar
export JAVA_HOME=$HOME/workspace/jdk-17.0.21.1+2
export PATH=$JAVA_HOME/bin:$PATH
OUT=app/build/manual
rm -rf "$OUT"
mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex" "$OUT/aar"
unzip -qo "$HOME/workspace/downloads/usb-serial-3.8.1.aar" classes.jar -d "$OUT/aar"

# Manifest copy with package= (AGP injects it from namespace; manual link needs it)
sed 's|<manifest xmlns:android="http://schemas.android.com/apk/res/android">|<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.tanglisp.companion">|' \
    app/src/main/AndroidManifest.xml > "$OUT/AndroidManifest.xml"

$BT/aapt2 compile --dir app/src/main/res -o "$OUT/res.zip"
$BT/aapt2 link -o "$OUT/app-unsigned.apk" -I "$AJ" --manifest "$OUT/AndroidManifest.xml" \
    --java "$OUT/gen" --min-sdk-version 26 --target-sdk-version 34 \
    --version-code 19 --version-name 0.9.0 "$OUT/res.zip"

RJAVA=$(find "$OUT/gen" -name R.java)
$HOME/workspace/kotlinc/bin/kotlinc \
    -classpath "$AJ:$OUT/aar/classes.jar" \
    -jvm-target 17 -d "$OUT/classes" \
    app/src/main/java/org/tanglisp/companion/MainActivity.kt \
    app/src/main/java/org/tanglisp/companion/WorldActivity.kt \
    app/src/main/java/org/tanglisp/companion/WorldImage.kt \
    app/src/main/java/org/tanglisp/companion/FlashWriter.kt \
    app/src/main/java/org/tanglisp/companion/HeapGridView.kt "$RJAVA"

cd "$OUT/classes" && jar cf ../app-classes.jar . && cd - >/dev/null
$BT/d8 --lib "$AJ" --min-api 26 --output "$OUT/dex" \
    "$OUT/app-classes.jar" "$OUT/aar/classes.jar" \
    $HOME/workspace/kotlinc/lib/kotlin-stdlib.jar

cp "$OUT/app-unsigned.apk" "$OUT/app-with-dex.apk"
cd "$OUT/dex" && zip -q ../app-with-dex.apk classes.dex && cd - >/dev/null

$BT/zipalign -p -f 4 "$OUT/app-with-dex.apk" "$OUT/app-aligned.apk"
$BT/apksigner sign --ks $HOME/.android/debug.keystore \
    --ks-pass pass:android --key-pass pass:android \
    --out "$OUT/app-debug.apk" "$OUT/app-aligned.apk"
$BT/apksigner verify "$OUT/app-debug.apk"
mkdir -p app/build/outputs/apk/debug
cp "$OUT/app-debug.apk" app/build/outputs/apk/debug/app-debug.apk
cp "$OUT/app-debug.apk" TangLisp-0.9.0.apk
ls -l TangLisp-0.9.0.apk
