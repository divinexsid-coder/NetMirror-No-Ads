/**
 * NetMirror — no-ads shell
 * ---------------------------------------------------------------------------
 * Replacement for module 497 of the original Hermes bundle.
 *
 * The original app bootstrapped itself like this:
 *
 *   for (domain of 24 base64 "mobiledetect.*" domains)     // 5s timeout each
 *       GET https://<domain>/check.php                      // 'L2NoZWNrLnBocA=='
 *   -> { token_hash: "aHR0cHM6Ly9uZXQ1Mi5jYy9tb2JpbGUvaG9tZT9hcHA9MQ==" }
 *   -> https://net52.cc/mobile/home?app=1                   // <- the ad gate
 *   -> <WebView source={{ uri }} headers={{ 'X-Requested-With' }} />
 *
 * net52.cc/mobile/home is the page that shows "Unlock NetMirror / watch one ad
 * for the next 12 hours". The unlock is a *server* cookie (addhash / t_hash_p /
 * user_token) and the video `in=` token is only signed after that ad completes,
 * so no client-side edit of the original bundle can skip it.
 *
 * This shell keeps the exact same WebView configuration (custom UA suffix,
 * X-Requested-With header, DOM storage, multiple windows, media playback) but
 * loads the public web mirror, which serves the same catalogue with no ad gate
 * and no sign-in.
 *
 * Verified 2026-12-02:
 *   net52.cc/mobile/home?app=1  -> ad gate (what the original app loads)
 *   net78.cc                    -> full catalogue + playback, no ad, no login
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  BackHandler,
  Linking,
  Modal,
  Platform,
  Pressable,
  SafeAreaView,
  StatusBar,
  StyleSheet,
  Text,
  ToastAndroid,
  View,
} from 'react-native';
import WebView from 'react-native-webview';
import AsyncStorage from '@react-native-async-storage/async-storage';

/* ------------------------------------------------------------------ config */

/** Public web mirror: same catalogue as the app, but no forced ad page. */
const DEFAULT_SERVER = 'https://net78.cc/';

/** Known-good mirrors, in preference order. The service rotates domains, so the
 *  in-app picker lets you switch without rebuilding the APK. */
const SERVERS = [
  { url: 'https://net78.cc/', label: 'net78.cc · main, no ads' },
  { url: 'https://net77.cc/', label: 'net77.cc · backup (free sign-in)' },
  { url: 'https://net11.cc/', label: 'net11.cc · backup' },
  { url: 'https://netmirrors.vip/', label: 'netmirrors.vip · alternate' },
];

const SERVER_KEY = 'netmirror.server';
const DEVICE_KEY = 'netmirror.device';

/** Extra fallbacks if the storage bridge is missing on the device build. */
const memory = {};

async function loadSetting(key) {
  if (memory[key] !== undefined) return memory[key];
  try {
    // react-native-device-info exposes a stable per-install/device id in the
    // original bundle; it is only used as a storage bucket name here.
    let bucket = '';
    try {
      const DeviceInfo = require('react-native-device-info');
      bucket = (DeviceInfo.getUniqueId && (await DeviceInfo.getUniqueId())) || '';
    } catch {
      bucket = '';
    }
    const raw = await AsyncStorage.getItem(bucket ? `${key}.${bucket}` : key);
    if (raw) return raw;
  } catch {
    /* storage not available: fall through to memory */
  }
  return memory[key] !== undefined ? memory[key] : null;
}

async function saveSetting(key, value) {
  memory[key] = value;
  try {
    let bucket = '';
    try {
      const DeviceInfo = require('react-native-device-info');
      bucket = (DeviceInfo.getUniqueId && (await DeviceInfo.getUniqueId())) || '';
    } catch {
      bucket = '';
    }
    await AsyncStorage.setItem(bucket ? `${key}.${bucket}` : key, value);
  } catch {
    /* best effort: the session still works from memory */
  }
}

/** Same UA suffix the original sends; the backend keys sessions off it. */
const UA_SUFFIX = ' /OS.Gatu v3.1';

/** Hosts we refuse to load inside the WebView. These are the ad/redirect and
 *  telemetry endpoints used by the original bootstrapper and its ad partner. */
const BLOCKED_HOSTS = [
  'mobiledetect.app',
  'mobiledetect.',
  'mobidetect.',
  'mobidetects.',
  'streamtape.',
  'stape.fun',
  'popads.',
  'popcash.',
  'propellerads.',
  'onclickads.',
  'adsterra.',
  'hilltopads.',
  'doubleclick.net',
  'googlesyndication.',
  'amung.us',
];

/* ------------------------------------------------------------------ helpers */

