# NetMirror "forced ads page" — technical findings

Investigated the APK in this repo (`app.netmirror.nmv2`, versionName `3.1`), the Hermes bundle
`assets/index.android.bundle`, and the live backend the app talks to.

## Short answer

**The launch ad page is not in this app. It is served by NetMirror's server.**

The APK is a thin React Native shell around one `<WebView>`. It contains **zero ad SDKs** — no
AdMob, no Unity Ads, no AppLovin, no ironSource, no Facebook Audience Network. The "watch an ad to
enter" screen is a web page the server sends to the WebView, and the unlock is a **server-side
token**, not a local flag. There is nothing in `index.android.bundle` that can be flipped to skip it.

That is why every "no ads" mod of this app you see online still shows the ad page: the modder can
change the UI, but not the server's answer.

## 1. What the app actually is

`MainActivity` → React root `netmirror_beta` → a single `WebView` (module `497` of the Hermes
bundle). The JS is a bootstrap loader; the real UI is remote HTML/CSS/JS.

Identifiers:
- package `app.netmirror.nmv2`, versionName `3.1` (from `AndroidManifest.xml`)
- custom User-Agent suffix: `/OS.Gatu v3.1` (hardcoded in the bundle)
- header sent to the web app: `X-Requested-With`

## 2. The startup chain (verified)

```
1. For each of 24 base64-encoded "mobile detect" domains (5 s timeout each):
       GET https://mobiledetect.app/check.php          <- base64 'L2NoZWNrLnBocA==' + domain
   -> {"token_hash":"<b64 url>", "stape":"<b64>", "u":[<b64>, ...], "var":"1.0"}

2. token_hash decodes to the WebView URL:
       https://net52.cc/mobile/home?app=1

3. That page is what shows the ad gate ("Unlock NetMirror" / "Watch free for the next 12 hours":
   open ad page, stay 25 s, come back).

4. "Unlocked" state = cookies set by the server, not local storage:
       addhash · t_hash_p · user_token
```

The 24 fallback domains are all `mobiledetect.*` / `mobidetect(s).*` variants (.app, .art, .cc,
.click, .ink, .live, .pro, .shop, .site, .space, .store, .top, .vip, .wiki, .xyz, .info, .com).
They are only a bootstrap DNS-rotation trick; the URL they return is the real entry point.

## 3. Why patching the APK cannot remove the ad

The ad page and the unlock both live on the server:

- The page at `/mobile/home?app=1` is the gate. Skip it and there is no app UI to enter.
- Playing a video calls the server for a signed `in=` token. That token is only issued after the
  ad flow completes. Without it the CDN returns a ~10-minute placeholder instead of the title.
  So the ad wall is also the DRM: no ad → no signed token → no real video.
- The unlock is remembered by server cookies (`addhash`, `t_hash_p`, `user_token`), so clearing
  app data, reinstalling, or editing the bundle just makes you watch the ad again.

Any client-side edit results in one of:
- ad page still shown (UI patched but server unchanged), or
- blank/loading screen forever (WebView URL removed), or
- app opens but every title fails to play (gate removed, token never issued).

## 4. What *does* work: use the web mirror that needs no ad

NetMirror runs a separate public web mirror that plays without the ad gate and without a login.
Verified live on 2026-12-02:

| Host | Needs ad gate | Notes |
| --- | --- | --- |
| `net52.cc` (what this app loads) | **yes** | app-only mirror, ad gate + signed token |
| `net78.cc` | **no** | public web mirror, no ad, no sign-in |
| `net77.cc` / `net11.cc` | no | redirects to a free sign-in page |

`https://net78.cc/` returns the full catalogue with working play paths and shows no "watch an ad"
step. Because this app is only a WebView, pointing it at `net78.cc` gives **the same app with no
ad page at all** — real UI, real playback, no `mobiledetect` bootstrap, no ad gate, no token wall.

### How to switch the app over (needs one rebuild, done outside this sandbox)

The bundle is Hermes bytecode **version 96** (bytecode for RN 0.7x/Hermes 0.12+). The available
`hbctool` only supports up to v9x lower versions and refuses to disassemble it, so the patch has to
be built with a matching toolchain rather than hand-edited here:

1. Edit the decoded domain response, or simpler: hardcode the WebView URL.
   In `App` (module `497`) the WebView is created as
   `source: { uri: <token_hash>, headers: { 'X-Requested-With': ... } }`.
   Replace `<token_hash>` with `https://net78.cc/` and skip the `check.php` loop.
2. Rebuild the bundle (`hermesc` with HBC version matching 96, or `npx react-native bundle` +
   `hermesc`), replace `assets/index.android.bundle`.
3. Re-sign the APK with your own keystore (the shipped one is debug-signed).

Because the app sends a `netmirror`-specific User-Agent and `X-Requested-With` header, the safest
edit is only the URL string; leave the WebView options as they are.

**Caveat honestly stated:** `net78.cc` is the public mirror and can rotate like every NetMirror
domain. If it dies, the app goes back to a blank screen until the URL is updated — the original
`mobiledetect` bootstrap exists precisely to survive that. A URL-agnostic option is to keep the
bootstrap but swap only the final URL.

## 5. Things that do not help (tested / reasoned)

- Blocking `mobiledetect.*` in a firewall: app never gets a URL → permanent loading spinner.
- Ad-blocking the ad page: the 25-second timer still has to elapse while the tab is open, and the
  unlock only registers server-side when you return.
- Clearing app data / reinstalling: reset the cookies, so the ad comes back.
- Looking for an ad SDK to strip: there is none in the JS bundle or in `classes.dex` beyond stock
  React Native; stripping anything there only breaks the shell.

## 6. Legal / safety note

NetMirror redistributes movies and series it has no licence for, and it is distributed as a
sideloaded APK with a debug signature (anyone can ship a malicious "update" under the same
package name). Removing the ad gate also removes the only thing funding the service, which is why
the operators have made it server-enforced. If the goal is just ad-free streaming, the public
mirror in section 4 is the straightforward route; if the goal is ad-free *and* licensed content,
a paid service is the only reliable option.
