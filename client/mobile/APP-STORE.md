# DataFluss in the App Store

What App Store Connect asks for, ready to copy, and the steps that need the Apple account of Rana GmbH. The
build itself: `client/mobile/build-appstore.sh` (see [README.md](README.md)).

## Steps

1. **App Store Connect → Apps → +, New App**: platform iOS, name "DataFluss" (if it is taken: "DataFluss –
   Datenbank"), primary language German, bundle ID `com.rana-gmbh.datafluss` (Xcode registers it with the
   first signed build, or register it under Certificates, Identifiers & Profiles), SKU `datafluss-ios`.
2. **Xcode → Settings → Accounts**: an Apple account of the team Rana GmbH (D6P24X5377), with the role App
   Manager or Admin. Xcode creates the distribution certificate and the profile itself. For builds without
   Xcode signed in: Users and Access → Integrations → App Store Connect API → a key with the role App Manager;
   the script takes it as `ASC_KEY_PATH`, `ASC_KEY_ID`, `ASC_ISSUER_ID`. Keep the `.p8` file out of the
   repository.
3. `client/mobile/build-appstore.sh --upload`. After 10 to 30 minutes the build appears under TestFlight;
   internal testers (members of the team) can install it at once, without a review.
4. The entries below, screenshots, then **Add for Review**.
5. Deploy the web site first: the privacy policy at templates.datafluss.de/datenschutz/ has a section on the app since
   December 2026.

## The entry

