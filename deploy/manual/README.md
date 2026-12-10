# Tacto von Hand prüfen

Nach dem [Start der Proxmox-VM](../proxmox/README.md) in der Weboberfläche die VM auswählen und **Konsole** öffnen. Der Gast zeigt Kodi im Querformat. Alle Videos sind generierte, 90 Sekunden lange Testmuster. Ab der Mitte wechselt eine Farbfläche von Rot auf Blau. So lässt sich erkennen, ob das Vorschaubild zur Zielposition gehört. Diese Testinstallation hat keine Audioausgabe.

| Was prüfen? | Bedienung | Erwartetes Ergebnis |
| --- | --- | --- |
| Normale Bibliothek | Auf der Kodi-Startseite Filme oder Serien öffnen. Einen Titel auswählen und oben auf **ⓘ** tippen. | Die Kodi-Informationsansicht zeigt die Metadaten und vorhandenen Grafiken des gewählten Titels. |
| Freie Navigation | Von einem Filmset zurück bis zum Hauptmenü gehen, dann Bluey und eine Staffel öffnen. | Das Kodi-Hauptmenü und die übrigen Bibliotheksbereiche sind erreichbar. |
| Optionaler Kiosk | Unter **Skin konfigurieren → Allgemein** den Kiosk aktivieren und eine PIN festlegen. Verschiedene Bibliotheksbereiche öffnen. Danach oben das Schloss antippen. | Der Kiosk schützt die Einstellungen. Die PIN schaltet ihn wieder aus. |
| Zeitvorschau | Moon Harbour abspielen, die Zeitleiste über die Mitte ziehen und loslassen. Mit Paper Boats wiederholen. | Vorschau und Zielzeit folgen dem Zeiger. Moon Harbour hat vorbereitete Bilder. Für Paper Boats liefert Kodi das Bild vom Decoder. |

Bei einem Update bleibt die vorhandene Testbibliothek erhalten. Manche Beispieltitel der Version 0.1 enthalten nur Titel und Jahr. Handlung, Besetzung und Fanart lassen sich mit einem entsprechend gepflegten Titel aus einer eigenen Kodi-Quelle oder mit der Beispielbibliothek einer frischen 0.2-VM prüfen.

## Ein Video per JSON-RPC starten

Diese Befehle in der **Proxmox-Shell** ausführen. Der Helfer im Container schickt einen gewöhnlichen HTTP-JSON-RPC-Aufruf an den bereits laufenden Kodi-Player. Die Zugangsdaten bleiben in der VM. In den Beispielen bei Bedarf die VM-ID 9210 ersetzen.

```bash
tacto_rpc() {
  qm guest exec 9210 -- /usr/bin/docker compose \
    --project-directory /opt/tacto/deploy/manual \
    -f /opt/tacto/deploy/manual/compose.yaml exec -T kodi \
    python3 /opt/tacto/demo/rpc.py "$@"
}
tacto_rpc VideoLibrary.GetMovies
tacto_rpc VideoLibrary.GetEpisodes
```

Eine tatsächlich zurückgegebene ID einsetzen. Filme und Episoden lassen sich auch bei aktiviertem Skin-Kiosk per JSON-RPC starten.

```bash
tacto_rpc Player.Open '{"item":{"movieid":1}}'
tacto_rpc Player.GetActivePlayers
```

## Betrieb auf einem bestehenden Docker-Server

Wer den [Proxmox-Installer](../proxmox/README.md) verwendet, hat den folgenden Dienst bereits. Für einen separaten Docker-Host sind Docker Engine und Compose v2 erforderlich. Im Repo auf dem Server ausführen:

```bash
cd deploy/manual
install -d -m 0700 "$HOME/.config/tacto-demo"
export TACTO_VNC_PASSWORD_FILE="$HOME/.config/tacto-demo/vnc_password"
if [ ! -e "$TACTO_VNC_PASSWORD_FILE" ]; then
  (umask 077; python3 -c 'import secrets; print(secrets.token_hex(4))' > "$TACTO_VNC_PASSWORD_FILE")
fi
chmod 0444 "$TACTO_VNC_PASSWORD_FILE"
docker compose up --build -d --wait
```

Der Containerbenutzer muss die eingebundene Datei lesen können. Das private Verzeichnis auf dem Host begrenzt den Zugriff anderer Benutzer. Zur Bedienung per Browser auf dem Arbeitsplatz einen SSH-Tunnel zum Docker-Host öffnen:

```sh
ssh -N -L 6080:127.0.0.1:6080 BENUTZER@SERVER
```

Im Browser `http://127.0.0.1:6080/` öffnen und das generierte Passwort eingeben. Nur der Webzugang wird an die Loopback-Adresse des Servers gebunden. Im Docker-Volume `kodi-home` liegen die Bibliothek, die Kiosk-Sperre und Kodis übrige Einstellungen. `docker compose stop` hält die Umgebung an, `docker compose start` setzt sie mit demselben Profil fort.
