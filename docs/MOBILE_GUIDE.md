# Using MangaVerseAI on a phone or tablet (Android / iPhone)

MangaVerseAI runs on your computer. A phone on the **same Wi-Fi** can open it in its browser. Your manga never leaves your computer: the phone only views it.

## 1. Turn on LAN access (off by default)
- Start the app with:
  `powershell -ExecutionPolicy Bypass -File .\RUN_MANGAVERSE.ps1 -Lan`
- Or switch on **Settings → Devices → Allow devices on my Wi-Fi** and restart the launcher.

The launcher prints a link such as `http://192.168.1.23:5173`.

## 2. Pair the phone
1. Open the link on the phone.
2. Enter the **8-digit PIN** shown on the computer (Settings → Devices).
3. The phone is remembered with a secure cookie. You can remove it at any time in Settings → Devices.

Wrong PINs are rate-limited. Turning LAN access off signs out every device.

## 3. Install as an app (optional)
- **Android (Chrome):** menu ⋮ → *Add to Home screen* / *Install app*.
- **iPhone (Safari):** Share → *Add to Home Screen*.

The installed app caches only the user interface. Manga pages, OCR text and story data always come live from your computer and are never stored by the browser's offline cache.

## Narration on the phone
- **Device voices:** the phone's own text-to-speech voices. Hindi works if the phone has a Hindi voice.
- **Mithi (offline, Hindi + English):** the audio is generated on your computer and played on the phone.
- On iPhone, audio can only start after you tap Play (an iOS rule).

## What only works on the computer
For safety, the following can only be changed on the computer itself:
- API keys
- Consent settings
- AI model choice
- Restoring backups
- LAN settings

## Troubleshooting
- **Phone can't connect:**
  - Both devices must be on the same network. Guest Wi-Fi often blocks devices from seeing each other.
  - Allow *Node.js* on **Private** networks in Windows Defender Firewall.
- **"Pair this device" keeps appearing:** the browser may be blocking cookies, for example in private mode.
- **No Hindi voice:** install one in the phone's text-to-speech settings, or choose Mithi.
- Multi-user note: one computer is one library. Paired devices share it; there are no separate user accounts.
