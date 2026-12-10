# Visuelle Kodi-Abnahme

Die Abnahme installiert die Release-ZIPs in ein frisches Kodi-21-Profil und baut eine lokale Testbibliothek mit Filmen, Serien, Episoden, Metadaten und Artwork auf. Unter Linux laufen Kodi, Mesa und ein virtuelles X11-Display in einem Debian-13-Container. Der laufende Container nutzt eine interne Docker-Bridge. Für den Image- und Paketbau wird Internetzugang benötigt.

```sh
python3 tools/package.py --output dist
bash qa/run-kodi-vm.sh dist qa-results
```

Die nativen Fenster und die im Player aktive Medien-ID lassen sich über Kodi JSON-RPC prüfen. Zeiger- und Touch-Ereignisse prüfen die sichtbaren Bedienelemente. Die Screenshots und Kodi-Protokolle im Workflow-Artefakt gehören zu den tatsächlich installierten ZIPs. Ein zweiter Lauf braucht einen leeren Ausgabeordner.

Für Android installiert die Abnahme dieselben Pakete auf einem Emulator mit Kodi 21.3. Die Release-Vorbereitung vergleicht die Paket-Prüfsummen beider Plattformen. Die gesonderte Proxmox-Abnahme startet den Gast mit einer vCPU und 1536 MiB RAM. Sie prüft die grafische Konsole und das Aktualisieren einer bestehenden Installation. [Android-Touchtest](android/README.md) · [Proxmox-Test-VM](../deploy/proxmox/README.md)
