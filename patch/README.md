# NetMirror — no-ads rebuild

Replaces the JS shell of the NetMirror APK (`app.netmirror.nmv2`, v3.1) so the app opens
straight into the catalogue instead of the "watch one ad to unlock" screen.

The stock app is a single `<WebView>` pointed at `https://net52.cc/mobile/home?app=1`. That page
*is* the ad gate, and the unlock is a server cookie + a signed `in=` playback token, so the gate
cannot be removed by editing the app. This rebuild keeps the identical WebView configuration but
loads the public mirror instead, which serves the same catalogue with no ad gate and no sign-in.

```
index.js                 AppRegistry.registerComponent('netmirror_beta')   <- same name MainActivity expects
App.js                   the shell: WebView + server picker + ad-host blocking
scripts/build-bundle.sh  App.js -> Metro -> hermesc (HBC v96, matching libhermes.so)
sign_apk.py              repack + APK Signature Scheme v2 signing, pure Python (no JDK)
verify_apk.py            independent parser that re-checks the signature and the zip
```

## What changed vs. the original bundle

| | original | this build |
| --- | --- | --- |
| startup | tries 24 `mobiledetect.*` domains, `GET /check.php`, 5 s timeout each | straight to the mirror URL |
| entry URL | `https://net52.cc/mobile/home?app=1` (ad gate) | `https://net78.cc/` (no gate, no login) |
| unlock | server cookie `addhash`/`t_hash_p`/`user_token` after a 25 s ad | not needed |
| WebView | `javaScriptEnabled`, `domStorageEnabled`, `X-Requested-With`, UA suffix `/OS.Gatu v3.1` | same, plus media/cookie/window options |
| ads/telemetry hosts | loaded | blocked in `onShouldStartLoadWithRequest` |
| server list | hardcoded + rotating | in-app picker (long-press ↻), persisted |

The UA suffix and `X-Requested-With` header are kept because the backend keys sessions off them.

## Build

Requirements: Node 18+, Python 3.9+ with `cryptography`. **No JDK, no Android SDK.**

```bash
cd patch
npm install
pip install -r requirements.txt

bash scripts/build-all.sh            # bundle -> hermesc -> repack -> sign -> verify
# or step by step:
bash scripts/build-bundle.sh
python3 sign_apk.py --tree .. --out build/netmirror-noads.apk
python3 verify_apk.py build/netmirror-noads.apk
```

Output: `patch/build/netmirror-noads.apk` (~17 MB), signed and ready for
`adb install -r`. The first run also writes `patch/build/netmirror.pem` + `.crt.pem`
— keep them, or every future build gets a new signing identity.

### Notes on the build

* **Hermes bytecode version must match the APK.** `libhermes.so` in this APK is HBC **v96**
  (RN 0.75.x). `hermes-compiler@0.17.0` emits 96; 0.14–0.16 as well; newer releases emit 98
  and the runtime aborts at load. `build-bundle.sh` asserts the version before packing.
* **Application id** is changed to `app.netmirror.noad` so the build installs alongside the
  official app. It must be **≤ 18 chars**: the manifest is binary XML whose string pool gives the
  package name an 18-character slot. Longer ids are rejected, shorter ones are NUL-padded.
* **No JDK needed.** `sign_apk.py` writes the APK Signing Block itself (v2 scheme only, which is
  fine for `minSdk 24`+). `verify_apk.py` is a separate implementation that re-derives the three
  section digests and verifies the RSA signature with the embedded certificate.
* `.so` entries are stored and aligned to 16 KiB so the loader can map them directly
  (`extractNativeLibs=false`).

## Install

```bash
adb install -r patch/build/netmirror-noads.apk
```

Uninstalling the official app is *not* required (different package id). Android will show the
usual "unknown app" warning because the APK is self-signed.

## If the app shows "Can't reach the server"

The mirrors rotate. Long-press the ↻ button (bottom right) and pick another entry, or add the
current domain from the project's link tracker to `SERVERS` in `App.js` and rebuild. Keeping the
list as data — rather than adding a new hardcoded bootstrap — is the whole reason it is a picker.

## Scope / caveats

* This removes the **ad gate**, not the licensing problem: the service streams titles it has no
  rights to, and the ad is what funds it. Personal use only.
* Sideloaded APKs are unvetted by definition. The original is debug-signed too, so anyone can
  publish a malicious "update" under the same package name — check the signer before installing
  anything claiming to be NetMirror.
* The rebuild keeps the remote-WebView model, so the backend can still change what the page does.
  The host blocklist only stops the known ad/redirect domains.
