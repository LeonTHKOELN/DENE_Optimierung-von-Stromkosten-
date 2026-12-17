# DENE – Lastverschiebung von Haushaltsgeräten (Kohorte 1)

Streamlit-App für AP3–AP6: Sie zeigt für einzelne Tage, wie sich Waschmaschine, Trockner,
Waschtrockner und Spülmaschine in die günstigsten Viertelstunden verschieben lassen und was das spart.

- **Lastprofil:** BDEW H25, skaliert auf 3.500 kWh/a; die Geräte sind darin enthalten. Verschieben = Gerätelast zur geplanten Zeit abziehen, zur optimalen Zeit hinzufügen
- **Preis:** Day-Ahead DE-LU + Preisbestandteile 2026 → Endkundenpreis brutto je Viertelstunde
- **Schalter:** Netzentgelt Standard (fest) oder § 14a Modul 3 (NT/ST/HT, RheinNetz 2026)
- **Geräte:** gemessene Form (DEDDIAG Haus 12), Energie und Laufzeit laut Bosch-Datenblatt (AP3-Excel)
- **Tagauswahl:** Jahreszeit × Werktag/Samstag/Sonn- und Feiertag, als konkreter Tag oder Mittelwert

## Start

```bash
pip install -r requirements.txt
streamlit run app.py
python -m pytest -q tests      # 11 Tests
```

## Börsenpreise

Die App liest alle Dateien `daten/energy_charts*<Jahr>*.csv` (Energy-Charts-Export
„Stromproduktion und Börsenstrompreise“) und führt sie zusammen.

| Datei | Day-Ahead-Preise vorhanden |
|---|---|
| `energy_charts_DE-LU_2026.csv` | 01.01.–18.12.2026, 15 min (Standardjahr der App) |
| `energy_charts_DE-LU_2025.csv` | erst ab 01.10.2025 (vorher Stundenauktion, nicht im Export) |

Für Jan–Sep 2025 den Stunden-Export der Reihe „Day Ahead Auktion (DE-LU)“ als weitere Datei
in `daten/` legen; Stundenwerte werden auf die vier Viertelstunden übertragen.
Alternativ: Upload in der Seitenleiste oder Abruf über die Energy-Charts-API.

## Aufbau

| Datei | Inhalt |
|---|---|
| `dene_shift/tarif.py` | Preisbestandteile, Modul-3-Tarifstufen, Endkundenpreis; liest `Tarif_Export` aus dem Daten-Logbuch oder `tarif.csv` |
| `dene_shift/slp.py` | H25-Jahresprofil (Tagtyp, Feiertage NRW, Dynamisierung, Sommerzeit) |
| `dene_shift/preise.py` | Energy-Charts-CSV/API, Datei-Upload, Demo-Preise |
| `dene_shift/geraete.py` | Geräteprofile, Kosten aller Startzeitpunkte, bester Start |
| `dene_shift/auswertung.py` | Tagesanalyse (konkreter/typischer Tag); Jahresfunktionen vorhanden, in der App noch nicht genutzt |
| `app.py` | nur Oberfläche |

Die Fachlogik hängt nicht von Streamlit ab und kann später in Home Assistant genutzt werden.

## Methode und Grenzen

- Ein Programm wird nicht unterbrochen; verschoben wird nur der Start (Startzeitvorwahl).
  Alle zulässigen Startzeiten werden durchgerechnet, das ist für einen Block exakt optimal.
- Fenster: vom geplanten Start bis „spätestens fertig nach X h“. Optional nur Preise,
  die zum Planungszeitpunkt schon bekannt sind (Day-Ahead-Ergebnis gegen 13 Uhr).
- Kosten nur arbeitspreisabhängig; Grundpreis, Messstellenbetrieb und Modul-1-Pauschale fehlen.
- Ein konstanter Lieferantenaufschlag ändert die Ersparnis nicht (Standard: 0, offen).
- Waschmaschine, Trockner und Spülmaschine sind keine SteuVE nach § 14a EnWG. Modul 3 gilt für
  sie nur bei gemeinsamer Messung mit einer SteuVE (z. B. Wallbox).

## Quellen und Lizenzen

- BDEW H25 (2025), Datei über demandlib (DLR, MIT)
- Wenninger, Maier, Schmidt (2021): DEDDIAG, Scientific Data 8:176, doi:10.1038/s41597-021-00963-2 (CC BY 4.0)
- Energy-Charts, Fraunhofer ISE (Lizenzhinweis der Datenreihe im Logbuch vermerken)
- Umlagen 2026: netztransparenz.de; Stromsteuer: StromStG § 3; Konzessionsabgabe Ø: BDEW-Strompreisanalyse 2026
- Netzentgelte und Zeitfenster: RheinNetz GmbH, Preisblätter Strom 2026