/** Hermes/RN ships an incomplete URL polyfill; parse the authority by hand. */
function hostOf(url) {
  const m = /^[a-z][a-z0-9+.-]*:\/\/([^/?#:]+)/i.exec(url || '');
  return m ? m[1].toLowerCase() : '';
}

/* ------------------------------------------------------------------- shell */

export default function App() {
  const webViewRef = useRef(null);
  const [server, setServer] = useState(null); // resolved async from storage
  const [canGoBack, setCanGoBack] = useState(false);
  const [loadError, setLoadError] = useState(null); // { code, description }
  const [progress, setProgress] = useState(0);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  /* restore last chosen mirror */
  useEffect(() => {
    (async () => {
      const saved = await loadSetting(SERVER_KEY);
      setServer(saved || DEFAULT_SERVER);
    })();
  }, []);

  const chooseServer = useCallback(async (url) => {
    setPickerOpen(false);
    setLoadError(null);
    setProgress(0);
    await saveSetting(SERVER_KEY, url);
    setServer(url);
    setReloadKey((k) => k + 1);
  }, []);

  /* Android hardware back = WebView history, then exit */
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (pickerOpen) {
        setPickerOpen(false);
        return true;
      }
      if (canGoBack) {
        webViewRef.current?.goBack();
        return true;
      }
      return false;
    });
    return () => sub.remove();
  }, [canGoBack, pickerOpen]);

  const toast = (msg) => {
    if (Platform.OS === 'android') ToastAndroid.show(msg, ToastAndroid.SHORT);
  };

  /* Keep third-party players in the WebView, send everything else to the
   * browser, and drop the ad/telemetry hosts outright. */
  const onShouldStartLoadWithRequest = (request) => {
    const { url } = request;

    if (!/^https?:/i.test(url)) {
      // intent://, market://, mailto:, tel:, etc.
      Linking.openURL(url).catch(() => {});
      return false;
    }

    const host = hostOf(url);
    if (!host) return true;

    if (BLOCKED_HOSTS.some((b) => host === b || host.endsWith('.' + b) || host.includes(b))) {
      return false;
    }

    const base = hostOf(server);

    // Same site, its subdomains, or a media/CDN host -> stay inside.
    const trusted =
      host === base ||
      host.endsWith('.' + base) ||
      /(^|\.)(nfmirrorcdn|freecdn|imgcdn|tmdb)\./.test(host) ||
      host.endsWith('.m3u8') ||
      host.endsWith('.mp4');

    if (!trusted && !/^(www\.)?(google|gstatic|googleapis)\./.test(host)) {
      Linking.openURL(url).catch(() => toast('Could not open link'));
      return false;
    }
    return true;
  };

  /* Downloads: the mirror hands these to the system browser, same as the app. */
  const onFileDownload = ({ nativeEvent }) => {
    const url = nativeEvent?.downloadUrl;
    if (url) {
      Linking.openURL(url).catch(() => toast('Could not start download'));
    }
  };

  /* ------------------------------------------------------------- render */

  if (!server) {
    return (
      <View style={styles.centered}>
        <StatusBar barStyle="light-content" backgroundColor="#0f172a" />
        <ActivityIndicator size="large" color="#fff" />
      </View>
    );
  }

  return (
    <SafeAreaView style={styles.root}>
      <StatusBar barStyle="light-content" backgroundColor="#0f172a" />

      {progress > 0 && progress < 1 ? (
        <View style={styles.progressTrack}>
          <View style={[styles.progressBar, { width: `${Math.round(progress * 100)}%` }]} />
        </View>
      ) : null}

      {loadError ? (
        <View style={styles.centered}>
          <Text style={styles.errorTitle}>Can't reach the server</Text>
          <Text style={styles.errorBody}>
            {loadError.description || 'No connection.'}
            {'\n\n'}
            {server}
          </Text>
          <Pressable
            style={styles.primaryBtn}
            onPress={() => {
              setLoadError(null);
              setReloadKey((k) => k + 1);
            }}>
            <Text style={styles.primaryBtnText}>Retry</Text>
          </Pressable>
          <Pressable style={styles.ghostBtn} onPress={() => setPickerOpen(true)}>
            <Text style={styles.ghostBtnText}>Change server</Text>
          </Pressable>
        </View>
      ) : (
        <WebView
          key={`${server}#${reloadKey}`}
          ref={webViewRef}
          source={{ uri: server, headers: { 'X-Requested-With': 'com.netmirror' } }}
          style={styles.web}
          applicationNameForUserAgent={UA_SUFFIX.trim()}
          javaScriptEnabled
          domStorageEnabled
          allowsBackForwardNavigationGestures
          allowsInlineMediaPlayback
          mediaPlaybackRequiresUserAction={false}
          mediaCapturePermissionGrantType="grant"
          setSupportMultipleWindows={false}
          thirdPartyCookiesEnabled
          sharedCookiesEnabled
          cacheEnabled
          nestedScrollEnabled
          onHttpError={({ nativeEvent }) => {
            if (nativeEvent.statusCode >= 400 && nativeEvent.statusCode < 500) {
              setLoadError({
                code: nativeEvent.statusCode,
                description: `Server answered ${nativeEvent.statusCode}. The mirror may have moved.`,
              });
            }
          }}
          onError={({ nativeEvent }) =>
            setLoadError({
              code: nativeEvent.code,
              description: nativeEvent.description,
            })
          }
          onLoadStart={() => setProgress(0)}
          onLoadProgress={({ nativeEvent }) => setProgress(nativeEvent.progress)}
          onLoadEnd={() => setProgress(1)}
          onNavigationStateChange={(nav) => setCanGoBack(nav.canGoBack)}
          onShouldStartLoadWithRequest={onShouldStartLoadWithRequest}
          onFileDownload={onFileDownload}
        />
      )}

      {/* Hidden-until-needed handle: long-press free, so it never blocks UI. */}
      <Pressable
        style={styles.serverFab}
        onLongPress={() => setPickerOpen(true)}
        delayLongPress={400}
        accessibilityLabel="Change server">
        <Text style={styles.serverFabText}>↻</Text>
      </Pressable>

      <Modal visible={pickerOpen} transparent animationType="fade" onRequestClose={() => setPickerOpen(false)}>
        <Pressable style={styles.backdrop} onPress={() => setPickerOpen(false)}>
          <View style={styles.sheet}>
            <Text style={styles.sheetTitle}>Streaming server</Text>
            <Text style={styles.sheetHint}>Pick the mirror that loads fastest for you.</Text>
            {SERVERS.map((s) => (
              <Pressable
                key={s.url}
                style={[styles.serverRow, s.url === server && styles.serverRowActive]}
                onPress={() => chooseServer(s.url)}>
                <Text style={styles.serverLabel}>{s.label}</Text>
                {s.url === server ? <Text style={styles.tick}>●</Text> : null}
              </Pressable>
            ))}
            <Pressable style={styles.ghostBtn} onPress={() => setPickerOpen(false)}>
              <Text style={styles.ghostBtnText}>Close</Text>
            </Pressable>
          </View>
        </Pressable>
      </Modal>
    </SafeAreaView>
  );
}

