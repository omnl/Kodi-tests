# Kodi-Test-VM auf Proxmox VE

Auf dem Proxmox-Server als `root` im Git-Checkout des gewünschten Tacto-Commits starten.

```sh
bash deploy/proxmox/create-vm.sh
```

Der Installer wartet, bis Kodi, der Beispieldatenbestand und die grafische Gastkonsole bereit sind. Anschliessend in der Proxmox-Weboberfläche **VM 9210 → Konsole** öffnen. Die Maus bedient die Touchziele. Für diesen Zugang genügt die bestehende Proxmox-Anmeldung.

## Voraussetzungen

- Proxmox VE 8.2 oder neuer auf einem amd64-Host mit KVM. Der Installer reserviert vier vCPUs, 6 GiB RAM und eine virtuelle 32-GiB-Platte. Für das Cloud-Image und den Import wird zusätzlich temporärer Speicher auf dem Host benötigt.
- Aktiver Storage für VM-Disks (Standard `local-lvm`), ein dateibasierter Storage für ISOs (Standard `local`) und eine vorhandene Netzwerkbrücke (Standard `vmbr0`). Das Gastnetz benötigt DHCP, DNS und ausgehenden Zugriff auf die Debian-Paketserver sowie die Container-Registry des Compose-Builds. Der Host lädt das Debian-Image per HTTPS.
- Auf dem Host werden Git, Bash, Python 3, OpenSSH-Werkzeuge, curl, coreutils, util-linux, qemu-img und entweder genisoimage oder xorriso benötigt. Proxmox stellt `qm`, `pvesm` und `pvesh` bereit. Das Skript verändert die Paketinstallation auf dem Host nicht.
- Der gewählte Commit muss lokal vorhanden sein. `git archive` packt exakt diesen Stand und den öffentlichen Schlüssel (sofern angegeben) auf eine NoCloud-CD. Bei einem privaten Repository genügen die Leserechte des Operators auf dem Host. Der Gast erhält die Quelldateien ohne Git-Zugangsdaten. Die CD enthält den Quelltext und gehört auf einen entsprechend geschützten Proxmox-Storage.

Beispiel für eine andere Belegung:

```sh
bash deploy/proxmox/create-vm.sh --vmid 9240 --storage fast-lvm --iso-storage local --bridge vmbr1 --revision HEAD
```

`--revision` akzeptiert einen lokal auflösbaren Commit oder Tag (Standard `HEAD`, alternativ `TACTO_REVISION`). Der Installer löst den Wert vor dem Packen zur vollständigen Commit-ID auf. Bei erneutem Aufruf mit identischer VM-ID, Revision und Betreiber-Schlüssel startet er eine bereits angelegte Tacto-VM bei Bedarf und prüft deren Bereitschaft erneut. Bei einer anderweitig belegten VM-ID bricht er ab. Für den parallelen Vergleich einer anderen Revision eine freie VM-ID wählen.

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

Die Seed-CD hat die Volume-ID `cidata`; das Gast-Setup liegt im Git-Commit, der unter `revision` auf dieser CD vermerkt ist. Für einen manuellen QEMU-Boot die Debian-Disk als **Kopie** auf 32 GiB erweitern und mit der CD, VGA, USB-Tablet und DHCP-Netzwerk starten.
