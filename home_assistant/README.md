# Home Assistant (AP8)

Zeigt für E-Auto, Waschtrockner und Spülmaschine: Was kostet es, **jetzt** zu starten, und wann ist die **beste Zeit** im
Zeitraum mit bekannten Börsenpreisen? Für jeden Verbraucher lässt sich einstellen, wann er fertig sein soll. Preise und
Wetter kommen live per API, Tarif, PV-Anlage, Haushaltslast und Geräteprofile aus dem Modell der Streamlit-App (`dene_shift`).

| Datei | Inhalt |
|---|---|
| `dene_ha/live.py` | Börsenpreis (Energy-Charts), Einstrahlung und Außentemperatur (Open-Meteo, DWD ICON) |
| `dene_ha/modell.py` | Preise, PV-Überschuss und Profile aus `dene_shift`, einmal je Viertelstunde |
| `dene_ha/plan.py` | Vergleich „jetzt“ und „beste Zeit“, Vereinfachungen |
| `dene_ha/speicher.py` | Gemeinsame Planung mit Batteriespeicher (MILP), Vereinfachungen |
| `dene_ha/heizung.py` | Wärmepumpe: normaler Thermostat gegen optimiert, Vereinfachungen |
| `dene_ha/loeser.py` | Löser HiGHS statt CBC |
| `packages/dene.yaml` | Einstellungen, Sensor `sensor.dene_optimierung`, Automation |
| `dashboard.yaml` | Dashboard „DENE Optimierung“ (braucht die apexcharts-card) |

**Verschiebung aktivieren:** Der Schalter hält die gerade angezeigte beste Zeit fest. Das virtuelle Gerät
(`binary_sensor.dene_eauto`, `…_waschtrockner`, `…_spuelmaschine`) wartet, läuft in dieser Zeit und meldet danach „Fertig“.
Echte Geräte werden nicht geschaltet. Zum Neuplanen den Schalter aus- und wieder einschalten.

**E-Auto:** Die Ladung wird wie in der Streamlit-App auf die günstigsten Viertelstunden bis zur Abfahrt verteilt (4,14 bis 11 kW).
Das virtuelle Gerät macht dazwischen Pause. Mit dem Schalter „Ladung aufteilen“ aus lädt es am Stück mit 11 kW zur besten Zeit. „Jetzt“ heißt weiterhin: sofort am Stück mit 11 kW.

**Verschiebung in die Sonne:** Reicht der PV-Überschuss (PV-Leistung minus Haushaltslast) in jeder Viertelstunde für das ganze
Programm, gelten nur diese Startzeiten, wie in der Streamlit-App. Sonst entscheidet der niedrigste Preis, Solarstrom zählt
dabei mit der entgangenen Einspeisevergütung (7,7 ct/kWh, 0 bei negativem Börsenpreis).

**Batteriespeicher:** Mit eingeschaltetem Speicher plant dieselbe Optimierung wie in der Streamlit-App alle Verbraucher gemeinsam.
Angezeigt werden dann Laden, Entladen und Ladestand, keine Kosten je Gerät. Er lädt nur PV-Überschuss, auf Wunsch auch Netzstrom.
Beim ersten Einschalten wird der Ladestand ab Mitternacht nachgerechnet: leerer Speicher um 0 Uhr, danach PV-Überschuss über dem
Standardlastprofil laden und bei Bedarf entladen (ohne E-Auto). Später folgt er dem jeweils letzten Plan.

**Wärmepumpe:** Dasselbe Modell wie in der Streamlit-App (Gerät, Gebäude, Warmwasser, Heizstab), mit der vorhergesagten
Außentemperatur für Hameln (Standort von SFH28, wie im Daten-Logbuch). Verglichen wird mit einem normalen Thermostat (20,5 °C), beide starten gleich. Die Rechnung dauert einige
Sekunden. Raumtemperatur und Warmwasser sind gerechnet und laufen von Plan zu Plan weiter. Mit Batteriespeicher stehen keine Kosten dabei.

**Diagramme:** „Wer deckt die Grundlast?“ teilt das Standardlastprofil H25 auf Solar, Speicher und Netz auf. Solar- und Speicherstrom
gehen dabei zuerst in die Grundlast, erst der Rest in die Geräte. Das Speicherdiagramm zeigt Laden, Entladen und Ladestand.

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