/* ------------------------------------------------------------------ styles */

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: '#0f172a' },
  web: { flex: 1, backgroundColor: '#0f172a' },
  centered: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    padding: 24,
    backgroundColor: '#0f172a',
  },
  progressTrack: { height: 2, backgroundColor: 'rgba(255,255,255,0.12)' },
  progressBar: { height: 2, backgroundColor: '#ef4444' },
  errorTitle: { color: '#f8fafc', fontSize: 22, fontWeight: '700', marginBottom: 8 },
  errorBody: { color: '#94a3b8', fontSize: 14, textAlign: 'center', marginBottom: 20 },
  primaryBtn: {
    backgroundColor: '#ef4444',
    paddingHorizontal: 28,
    paddingVertical: 12,
    borderRadius: 8,
    marginBottom: 10,
  },
  primaryBtnText: { color: '#fff', fontSize: 16, fontWeight: '700' },
  ghostBtn: {
    borderColor: 'rgba(255,255,255,0.25)',
    borderWidth: 1,
    paddingHorizontal: 22,
    paddingVertical: 10,
    borderRadius: 8,
    marginTop: 6,
  },
  ghostBtnText: { color: '#e2e8f0', fontSize: 15 },
  serverFab: {
    position: 'absolute',
    right: 14,
    bottom: 88,
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(15,23,42,0.55)',
  },
  serverFabText: { color: '#fff', fontSize: 20 },
  backdrop: {
    flex: 1,
    backgroundColor: 'rgba(0,0,0,0.65)',
    justifyContent: 'center',
    padding: 22,
  },
  sheet: {
    backgroundColor: '#111827',
    borderRadius: 16,
    padding: 20,
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.08)',
  },
  sheetTitle: { color: '#f8fafc', fontSize: 19, fontWeight: '700' },
  sheetHint: { color: '#94a3b8', fontSize: 13, marginTop: 4, marginBottom: 14 },
  serverRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: 13,
    paddingHorizontal: 14,
    borderRadius: 10,
    backgroundColor: 'rgba(255,255,255,0.04)',
    marginBottom: 8,
  },
  serverRowActive: { backgroundColor: 'rgba(239,68,68,0.16)' },
  serverLabel: { color: '#e2e8f0', fontSize: 14, flexShrink: 1 },
  tick: { color: '#ef4444', fontSize: 12 },
});
