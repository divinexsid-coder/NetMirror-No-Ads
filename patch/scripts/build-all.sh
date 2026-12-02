#!/usr/bin/env bash
# One shot: bundle -> hermesc (HBC v96) -> repack + v2 sign -> independent verify.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"

bash scripts/build-bundle.sh
python3 sign_apk.py --tree .. --out build/netmirror-noads.apk "$@"
python3 verify_apk.py build/netmirror-noads.apk
