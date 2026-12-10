# Tacto für Kodi

Tacto ist ein deutschsprachiger Touch-Skin für die lokale Videobibliothek in Kodi 21 (Omega). Die Oberfläche ist für Tablets und fest montierte Displays im Querformat entworfen. Eine Filmkachel startet bei der ersten Berührung die Wiedergabe. Ein Filmset oder eine Serie öffnet sich mit derselben Geste. Poster, Titel und die gesamte Fläche darum bilden ein gemeinsames Touchziel.

![Tactos Startansicht mit den drei direkt bedienbaren Bereichen Filme, Filmsets und Serien, aufgenommen im Android-Emulator mit Kodi 21.3.](docs/screenshots/android-home.png)

## Installieren

1. Kodi 21 starten. Filme und Serien müssen bereits in der Kodi-Videobibliothek erfasst sein. Für den Filmset-Kiosk muss Kodi die Filme einem Filmset zugeordnet haben.
2. Die beiden ZIP-Dateien derselben Tacto-Version herunterladen. In Kodi unter **Einstellungen → Add-ons → Aus ZIP-Datei installieren** zuerst `script.tacto`, danach `skin.tacto` installieren. Falls Kodi die Installation blockiert, kann der Betreiber unter **System → Add-ons** die Installation aus unbekannten Quellen vorübergehend erlauben.
3. Unter **Benutzeroberfläche → Skin** Tacto auswählen und den Skinwechsel bestätigen. Für Touch muss Kodi die Maus- und Touchscreen-Unterstützung aktiviert haben.
4. Auf dem Startbildschirm **Filme**, **Filmsets** oder **Serien** antippen. Seiten lassen sich über die grossen Seitentasten wechseln. Auf Geräten, die Kodi-Wischgesten liefern, funktioniert auch ein horizontaler Wisch.

In den freien Bibliotheksansichten filtert **Titel suchen** die aktuelle Liste. Beim Beenden der Wiedergabe erscheint die vorherige Ansicht wieder.

