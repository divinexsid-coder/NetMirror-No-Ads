# NetMirror-No-Ads

Analysis of `app.netmirror.nmv2` v3.1 (React Native + single WebView) and a working rebuild that
skips the forced "watch an ad to unlock" screen at launch.

## Download the APK

**[`release/netmirror-noads.apk`](release/netmirror-noads.apk)** — 17 MB, signed, ready to install.

```bash
adb install -r release/netmirror-noads.apk     # or copy it to the phone and tap it
```

Installs as `app.netmirror.noad`, so it can live next to the official app.
SHA-256 `5536a6511a23631a058f4e8511b2d839e93151f6a5555e6004ab128e2dc82f05`.

## Why the ad can't just be patched out

The ad gate is server-side — the app is a WebView pointed at `net52.cc/mobile/home?app=1`, and
"unlocked" is a cookie plus a signed playback token issued only after the ad. So the rebuild
repoints the same WebView at the public mirror, which has no gate and no login.
Details in [`FINDINGS.md`](FINDINGS.md).

## Rebuild

See [`patch/README.md`](patch/README.md). Node + Python only, no JDK or Android SDK:

```bash
cd patch && npm install && pip install -r requirements.txt
bash scripts/build-all.sh
```

Repo contents: the decompiled APK (`assets/index.android.bundle` = Hermes bytecode v96,
`classes.dex`, `lib/`, `res/`), `FINDINGS.md`, `patch/`, `release/`.

Personal use only: the app redistributes titles it has no licence for, and the ad is what funds
the service.
