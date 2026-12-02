#!/usr/bin/env bash
# App.js -> plain JS (Metro) -> Hermes bytecode the APK's libhermes.so can load.
#
# The APK ships HBC version 96, so hermesc must emit 96. hermes-compiler@0.17.0
# does; 0.14-0.16 also do, newer ones emit 98 and the runtime will refuse them.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$HERE/build"
HBC_WANTED=96
HERMESC="${HERMESC:-$HERE/node_modules/hermes-compiler/hermesc/linux64-bin/hermesc}"

cd "$HERE"
[ -d node_modules ] || npm install --no-audit --no-fund
mkdir -p "$OUT"

echo "[1/3] metro bundle"
npx react-native bundle \
  --platform android --dev false --minify true \
  --entry-file index.js \
  --bundle-output "$OUT/index.android.bundle.js" \
  --assets-dest "$OUT/res" >/dev/null

echo "[2/3] hermesc -> HBC $HBC_WANTED"
if [ ! -x "$HERMESC" ]; then
  npm install -D hermes-compiler@0.17.0 --no-audit --no-fund
fi
[ -x "$HERMESC" ] || { echo "no hermesc at $HERMESC (set HERMESC=...)" >&2; exit 1; }

"$HERMESC" -emit-binary -O -w \
  -out "$OUT/index.android.bundle" \
  "$OUT/index.android.bundle.js" 2>/dev/null

echo "[3/3] check"
python3 - "$OUT/index.android.bundle" "$HBC_WANTED" <<'PY'
import struct, sys
path, want = sys.argv[1], int(sys.argv[2])
data = open(path, 'rb').read(16)
magic, version = struct.unpack_from('<Q', data, 0)[0], struct.unpack_from('<I', data, 8)[0]
assert magic == 0x1F1903C103BC1FC6, f"not Hermes bytecode (magic {magic:#x})"
assert version == want, f"HBC v{version} != v{want} expected by the APK's libhermes.so"
print(f"    ok: Hermes v{version}, {len(open(sys.argv[1],'rb').read()):,} bytes")
PY

echo "    next: python3 sign_apk.py --tree .."
