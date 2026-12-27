# Android Build & Google Play Internal Testing Guide

Step-by-step instructions to ship **CompounderIN** to your personal **Google Play Console** account (`$25` developer account) using the **Internal Testing track** (recommended for personal use: up to 100 testers, no public listing, no 14-day closed-test requirement).

---

## 1. Host Your Backend Over HTTPS (Required)

Android 9+ blocks plain `http://` traffic by default. Deploy the FastAPI backend with HTTPS first:

1. Copy `.env.example` → `.env` and set **mandatory production values**:
   ```env
   APP_ENV=production
   APP_AUTH_USER=admin
   APP_AUTH_PASS=<strong-unique-password>
   APP_SESSION_SECRET=<random-64-char-hex>
   APP_ENCRYPTION_KEY=<random-fernet-or-passphrase>
   REFRESH_HOOK_TOKEN=<random-secret-token>
   CORS_ORIGINS=https://your-domain.example.com,https://localhost,capacitor://localhost
   ```
2. Run with Docker (`docker compose up -d --build`) behind a TLS reverse proxy (Caddy, Cloudflare Tunnel, Railway, Render, or Fly.io) so it is served at `https://your-domain.example.com`.
3. Verify:
   - `https://your-domain.example.com/api/health` → `{"status":"ok",...}`
   - `https://your-domain.example.com/privacy` → Privacy Policy page loads
   - `https://your-domain.example.com/docs` → returns `404` (disabled in production)

*(For instant zero-server testing before Play Store packaging, simply open `https://your-domain.example.com` in Chrome on Android and tap **Add to Home Screen** — it installs immediately as a full PWA!)*

---

## 2. Build the Signed `.aab` (Android App Bundle)

Install **Node.js 20 LTS** and **Android Studio** on Windows, then:

```powershell
cd d:\Gemini-Projects\AI-Trading-Indian-Market\mobile
npm install

# Edit capacitor.config.json -> replace server.url with your real HTTPS domain
npx cap add android
npx cap sync android
```

Apply the security hardening files from `mobile/android-templates/`:
1. Copy `network_security_config.xml` → `android/app/src/main/res/xml/network_security_config.xml`
2. In `android/app/src/main/AndroidManifest.xml`:
   - Set `android:allowBackup="false"`
   - Set `android:usesCleartextTraffic="false"`
   - Set `android:networkSecurityConfig="@xml/network_security_config"`
   - Verify only `android.permission.INTERNET` is requested (remove unused permissions).
3. Replace default launcher icons using Android Studio → *Image Asset Studio* with `app/static/icons/icon-512.png`.
4. Ensure `targetSdkVersion` matches Google Play's current requirement shown in Play Console (check `android/variables.gradle`).
5. In Android Studio: **Build → Generate Signed App Bundle / APK → Android App Bundle (`.aab`)**, create an upload keystore (**back up the keystore & passwords safely** — never commit them to Git!).

---

## 3. Google Play Console Checklist (Internal Testing)

1. **Create App**: Name `CompounderIN`, Default language English, Type `App`, Free.
2. **Privacy Policy**: Enter `https://your-domain.example.com/privacy`.
3. **App Access**: Provide your test login credentials (since `APP_AUTH_PASS` protects the app) so Google reviewers can sign in.
4. **Ads**: Select *No, my app does not contain ads*.
5. **Content Rating (IARC)**: Complete honestly — no trading execution, gambling, or user-to-user chat (typically rated *Everyone / 3+*).
6. **Financial Features Declaration**: Declare that the app does **not** provide banking, loans, payments, brokerage/trading, wallets, or crypto — it is strictly a personal research/analytics tool.
7. **Data Safety Form**:
   - Encrypted in transit: **Yes** (HTTPS/TLS).
   - Data deletion available: **Yes** (in-app *Settings → Delete All Personal Data*).
   - Collected/shared: Note account login credentials (app functionality), optional user watchlists/notes (stored on your own server), optional Screener CSV uploads, and public stock metrics sent to your chosen AI provider if enabled. **No third-party ads or analytics SDKs.**
8. **Upload `.aab`**: Go to **Testing → Internal testing → Create new release**, upload the signed `.aab`, add your personal Gmail address to the tester list, copy the opt-in link, and install directly from the Play Store on your Android phone.
