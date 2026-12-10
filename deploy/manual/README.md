# Tacto von Hand prüfen

Nach dem [Start der Proxmox-VM](../proxmox/README.md) in der Weboberfläche die VM auswählen und **Konsole** öffnen. Der Gast zeigt Kodi im Querformat. Alle Videos sind generierte, 90 Sekunden lange Testmuster. Ab der Mitte wechselt eine Farbfläche von Rot auf Blau. So lässt sich erkennen, ob das Vorschaubild zur Zielposition gehört. Diese Testinstallation hat keine Audioausgabe.

| Was prüfen? | Bedienung | Erwartetes Ergebnis |
| --- | --- | --- |
| Filmset sperren | **Filmsets → Disney → Kiosk starten** öffnen, eigene Test-PIN zweimal eingeben. Mehrmals Zurück drücken. | Disney bleibt geöffnet. Nur Moon Harbour und Paper Boats sind sichtbar. |
| Sperre über Neustart | Bei gesperrtem Disney die VM über Proxmox regulär neu starten. | Kodi öffnet wieder Disney. Entsperren verlangt dieselbe PIN. |
| Serie sperren | Entsperren, zur Startseite zurückgehen und **Serien → Bluey → Kiosk starten** wählen. Eine Staffel öffnen, eine Folge starten, beenden und zurückgehen. | Beide Staffeln sind erreichbar. Zurück endet bei Bluey. |
| Zeitvorschau | Moon Harbour abspielen, in die Bildfläche klicken, die Zeitleiste über die Mitte ziehen und loslassen. Mit Paper Boats wiederholen. | Vorschau und Zielzeit folgen dem Zeiger. Moon Harbour nutzt vorbereitete Bilder, Paper Boats den Kodi-Decoder. |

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

Eine tatsächlich zurückgegebene ID einsetzen. Bei gesperrtem Disney zuerst Moon Harbour, danach einen Film aus Other Collection starten. Der erste läuft im Touch-Player. Den zweiten stoppt Tacto, sobald der Hintergrunddienst die Zugehörigkeit geprüft hat. Für Bluey entsprechend eine Folge aus Bluey und eine aus Outside Series verwenden.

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