| Field | Value |
|---|---|
| Subtitle (30 characters) | de: Datenbank auf eigenem Server · en: Database on your own server |
| Category | Productivity; second: Education |
| Support URL | https://datafluss.de/service/ |
| Marketing URL | https://datafluss.de/ |
| Privacy policy URL | https://templates.datafluss.de/datenschutz/ (linked from datafluss.de) |
| Copyright | 2026 Rana GmbH |
| Age rating | 4+: every question "None" or "No"; "Unrestricted Web Access": No (other sites open in Safari) |
| Price | Free |
| App Privacy | Data Not Collected (the app sends nothing to Rana GmbH; what a server receives is that server's matter, as in Safari) |
| Export compliance | answered by `ITSAppUsesNonExemptEncryption = NO` in the Info.plist: only HTTPS of iOS |

### Promotional text (170 characters)

de: Verbinden Sie iPhone und iPad mit dem DataFluss-Server Ihrer Schule oder Organisation – mit Face-ID-Sperre,
Schnellaktionen und Ausdrucken als PDF.

en: Connect your iPhone and iPad to the DataFluss server of your school or organisation – with a Face ID lock,
quick actions and printouts as PDF.

### Description

de:

```text
DataFluss ist die Datenbank für Schulen, Vereine und Organisationen, die ihre Daten auf dem eigenen Server behalten. Die App verbindet iPhone und iPad mit Ihrem DataFluss-Server: Tabellen, Personen, Geräte und alles, was Ihr Server bietet, für Touch angepasst.

• Mehrere Server in einer Liste; angemeldet bleiben Sie wie im Browser
• Für Touch gemacht: große Schaltflächen, Hoch- und Querformat, Split View und Stage Manager auf dem iPad
• Sperre mit Face ID, Touch ID oder Gerätecode; in der App-Übersicht bleiben die Daten verborgen
• Schnellaktionen am App-Symbol für die zuletzt geöffneten Server
• Ausdrucke und Downloads in der Vorschau, zum Teilen, Drucken und Sichern in „Dateien“
• Fotos mit der Kamera aufnehmen, wenn ein Feld ein Bild erwartet
• Tastaturkürzel auf dem iPad
• Deutsch, Englisch und Chinesisch

Ihre Daten bleiben auf dem Server Ihrer Organisation. Die App sendet uns nichts und enthält weder Werbung noch Tracking.

Sie brauchen einen DataFluss-Server, am besten ab Version 1.5.2. DataFluss ist quelloffen: Sie betreiben den Server selbst oder lassen ihn von der Rana GmbH betreiben (datafluss.de/service).
```

en:

```text
DataFluss is the database for schools, clubs and organisations that keep their data on their own server. The app connects iPhone and iPad to your DataFluss server: tables, people, devices and everything your server offers, made for touch.

• Several servers in one list; you stay signed in as in a browser
• Made for touch: large buttons, portrait and landscape, Split View and Stage Manager on the iPad
• Lock with Face ID, Touch ID or the device passcode; the app switcher keeps your data hidden
• Quick actions on the app icon for the servers you opened last
• Printouts and downloads in Quick Look, to share, print and save to Files
• Take photos with the camera when a field asks for a picture
• Keyboard shortcuts on the iPad
• German, English and Chinese

Your data stays on your organisation's server. The app sends nothing to us and has neither ads nor tracking.

You need a DataFluss server, ideally version 1.5.2 or later. DataFluss is open source: run the server yourself or have Rana GmbH run it for you (datafluss.de/service).
```

### Keywords (100 characters, no spaces after commas)

de: `Datenbank,Schule,Schulverwaltung,Tabellen,Server,Verwaltung,Verein,Organisation,Inventar,Formulare`

en: `database,school,administration,tables,server,records,inventory,forms,organisation,club,self-hosted`

### Screenshots

Needed: "iPhone with Dynamic Island (medium display)", that is 6.1"/6.3" (1206 × 2622 or 1179 × 2556; App Store
Connect refuses 6.9" there), and iPad 13" (2064 × 2752). The Simulators "iPhone 17 Pro" and "iPad Pro 13-inch
(M5)" give these sizes. Shots from a 6.9" Simulator can be scaled: `sips -z 2622 1206 in.png --out out.png`.
Build with `SIMULATOR=<UDID> client/mobile/build-simulator.sh --run`, open a
demo server, then `xcrun simctl io <UDID> screenshot shot.png`. Good subjects: the server list, a table, a
record on the iPad, a printout in Quick Look, the lock. Use demo data only, never real pupils.

Tips from the first set (December 2026, German, in `store-screenshots/`, not in git):

- Set the Simulator to German first (`xcrun simctl spawn <UDID> defaults write -g AppleLanguages -array de-DE`,
  then reboot it), so Quick Look and the system texts match the German store page.
- A clean status bar: `xcrun simctl status_bar <UDID> override --time 9:41 --batteryState discharging
  --batteryLevel 100 --wifiBars 3 --cellularBars 4`.
- iPad 13" also accepts landscape (2752 × 2064); with the sidebar, landscape looks better than portrait.
- For "Mit Face ID sperren", enroll Face ID in the Simulator first (see README).
- Typing into the Simulator: put the text on its clipboard with `xcrun simctl pbcopy <UDID>`, then Einsetzen.

## Review notes

Apple's reviewers need a server they can sign in to, with demo data (a demo server, never one with real
people), and an account for it. Enter the address and the account under App Review Information → Sign-In
Information; do not put the password into this repository.

```text
DataFluss connects to a DataFluss server, which schools and organisations run themselves (open source, https://github.com/rana-gmbh/DataFluss). To try it: tap "Server hinzufügen" / "Add server", enter the address below, open the server and sign in with the demo account.

Server address: <demo server address>
User name and password: see Sign-In Information.

Native features of the app beyond the server's pages:
- Settings (gear icon on the start screen): "Lock with Face ID" locks the app with Face ID, Touch ID or the device passcode and hides its pages in the app switcher.
- Quick actions: a long press on the app icon lists the servers opened last.
- Printouts (for example a list as PDF) and downloads open in Quick Look with Share, Print and Save to Files.
- Keyboard shortcuts on the iPad: ⌘R, ⌘[, ⌘], ⇧⌘L.
- Several servers, each with its own sign-in; "Sign out on this device" in a server's actions.
```
