# Kodi-Test-VM auf Proxmox VE

Auf dem Proxmox-Server als `root` im Git-Checkout des gewünschten Tacto-Commits starten.

```sh
bash deploy/proxmox/create-vm.sh
```

Der Installer wartet, bis Kodi, der Beispieldatenbestand und die grafische Gastkonsole bereit sind. Anschliessend in der Proxmox-Weboberfläche **VM 9210 → Konsole** öffnen. Die Maus bedient die Touchziele. Für diesen Zugang genügt die bestehende Proxmox-Anmeldung.

## Voraussetzungen

- Proxmox VE 8.2 oder neuer auf einem amd64-Host mit KVM. Eine neue VM erhält **1 vCPU, 1536 MiB RAM und eine virtuelle 16-GiB-Platte**. Der Scheduler teilt die CPU-Zeit mit den anderen Gästen. Bei gleichzeitiger Auslastung erhält die Test-VM mit `cpuunits 50` geringeres Gewicht als ein Gast mit dem cgroup-v2-Standardwert 100. Für den QEMU-Prozess benötigt der Host zusätzlich etwas RAM, für Download und Import temporären Speicherplatz. [Proxmox-Dokumentation zu CPU-Gewichten](https://pve.proxmox.com/pve-docs/qm.1.html)
- Aktiver Storage für VM-Disks (Standard `local-lvm`), ein dateibasierter Storage für ISOs (Standard `local`) und eine vorhandene Netzwerkbrücke (Standard `vmbr0`). Das Gastnetz benötigt DHCP, DNS und ausgehenden Zugriff auf die Debian-Paketserver sowie die Container-Registry des Compose-Builds. Der Host lädt das Debian-Image per HTTPS.
- Auf dem Host werden Git, Bash, Python 3, OpenSSH-Werkzeuge, curl, coreutils, util-linux, qemu-img und entweder genisoimage oder xorriso benötigt. Proxmox stellt `qm`, `pvesm` und `pvesh` bereit. Das Skript verändert die Paketinstallation auf dem Host nicht.
- Der gewählte Commit muss lokal vorhanden sein. `git archive` packt exakt diesen Stand und den öffentlichen Schlüssel (sofern angegeben) auf eine NoCloud-CD. Bei einem privaten Repository genügen die Leserechte des Operators auf dem Host. Der Gast erhält die Quelldateien ohne Git-Zugangsdaten. Die CD enthält den Quelltext und gehört auf einen entsprechend geschützten Proxmox-Storage.

Beispiel für eine andere Belegung:

```sh
bash deploy/proxmox/create-vm.sh --vmid 9240 --storage fast-lvm --iso-storage local --bridge vmbr1 --revision HEAD
```

`--revision` akzeptiert einen lokal auflösbaren Commit oder Tag (Standard `HEAD`, alternativ `TACTO_REVISION`). Der Installer löst den Wert vor dem Packen zur vollständigen Commit-ID auf. Bei erneutem Aufruf mit identischer VM-ID, Revision, Erstellungsprofil und Betreiber-Schlüssel startet er die vorhandene VM bei Bedarf und prüft ihre Bereitschaft. Bei einer anderweitig belegten VM-ID bricht er ab.

## Tacto in einer bestehenden VM aktualisieren

Starte die vorhandene Tacto-VM und beende eine laufende Wiedergabe. Für einen neuen Teststand auf `main` diese Befehle als `root` in der **Proxmox-Shell** ausführen. Sie funktionieren auch, wenn das Repository beim Einrichten auf einen bestimmten Commit gesetzt wurde.

```sh
cd /root/tacto-testvm &&
git fetch origin main &&
git checkout --detach FETCH_HEAD &&
bash deploy/proxmox/update-addons.sh
```

Der letzte Befehl aktualisiert `script.tacto` und `skin.tacto` über den Guest Agent in VM 9210. Kodi startet dabei kurz neu. Bibliothek, Wiedergabestände und Einstellungen liegen im vorhandenen Profil. Der Wechsel von 0.1 auf 0.2 öffnet die normale Kodi-Oberfläche. Falls gewünscht, den neuen Kiosk in den Skin-Einstellungen aktivieren. Spätere Updates desselben Kiosk-Modells übernehmen dessen Status und PIN. Der Updater prüft die geladenen Versionen und den Kiosk-Status. Schlägt die Aktivierung fehl, stellt er den vorherigen Stand wieder her. Nach der Erfolgsmeldung kannst du **VM 9210 → Konsole** wieder öffnen. Dieser Weg funktioniert auch für die früheren Test-VMs ohne SSH-Zugang.

Bei einer abweichenden VM-ID ergänze `--vmid`. Mit `--revision` kannst du einen bestimmten lokalen Commit oder Release-Tag als Paketquelle wählen. So spielst du bei Bedarf auch den vorherigen getesteten Stand wieder ein. Für einen Tag zuerst `git fetch origin --tags` ausführen. Beispiel für einen bereits eingerichteten Testgast mit anderer ID und dem früheren getesteten Stand:

```sh
bash deploy/proxmox/update-addons.sh --vmid 9240 --revision 346629c65733ab6f154cee8c4cb45f46d4718e65
```

Beim ersten Paketbau für 0.2 lädt der Proxmox-Knoten die Estuary-Basis von Debian und die zugehörigen Kodi-Schriften von GitHub. Der Updater prüft die fest hinterlegten SHA-256-Werte und verwendet die Dateien bei weiteren Builds aus seinem Cache. Die Kodi-Laufzeit und Debian werden separat gewartet.

## Umstieg vom früheren Profil mit vier vCPUs und 6 GiB

**Repository bereits geklont, VM noch nicht angelegt:** Im bestehenden Checkout zuerst das neue Installationsskript auschecken. `--revision` allein wählt nur die Quelldateien für den Gast. Bei einem unveränderten Checkout erhältst du den aktuellen Stand mit:

```sh
cd /root/tacto-testvm &&
git fetch origin main &&
git checkout --detach FETCH_HEAD &&
bash deploy/proxmox/create-vm.sh
```

**Test-VM bereits angelegt:** Prüfe in der Proxmox-Weboberfläche den Namen, die VM-ID und die Beschreibung. Das frühere Skript vergibt normalerweise den Namen `tacto-9210` und eine Beschreibung mit `Tacto manual lab`. Nur für die identifizierte Test-VM:

1. Die VM über **Herunterfahren** regulär beenden und den Zustand **gestoppt** abwarten.
2. Unter **Hardware → Prozessoren** einen Sockel und einen Kern wählen, in den erweiterten Optionen das CPU-Gewicht auf 50 setzen. Unter **Arbeitsspeicher** 1536 MiB eintragen.
3. Die vorhandene VM mit ihrer bisherigen Systemplatte starten. Darauf liegen Kodi-Profil, Kiosk-PIN und Testbibliothek. Die früher angelegte 32-GiB-Platte kann ihre Grösse behalten.

Die laufende Test-VM verbraucht Host-Ressourcen. Nach der Sitzung kannst du sie über **Herunterfahren** beenden und für die nächste Sitzung wieder starten.

## Zusätzlicher SSH- und Browserzugang

Wer den Gast auch per SSH administrieren möchte, kann beim ersten Anlegen den **öffentlichen** Schlüssel seines Rechners übergeben:

```sh
bash deploy/proxmox/create-vm.sh --vmid 9241 --ssh-key /root/operator.pub
```

Der Installer meldet die Gast-IP. Mit dem passenden privaten Schlüssel auf dem Bedienrechner den Tunnel öffnen. Die zweite Zeile in einem weiteren Terminal ausführen.

```sh
ssh -N -L 6080:127.0.0.1:6080 tacto@GAST_IP
ssh tacto@GAST_IP sudo cat /var/lib/tacto-manual/secrets/vnc_password
```

Im Browser `http://127.0.0.1:6080/vnc.html` öffnen. noVNC lauscht im Gast auf der Loopback-Adresse. Das achtstellige VNC-Passwort wird im Gast generiert und bleibt bei Neustarts erhalten. Der optionale Benutzer `tacto` hat administrative sudo-Rechte. Ohne `--ssh-key` deaktiviert cloud-init den SSH-Dienst im Gast.

## Diagnose

### Installer oder Update meldet eine belegte Sperre

Installer und Updater teilen sich pro VM eine Sperre auf dem Proxmox-Knoten. Die grafische Kodi-Konsole kannst du auch bei belegter Sperre öffnen. Zum Prüfen in der Proxmox-Shell:

```sh
fuser -v /run/lock/tacto-proxmox-9210.lock
qm guest exec 9210 -- cat /var/lib/tacto-manual/status
```

`fuser` zeigt die Prozesse, die die Datei geöffnet haben. Die Befehlszeile zu einer angezeigten PID erhältst du mit `ps -p PID -o pid,ppid,etime,args`. Läuft `create-vm.sh` oder `update-addons.sh`, lass den Vorgang abschliessen. Während der ersten Installation kann der Gast `Provisioning started` melden oder der Guest Agent noch starten. Bei `Ready` öffne **VM 9210 → Konsole → noVNC**.

Bei älteren Installern kann ein Kindprozess die Sperre über die Laufzeit des Skripts hinaus halten. Falls ausschliesslich QEMU/KVM von VM 9210 die Datei offen hat und die Ersteinrichtung abgeschlossen ist, kannst du zum nächsten Update **diese VM** regulär herunterfahren, den Zustand **gestoppt** abwarten und sie über Proxmox wieder starten. Die Sperrdatei bleibt an ihrem Platz, damit alle Aufrufe dieselbe Datei verwenden.

### Erststart prüfen

Der Erststart installiert Gastpakete und baut das Compose-Image. Standardmässig wartet der Installer bis zu 30 Minuten. `--wait-seconds 3600` verlängert dieses Fenster. Der Proxmox Guest Agent liefert Status und Protokoll:

```sh
qm guest exec 9210 -- cat /var/lib/tacto-manual/status
qm guest exec 9210 -- tail -n 100 /var/log/cloud-init-output.log
qm guest exec 9210 -- cat /var/lib/tacto-manual/ready
```

Unter `ready` steht die geprüfte Revision erst nach erfolgreichem Container- und Konsolenstart. Vor dem Start des Guest Agents zeigt die serielle VM-Konsole den Bootfortschritt (`qm terminal 9210`). Für eine Migration muss die Seed-CD auf dem Zielknoten verfügbar sein. Bei einem fehlgeschlagenen Proxmox-Import meldet das Skript VM-ID und ISO; es entfernt keine fremden oder teilweise angelegten VMs.

## Reproduzierbare Bootmedien

`fetch-image.sh` verwendet Debians offizielles **trixie generic amd64 20260525-2489** und kontrolliert das gesamte QCOW2 mit dem fest hinterlegten SHA-512-Digest. Bei Übertragungsfehlern wiederholt curl die Anfrage und wechselt anschliessend auf den [CDN-Spiegel des Debian Cloud Teams](https://cloudfront.debian.net/cdimage/cloud/). Für beide Quellen gilt dieselbe Prüfsumme. Ein abweichendes lokales Image führt zum Abbruch. Im Proxmox-Installer liegt der verifizierte Download im Standard-Cache `/var/cache/tacto-proxmox` (überschreibbar über `TACTO_IMAGE_CACHE`). Die Prüfsumme stammt aus [Debians Cloud Image Finder](https://cloud-image-finder.debian.net/i/debian-13-generic-amd64-20260525-2489).

Der QEMU-Abnahmetest und der Proxmox-Installer verwenden dieselben Hilfen. Beispiele für einen Linux-Rechner mit QEMU:

```sh
bash deploy/proxmox/fetch-image.sh debian.qcow2
bash deploy/proxmox/build-seed.sh --revision HEAD --ssh-key operator.pub --output seed.iso
```

Die Seed-CD hat die Volume-ID `cidata`. Das Gast-Setup liegt im Git-Commit, der unter `revision` auf dieser CD vermerkt ist. Für einen manuellen QEMU-Boot die Debian-Disk als **Kopie** auf 16 GiB erweitern und mit einer vCPU, 1536 MiB RAM, der CD, VGA, USB-Tablet und DHCP-Netzwerk starten.
