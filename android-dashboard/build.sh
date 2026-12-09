#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

for sdk in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" "$HOME/Android/Sdk" "$HOME/.local/share/android-sdk"; do
  if [[ -n "$sdk" && -f "$sdk/platforms/android-36/android.jar" && -x "$sdk/build-tools/36.0.0/aapt2" ]]; then
    break
  fi
  sdk=
done
if [[ -z "$sdk" ]]; then
  echo 'Diperlukan Android SDK Platform 36 dan Build-Tools 36.0.0. Atur ANDROID_HOME ke direktori SDK.' >&2
  exit 1
fi

tools="$sdk/build-tools/36.0.0"
android_jar="$sdk/platforms/android-36/android.jar"
ndk_bin="${ANDROID_NDK_HOME:-$sdk/ndk/28.2.13676358}/toolchains/llvm/prebuilt/linux-x86_64/bin"
if [[ ! -x "$ndk_bin/aarch64-linux-android24-clang" ]]; then
  echo 'Diperlukan Android NDK 28.2 untuk Linux x86_64. Atur ANDROID_NDK_HOME ke direktori NDK.' >&2
  exit 1
fi
if [[ -n "${JAVA_HOME:-}" ]]; then
  export PATH="$JAVA_HOME/bin:$PATH"
fi

mkdir -p dist
staging=$(mktemp -d dist/.build.XXXXXX)
trap 'rm -rf -- "$staging"' EXIT
mkdir -p "$staging/generated" "$staging/classes" "$staging/dex"

resources=()
if [[ -d res ]]; then
  "$tools/aapt2" compile --dir res -o "$staging/resources.zip"
  resources=("$staging/resources.zip")
fi
"$tools/aapt2" link -I "$android_jar" --manifest AndroidManifest.xml \
  --java "$staging/generated" -o "$staging/unsigned.apk" "${resources[@]}"

mapfile -d '' sources < <(find src "$staging/generated" -name '*.java' -print0)
javac --release 8 -encoding UTF-8 -classpath "$android_jar" -d "$staging/classes" "${sources[@]}"
jar --create --file "$staging/classes.jar" -C "$staging/classes" .
"$tools/d8" --min-api 24 --lib "$android_jar" --output "$staging/dex" "$staging/classes.jar"
jar --update --file "$staging/unsigned.apk" -C "$staging/dex" .

export CARGO_TARGET_DIR="$PWD/$staging/rust-target"
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$ndk_bin/aarch64-linux-android24-clang"
export CARGO_TARGET_ARMV7_LINUX_ANDROIDEABI_LINKER="$ndk_bin/armv7a-linux-androideabi24-clang"
export CARGO_TARGET_X86_64_LINUX_ANDROID_LINKER="$ndk_bin/x86_64-linux-android24-clang"
export RUSTFLAGS="${RUSTFLAGS:-} -C link-arg=-Wl,-z,max-page-size=16384"
for pair in aarch64-linux-android:arm64-v8a armv7-linux-androideabi:armeabi-v7a x86_64-linux-android:x86_64; do
  target=${pair%:*}
  abi=${pair#*:}
  cargo build --locked --release --manifest-path rust/Cargo.toml --target "$target"
  mkdir -p "$staging/native/lib/$abi"
  cp "$CARGO_TARGET_DIR/$target/release/libsensor_longsor.so" "$staging/native/lib/$abi/"
done
jar --update --no-compress --file "$staging/unsigned.apk" -C "$staging/native" lib
"$tools/zipalign" -f -P 16 4 "$staging/unsigned.apk" "$staging/aligned.apk"

keystore="${ANDROID_USER_HOME:-$HOME/.android}/debug.keystore"
if [[ ! -f "$keystore" ]]; then
  (
    umask 077
    keystore_dir=$(dirname -- "$keystore")
    mkdir -p -- "$keystore_dir"
    key_staging=$(mktemp -d "$keystore_dir/.debug-key.XXXXXX")
    trap 'rm -rf -- "$key_staging"' EXIT
    keytool -genkeypair -keystore "$key_staging/debug.keystore" -storepass android -keypass android \
      -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
      -dname 'CN=Android Debug,O=Android,C=US'
    # Pertahankan satu kunci ketika dua build pertama berjalan bersamaan.
    ln -- "$key_staging/debug.keystore" "$keystore" 2>/dev/null || [[ -f "$keystore" ]]
  )
fi
"$tools/apksigner" sign --ks "$keystore" --ks-key-alias androiddebugkey \
  --ks-pass pass:android --key-pass pass:android --v4-signing-enabled false \
  --out "$staging/SensorLongsor-Rust.apk" "$staging/aligned.apk"
"$tools/apksigner" verify "$staging/SensorLongsor-Rust.apk"
"$tools/zipalign" -c -P 16 4 "$staging/SensorLongsor-Rust.apk"

mv -f -- "$staging/SensorLongsor-Rust.apk" dist/SensorLongsor-Rust.apk
echo 'APK selesai dibuat di dist/SensorLongsor-Rust.apk.'
