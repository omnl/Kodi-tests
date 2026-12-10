# Android-Touchtest

`bash qa/android/run.sh dist android-results` startet ein neues AVD mit Android 10 (API 29, x86) auf einem Linux-x86_64-Runner mit KVM. Erforderlich sind Android SDK Command-line Tools, ADB, Java, `/usr/bin/python3` mit Pillow, FFmpeg, Tesseract, curl und `setfacl`. GitHub Actions provisioniert diese Umgebung. Das Skript reserviert Emulator-Port 5582 und den lokalen JSON-RPC-Port 8080.

Der Test installiert die Kandidaten-ZIPs in ein leeres Kodi-Profil und scannt lokale Testmedien samt NFO, Postern und Fanart. ADB sendet einzelne Touchkontakte auf die native Startseite und die Info-Schaltfläche. Die Abnahme vergleicht die sichtbaren Inhalte per OCR mit den Kodi-Fenstern für Serien, Filme und Filminformationen. Sie prüft Metadaten und Artwork sowie die Wiedergabe aus dem Informationsdialog und über JSON-RPC.

Für den Player installiert die VM ein temporäres Instrumentierungs-APK. Es sendet mittels `UiAutomation.injectInputEvent` eine zusammenhängende Folge aus DOWN, MOVE und UP. Bei 30 und 70 Prozent prüft der Test Bild, Zeit und Abspielposition vor und nach dem Loslassen. Eine Datei bringt einen Vorschaubildindex mit, eine zweite nutzt den Decoder. Doppeltipps links und rechts müssen die Wiedergabe um jeweils zehn Sekunden versetzen.

Ein frisches Profil startet mit ausgeschaltetem Kiosk. Der Test aktiviert ihn in den Skin-Einstellungen, gibt die PIN zweimal ein und startet Kodi neu. Danach öffnet er die normale Filmbibliothek und hebt die Sperre am Schloss in der Kopfzeile mit derselben PIN auf. `passed.json` entsteht nach allen Prüfungen. Screenshots, OCR-Ausgaben, Ereignisse, Kodi-Log und ein Fehlerbild stehen im Workflow-Artefakt.

Getestet wird das signierte 32-Bit-x86-APK von Kodi 21.3 aus dem [Kodi-Mirror](https://mirrors.kodi.tv/releases/android/x86/). Dateigrösse und SHA-256 sind unabhängig vom Download erfasst. Das Skript prüft zusätzlich per Android `apksigner` die Signatur und den SHA-256-Fingerabdruck des Signaturzertifikats. [Prüfdaten für dieses Release](https://www.apkmirror.com/apk/xbmc-foundation/kodi/kodi-21-3-release/kodi-21-3-3-android-apk-download/)
