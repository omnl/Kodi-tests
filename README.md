# Tacto für Kodi 21

Tacto verwendet Kodis native Bibliothek und die vollständigen Fenster von Estuary. Im normalen Betrieb stehen unter anderem Filme, Serien, Musik, Bilder, Favoriten, Add-ons, Quellen, Einstellungen und die eingerichteten TV- und Radiofunktionen zur Verfügung. Welche Bereiche auf der Startseite erscheinen, lässt sich in den Skin-Einstellungen unter **Hauptmenüeinträge** auswählen. [Startseite auf Android](docs/screenshots/android-home.png)

Wähle einen Titel in der Videobibliothek und tippe oben auf das **ⓘ**. Die Filminfo ist auch über **Kontextmenü → Informationen** erreichbar. Kodi zeigt die von deinem Scraper oder aus der NFO-Datei übernommenen Angaben, darunter Handlung, Besetzung, Bewertung, Poster und Fanart. In der Informationsansicht kannst du die verfügbaren Grafiken auswählen. Eigene Quellen, Bibliotheksknoten, Sammlungen, Staffeln und Episoden verwenden die übliche Kodi-Navigation. [Kodis Bibliotheksbedienung](https://kodi.wiki/view/Basic_controls)

![Native Kodi-Filminformation mit Poster, Fanart, Besetzung und Handlung von Moon Harbour](docs/screenshots/medieninfo.png)

## Installieren und aktualisieren

1. Beide ZIP-Dateien derselben Version herunterladen. In Kodi unter **Einstellungen → Add-ons → Aus ZIP-Datei installieren** zuerst `script.tacto`, danach `skin.tacto` installieren. Kodi kann dabei um Erlaubnis für die Installation aus unbekannten Quellen bitten.
2. Unter **Einstellungen → Benutzeroberfläche → Skin** Tacto auswählen und den Skinwechsel bestätigen.
3. Für ein Update auf einem Kodi-Gerät die beiden neuen ZIPs in derselben Reihenfolge installieren. Die Bibliothek und ihre Artwork-Zuordnungen liegen im Kodi-Profil.

Beim Umstieg von Tacto 0.1 auf 0.2 startet das Profil im normalen Kodi-Modus. Die frühere Bindung an ein Filmset oder eine Serie endet. Wer Einstellungen auf dem Touchgerät schützen möchte, aktiviert den neuen Kiosk ausdrücklich.

## Kiosk einschalten und ausschalten

Unter **Einstellungen → Benutzeroberfläche → Skin → Skin konfigurieren → Allgemein** den **Kiosk-Modus** einschalten und die gewünschte PIN bestätigen. Das Schloss oben öffnet die PIN-Eingabe zum Ausschalten. Während der Kiosk aktiv ist, bleibt die Bibliothek durchsuchbar. Die Sperre gilt für die geschützten Bedienelemente der Skin. Externe, bereits autorisierte Kodi-Fernsteuerungen verwenden weiterhin Kodis Berechtigungen.

## Touch-Player

Die Transportsteuerung bietet Symbole für Wiedergabe, Pause und Zeitsprünge. Mit einem Doppeltipp links oder rechts springt ein Video zehn Sekunden zurück oder vor. Beim Ziehen auf der Zeitleiste folgen Zielzeit und Vorschau dem Finger. Beim Loslassen übernimmt Kodi die Zielposition. Das native Wiedergabemenü bietet weitere Funktionen, darunter Audio und Untertitel.

[Zeitvorschau beim Ziehen auf der Test-VM](docs/screenshots/zeitvorschau.png)

Für Medien mit vorbereiteten Vorschaubildern liest Tacto einen WebVTT-Index. Für andere Videos mit verfügbarer Suchfunktion holt Tacto das Bild vom laufenden Decoder. Gibt ein Hardwaredecoder keine Bilder an Kodi frei, zeigt die Zeitleiste die Zielzeit. Vorbereitete Vorschaubilder funktionieren auch in diesem Fall. Für die Erzeugung der Bilder auf dem Medienserver werden FFmpeg und FFprobe benötigt.

```sh
python3 tools/generate_previews.py --interval 5 "/medien/Mein Film.mkv"
```

Über Kodi JSON-RPC kann dieselbe Wiedergabe beispielsweise mit `Player.Open` und einer vorhandenen `movieid` oder `episodeid` gestartet werden.

## Test-VM für Proxmox

Die VM verwendet eine gemeinsam genutzte vCPU, 1536 MiB RAM und eine virtuelle Platte mit 16 GiB. Nach dem Erststart öffnet **VM 9210 → Konsole → noVNC** Kodi mit der Beispielbibliothek. Für ein Update der Add-ons in der laufenden VM den Updater in der Proxmox-Shell verwenden. [Proxmox installieren oder aktualisieren](deploy/proxmox/README.md) · [Manueller Rundgang](deploy/manual/README.md)

## Bauen und prüfen

```sh
python3 -m unittest discover -s tests -v
python3 tools/package.py --output dist --expect-version 0.2.0
(cd dist && sha256sum -c SHA256SUMS)
bash qa/run-kodi-vm.sh dist qa-results
```

Der Paketbau übernimmt die vollständige Estuary-Basis aus einer festgelegten Kodi-21-Version. Die zwei fertigen ZIPs sind direkt in Kodi installierbar. Der Release-Workflow vergleicht ihre Prüfsummen mit den auf Linux und Android getesteten Paketen und erstellt bei einem Versionsbranch wie `release/v0.2.0` einen Release-Entwurf. [Linux-Abnahme](qa/README.md) · [Android-Abnahme](qa/android/README.md)

Tactos eigene Bestandteile stehen unter GPL-2.0-or-later. Estuary stammt von Team Kodi. Die Pakete enthalten die zugehörigen Lizenz- und Herkunftshinweise für Estuary, Artwork und Schriften. [Lizenz](LICENSE)
