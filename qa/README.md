# Visuelle Kodi-Abnahme

Die GitHub-Actions-VM baut einen Debian-13-Container mit dem Kodi-Paket der Distribution. Nach dem Image-Build läuft der Container ohne Netzwerkzugang. Im Container laufen Kodi 21, Mesa mit Software-Rendering und ein X11-Display mit 1280 × 720 Pixeln. Der Test bricht bei einer anderen Kodi-Hauptversion ab. Der lokale Kodi-Profilordner des Entwicklers wird nicht eingebunden.

Auf einer Linux-VM mit Docker, aus dem Repository-Hauptverzeichnis:

```sh
python3 tools/package.py
bash qa/run-kodi-vm.sh dist qa-results
```

Die Routine entpackt die beiden Release-ZIPs in ein frisches Profil und aktiviert die Add-ons über Kodi. Sie erzeugt acht kurze Testfilme, zwei Serien mit je zwei Staffeln, lokale Metadaten und Poster. Kodi scannt diese Quellen mit seinem lokalen Scraper. Für die Zuweisung des Scrapers konfiguriert der Test zwei Einträge im temporären Profil bei beendetem Kodi.

Die Bedienung erfolgt über X11-Pointerereignisse an den Bildschirmkoordinaten der Schaltflächen. Pro Tap wird genau ein Druck mit anschliessendem Loslassen gesendet. Escape, Rechtsklick und langes Drücken decken zusätzliche Eingabepfade ab. Der Test überprüft die gerenderten Film- und Seriennamen per OCR, den tatsächlichen Player-Titel per Kodi-API sowie die Sichtbarkeit der unerwünschten Kodi-Fenster. Er blättert durch die Filme, sperrt Disney und Bluey, prüft die PIN, startet Filme und Episoden, hält einen Film an und prüft beide Sperren nach einem Kodi-Neustart.

`qa-results/` enthält die SHA-256-Werte der getesteten Pakete, die Schrittfolge in `events.jsonl`, Kodi-Protokolle und Screenshots. `passed.json` entsteht erst nach Abschluss aller Prüfungen. Bei einem Fehler bleibt der letzte sichtbare Frame in `failure.png`. Für einen zweiten Lauf einen neuen Ausgabeordner wählen.

Das X11-Modell prüft die Einmal-Aktivierung durch Zeigerereignisse. Digitizer-Latenz und native Mehrfinger-Gesten auf Android, iOS und Linux-Touchhardware erfordern einen Gerätetest.
