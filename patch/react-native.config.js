module.exports = {
  // The APK being repacked already contains this native module (it is the
  // WebView the original app used), so we only build the JS bundle here.
  dependencies: {
    'react-native-webview': {
      platforms: { android: null },
    },
  },
};
