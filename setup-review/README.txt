SETUP REVIEW – lokale Testversion
=================================
1. ZIP entpacken. Python 3.11+ installieren (PATH aktivieren).
2. Für Videos FFmpeg inklusive ffprobe installieren und zu PATH hinzufügen.
   Unter Windows z. B. mit winget install Gyan.FFmpeg, danach Terminal neu starten.
3. START.bat doppelklicken. Beim ersten Start werden Python-Pakete installiert.
   Sobald der Server läuft: http://127.0.0.1:8000 öffnen bzw. neu laden.
4. Admin: http://127.0.0.1:8000/admin. Das generierte Passwort steht in
   data/admin-password.txt. Nicht weitergeben oder öffentlich hochladen.
5. Testeinsendung erstellen, im Admin prüfen, Status auf Freigegeben setzen.
6. Stream-Modus im Admin öffnen. Browserfenster in OBS/Streamlabs per
   Fensteraufnahme erfassen, nicht den Adminbereich. Vollbild mit F, Leiste
   mit H aus-/einblenden; Links/Rechts = Medien, Hoch/Runter = Setups.
7. Status Bewertet erfordert 1–10 Punkte. Archivierte Setups erscheinen nicht
   im Stream. Die private Rangliste enthält auch archivierte Bewertungen.

Medien: 5 Bilder (10 MiB pro Bild), 2 Videos (100 MiB, 60 Sekunden pro Video).
Bilder werden als WebP, Videos als MP4/H.264 mit AAC umgewandelt; Metadaten
werden nach Möglichkeit entfernt. Videos können bei der Verarbeitung Zeit
und CPU benötigen. Die Datenbank und Medien liegen im Ordner data/.

Hosting: Diese Version ist NICHT online und nicht direkt auf GitHub Pages
lauffähig. Benötigt wird ein Python-Server mit persistentem Speicher, HTTPS,
FFmpeg/ffprobe und Ressourcen für die Videoverarbeitung. Der Upload-Limitwert
am Reverse Proxy muss passend (255 MiB) gesetzt werden, ebenso Timeouts,
vertrauenswürdige Proxy-Header, Speicherquoten, Backup und Missbrauchsschutz.
SETUP_HTTPS=1 für HTTPS-Cookies setzen; SETUP_ADMIN_PASSWORD als starkes
Passwort per Umgebungsvariable setzen; SETUP_DATA für persistenten Speicher.
SETUP_BRAND ändert den Namen. Farben stehen in static/style.css.
Vor öffentlichem Start: vollständige Datenschutzerklärung und ggf. Impressum
ergänzen; Löschfrist, Widerrufskontakt und Hosting klären. Die Vorlage ist
kein rechtlich geprüfter Datenschutztext. Kein öffentliches Hochladen ohne
weitere Prüfung und Härtung (u. a. Quoten, Malware-/Inhaltsprüfung, Monitoring).
Kein Hosting eingerichtet; Daten bleiben auf dem Rechner, auf dem der Server läuft.