Für ein Update auf einem regulären Kodi-Gerät zuerst den Kiosk mit der PIN entsperren, falls er aktiv ist. Anschliessend die beiden ZIPs aus dem gewünschten Release über **Aus ZIP-Datei installieren** über die vorhandenen Add-ons installieren, zuerst `script.tacto`, danach `skin.tacto`. Wer zuvor entsperrt hat, öffnet danach den gewünschten Bereich und aktiviert **Kiosk starten** erneut. In der Proxmox-Test-VM kann der Kiosk beim Update gesperrt bleiben. [Updatebefehl für die Proxmox-Shell](deploy/proxmox/README.md#tacto-in-einer-bestehenden-vm-aktualisieren)

Adamsbuilds’ [Rotary](https://adamsbuilds.github.io/repo/) diente als Gestaltungsreferenz für die Bedienung auf Mobilgeräten. Tactos Skin, Grafiken und Navigationscode wurden eigenständig entwickelt.

## Touch-Player

Tippen ins Bild blendet die Wiedergabesteuerung ein. Ein Doppeltipp links springt zehn Sekunden zurück, rechts zehn Sekunden vor. Für beide Sprungrichtungen gibt es auch sichtbare Tasten. Die Trefferfläche der Zeitleiste ist 52 Einheiten hoch, obwohl die sichtbare Linie nur 6 Einheiten misst (Skin-Raster 1280 × 720). Damit lässt sich die Zeitleiste auch oberhalb und unterhalb der Linie greifen. Die Gestaltung orientiert sich an [YouTubes mobiler Zeitnavigation](https://support.google.com/youtube/answer/12825599?hl=de) und an [Androids Empfehlungen für zugängliche Bedienelemente](https://developer.android.com/guide/topics/ui/accessibility/apps).

Beim Ziehen des Zeitbalkens folgen Vorschaubild und Zielzeit dem Finger. Beim Loslassen übernimmt der Player die Zielposition. Für eine durchsuchbare Datei ohne vorbereitete Bilder verwendet Tacto den laufenden Kodi-Decoder. Ein spielendes Video pausiert dafür beim Ziehen und läuft beim Loslassen an der Zielposition weiter. Ein bereits pausiertes Video bleibt pausiert. Bei einem Medium mit Vorschaubildern kann die Wiedergabe während der Vorschau an der bisherigen Stelle weiterlaufen. Streams unterstützen die Zeitleiste, soweit ihr Kodi-Player das Suchen ermöglicht.

Eine [unveränderte Aufnahme aus Kodi](docs/screenshots/zeitvorschau.png) zeigt das Ziehen im pausierten Testfilm: Die Vorschau steht bei 0:27, die Wiedergabe noch bei 0:44. Das farbige Testmuster dient der automatischen Bildkontrolle.

Wer für eine Mediathek Vorschaubilder vorbereiten möchte, kann auf dem Medienserver FFmpeg und FFprobe verwenden. Dieses Beispiel erzeugt neben der Datei einen Ordner mit WebVTT-Index und Bildern im Abstand von fünf Sekunden:

```sh
python3 tools/generate_previews.py --interval 5 "/medien/Mein Film.mkv"
```

### Wiedergabe aus einer Fernsteuerung

Tacto erkennt laufende Videos auch nach einem normalen Kodi-Aufruf wie `Player.Open`. Die Fernsteuerung kann über dieselbe Kodi-Sitzung pausieren, suchen, den Titel wechseln oder stoppen. Tacto übernimmt Titel und Wiedergabeposition des aktiven Players.

Beispiel für einen bereits eingerichteten Kodi-Client (42 ist eine beispielhafte Episoden-ID aus der Kodi-Bibliothek):

```json
{"jsonrpc": "2.0", "id": 1, "method": "Player.Open", "params": {"item": {"episodeid": 42}}}
```

Innerhalb eines gesperrten Bereichs prüft Tacto die Kodi-Bibliothekszuordnung auch für extern gestartete Videos. Ein direkter Dateipfad ohne Medien-ID muss mit einem Bibliothekseintrag im Bereich übereinstimmen. Kodis native JSON-RPC-Schnittstelle führt eingehende Befehle selbst aus. Der Tacto-Hintergrunddienst prüft eine bereits gestartete Wiedergabe und stoppt fremde Inhalte. Dabei kann kurz ein fremdes Bild erscheinen oder Ton hörbar werden. Ein Gerät mit strenger Inhaltsfreigabe sollte den nativen Kodi-Fernzugriff nur vertrauenswürdigen Clients zugänglich machen.

## Einen Bereich sperren

| Gewünschter Bereich | Bedienung | Verhalten bei aktivem Kiosk |
| --- | --- | --- |
| Disney-Filmset | **Filmsets → Disney → Kiosk starten** | Nur die zum gewählten Set gehörenden Filme werden angezeigt und abgespielt. |
| Serie Bluey | **Serien → Bluey → Kiosk starten** | Staffeln und Folgen bleiben erreichbar. Zurück führt von der Staffel zu Bluey und endet dort. |

Beim Sperren eine PIN mit 4 bis 12 Ziffern zweimal eingeben. **Entsperren** verlangt dieselbe PIN. Der Kiosk merkt sich den gewählten Bereich im aktiven Kodi-Profil und öffnet ihn nach einem Neustart wieder. Fünf falsche Eingaben lösen eine 30-sekündige Wartezeit aus. Die Verbindung zur Bibliothek wird über Typ und Datenbank-ID geprüft. Wird ein gesperrter Titel gelöscht oder umbenannt, kann der Betreiber mit der PIN entsperren und den Bereich neu wählen.

Der Kiosk gilt für die Kodi-Oberfläche bei aktivem Tacto-Skin. Für ein öffentlich zugängliches Gerät gehören App-Pinning oder ein gesperrtes Betriebssystemkonto und der Schutz des Profilverzeichnisses zur Geräteeinrichtung. Wer administrative Kontrolle über das Betriebssystem, andere Kodi-Add-ons oder eine freigegebene Kodi-Fernsteuerung hat, hat eigene Zugriffsmöglichkeiten. Der Test-HTTP-Server läuft ausschliesslich in der isolierten Testumgebung.

**Wiederherstellung durch den Gerätebetreiber.** Bei verlorener PIN Kodi vollständig beenden und die Datei `special://profile/addon_data/script.tacto/kiosk.json` im aktiven Benutzerprofil sichern und aus diesem Verzeichnis verschieben. Beim nächsten Start öffnet Tacto die freie Bibliothek. Beschädigte Sperrdaten lassen die Oberfläche bis zur Reparatur gesperrt.

## Bauen und prüfen

### Manuelle Test-VM für Proxmox

Die Test-VM läuft mit einer gemeinsam genutzten vCPU, 1,5 GiB RAM und einer virtuellen 16-GiB-Platte. Sie enthält acht Testfilme, die Filmsets Disney und Other Collection sowie zwei Serien. Nach dem Start öffnet **VM 9210 → Konsole** die Tacto-Oberfläche. Ein eigenes Bibliotheksprofil speichert PIN und Kiosk-Bereich über Neustarts. [Installation auf Proxmox](deploy/proxmox/README.md) · [Rundgang und JSON-RPC-Test](deploy/manual/README.md)

### Automatisierte Abnahme

```sh
python3 -m unittest discover -s tests -v
python3 tools/package.py --output dist --expect-version 0.1.0
(cd dist && sha256sum -c SHA256SUMS)
bash qa/run-kodi-vm.sh dist qa-results
```

Die Python-Tests prüfen die Navigation, die Eingabeziele, den gesperrten Bereich, die PIN-Persistenz und das Paketformat. Der VM-Test startet echtes Kodi mit generierten lokalen Testvideos. Er vergleicht die sichtbaren Titel per OCR, prüft die tatsächlich laufende Wiedergabe und startet Kodi für die Persistenztests neu. Das Produktionsprofil wird dabei nicht benötigt. Voraussetzungen und Testausgaben sind in [qa/README.md](qa/README.md) beschrieben.

Eine zweite VM startet Kodi 21.3 in einem Android-Emulator. Sie sendet Android-Touchereignisse an eine zuvor nicht fokussierte Kachel, wischt durch eine mehrseitige Filmliste und betätigt die Android-Zurück-Taste an der Kiosk-Grenze. Die Einrichtung ist in [qa/android/README.md](qa/android/README.md) beschrieben.

GitHub Actions führt die Abnahme bei Pushes und Pull Requests aus. Die Freigabe prüft, dass Linux und Android dieselben Paket-Prüfsummen getestet haben. Ein erfolgreicher Kandidatenlauf legt die installierbaren ZIPs und `SHA256SUMS` als Workflow-Artefakt ab. Ein Versions-Tag muss mit beiden Add-on-Manifesten übereinstimmen. Die Release-Vorbereitung startet über einen Push auf einen Branch der Form `release/vX.Y.Z`, beispielsweise `release/v0.1.0`. Branchversion, beide Add-on-Manifeste und die zugehörigen Versionshinweise unter `docs/releases/X.Y.Z.md` müssen zusammenpassen. Nach beiden erfolgreichen VM-Abnahmen legt GitHub Actions einen **Release-Entwurf** für den getesteten Commit an und hängt die zwei geprüften ZIPs sowie `SHA256SUMS` an. Bei einem bestehenden Release mit derselben Version oder einem auf einen anderen Commit zeigenden Tag meldet der Workflow den Konflikt. Die öffentliche Freigabe erfolgt manuell im GitHub-Entwurf.

## Projekt

- `addons/skin.tacto/` enthält die Kodi-Fenster, Schriftdefinitionen und Texturen.
- `addons/script.tacto/` enthält Touch-Browser, Player, Kiosk-Verwaltung und Hintergrunddienst.
- `qa/` enthält die visuelle Abnahme. `tools/package.py` erzeugt die Installationspakete.

Quellcode und eigene Grafiken stehen unter GPL-2.0-or-later. Der vollständige Lizenztext steht in [LICENSE](LICENSE).
