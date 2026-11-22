# PhD-Radar für Luca

Der Monitor prüft täglich Stellen in Norwegen und Skandinavien, Deutschland,
Belgien und Luxemburg. Er sucht nach finanzierten Promotionsstellen in Theater,
Performance und künstlerischer Forschung sowie (kritischen) Medien-, Kultur- und
Kommunikationswissenschaften und angrenzender Soziologie.

Explizite Starttermine vor dem 1. August 2027 werden verworfen. Angebote ohne
Startangabe bleiben sichtbar, weil Promotionsausschreibungen den Termin häufig
erst im Gespräch festlegen. Der Timer läuft täglich um 08:35 Uhr und holt einen
verpassten Lauf nach dem nächsten Start oder Resume nach.

## Automatisch geprüfte Quellen

- Jobbnorge (insbesondere NTNU, Bergen, Oslo und weitere norwegische Hochschulen)
- University Positions, europaweiter RSS-Feed
- H-Soz-Kult, deutschsprachige Geistes-, Kultur- und Sozialwissenschaften
- University of Luxembourg
- Belgien direkt: VUB, Ghent University, KU Leuven, ULB, UCLouvain,
  University of Antwerp und UHasselt

EURAXESS bleibt eine wichtige manuelle Ergänzung. Derzeit blockiert EURAXESS
automatisierte Filter- und Folgeseiten ausdrücklich mit `Disallowed by
robots.txt` und stellt keinen dokumentierten öffentlichen Stellen-Feed bereit.
Ein Browser-Bot wäre dadurch unnötig fragil und würde die Sperre umgehen. Die
direkten Hochschulquellen plus University Positions erfassen einen großen Teil
derselben Ausschreibungen ohne dieses Problem.

## Einmalige Einrichtung

1. In Slack einen Incoming Webhook für den Channel `phd_luca` anlegen.
2. Die Secret-Datei installieren und den Webhook eintragen:

   ```sh
   sudo install -m 600 \
     /home/xunil/dev/config/nixos/services/phd-monitor.env.example \
     /etc/phd-monitor.env
   sudoedit /etc/phd-monitor.env
   ```

3. Die NixOS-Konfiguration aktivieren:

   ```sh
   sudo nixos-rebuild switch --flake /home/xunil/dev/config/nixos#laptop
   ```

4. Zunächst einen Live-Dry-Run und danach den Dienst ausführen:

   ```sh
   sudo -u phd-monitor env \
     PHD_MONITOR_CONFIG_FILE=/etc/phd-monitor.json \
     PHD_MONITOR_STATE_FILE=/var/lib/phd-monitor/state.json \
     phd-monitor --dry-run --all-current
   sudo systemctl start phd-monitor.service
   journalctl -u phd-monitor.service -n 150 --no-pager
   ```

Nützliche Diagnosebefehle:

```sh
phd-monitor --help
phd-monitor --dry-run --all-current --source vub
systemctl list-timers phd-monitor.timer
sudo systemctl status phd-monitor.service
```

Nicht geheime Suchbegriffe, Gewichte und Regionen stehen in
`phd-monitor.json`. Der Webhook bleibt außerhalb des Nix Stores in
`/etc/phd-monitor.env`; der Duplikatstatus liegt unter
`/var/lib/phd-monitor/state.json`. Eine nicht erreichbare Quelle wird im
Slack-Bericht genannt, während die anderen Quellen normal ausgewertet werden.
