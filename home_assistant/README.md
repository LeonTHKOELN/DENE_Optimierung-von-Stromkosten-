# Home Assistant (AP8)

Plant jeden Tag mit Live-Daten: Sobald die Börsenpreise für morgen da sind (ca. 13 Uhr), rechnet dasselbe Modell wie in der
Streamlit-App (`dene_shift`) einen Betriebsplan von jetzt bis morgen 24 Uhr. Das Dashboard zeigt Kosten, Vorschlag je Gerät,
Leistung und Ladestand. Alle Geräte sind virtuell.

| Datei | Inhalt |
|---|---|
| `dene_ha/live.py` | Börsenpreis (Energy-Charts) und Einstrahlung (Open-Meteo, DWD ICON) |
| `dene_ha/plan.py` | Plan „wie geplant“ und „optimiert“, Prüfungen, Modellgrenzen |
| `packages/dene.yaml` | Einstellungen, Sensor `sensor.dene_optimierung`, Automation |
| `dashboard.yaml` | Dashboard „DENE Optimierung“ (braucht die apexcharts-card) |

## Einrichtung

Im Add-on „Terminal & SSH“:

```bash
git clone -b home-assistant https://github.com/LeonTHKOELN/DENE_Optimierung-von-Stromkosten-.git /config/dene_optimierung
sh /config/dene_optimierung/home_assistant/einrichten.sh
ha core check
ha core restart
```

`einrichten.sh` ersetzt die Pfade des früheren Repos. Ohne diese Einträge kommt in die `configuration.yaml`:

```yaml
homeassistant:
  packages: !include_dir_named dene_optimierung/home_assistant/packages
lovelace:
  dashboards: !include dene_optimierung/home_assistant/dashboards.yaml
```

Zusatzpakete (pandas, holidays, pulp, highspy) liegen in `/config/dene_pakete`. Fehlen sie oder bekommt Home Assistant eine
neue Python-Version: Entwicklerwerkzeuge → Aktionen → `shell_command.dene_pakete` ausführen, Ergebnis in `/config/dene_pakete.log`.

Aktualisieren: `cd /config/dene_optimierung && git pull`, danach Home Assistant neu starten.
Zu jedem Plan liegen alle Eingaben unter `daten/cache/home_assistant/`, damit er sich nachrechnen lässt.
