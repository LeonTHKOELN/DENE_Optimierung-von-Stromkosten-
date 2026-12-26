# DENE – Lohnt sich der dynamische Stromtarif? (Kohorte 1)

Streamlit-App: Für einen gewählten Tag vergleicht sie die Stromkosten des ganzen Haushalts beim Festpreis und beim
dynamischen Tarif (festes Netzentgelt oder § 14a Modul 3) und zeigt, wie viel das Verschieben von Waschtrockner,
Spülmaschine und E-Auto zusätzlich spart.

```bash
pip install -r requirements.txt
streamlit run app.py
python -m pytest -q tests
```

## Bedienung

- **Seitenleiste:** Haushaltslast für die Rechnung (SFH28 oder H25), Schalter § 14a Modul 3, Geräte mit
  geplantem Start und „fertig in max. h“ (Flexibilitätsfenster).
- **Hauptseite:** Jeder Tag im Jahr 2026 ist wählbar. Darunter die Tageskosten des ganzen Haushalts,
  (eingeklappt) die Kosten je Verbraucher und Tarif, Preis- und Lastdiagramm, Tabelle je Gerät,
  Haushaltslast SFH28 und (eingeklappt) das Standardlastprofil H25. Tage ohne Börsenpreis (ab 23.12.2026) zeigen nur
  die Haushaltslast.

## Daten aktualisieren

Datenstand ist das Excel-Datenlogbuch (aktuell `Daten-Logbuch_8.xlsx`). Nach Änderungen dort:

```bash
python daten_aus_logbuch.py "Pfad/zu/Daten-Logbuch_8.xlsx"
```

Das Skript schreibt SFH28, H25, Börsenpreise, Geräteprofile und Nutzungen neu nach `daten/`. Netzentgelte, Umlagen,
Festpreis, E-Auto und Hausanschluss stehen als Konstanten im Code und müssen bei Änderungen dort angepasst werden.

## Modell

| Baustein | Umsetzung | Quelle |
|---|---|---|
| Börsenpreis | Day-Ahead DE-LU, 15 min | Energy-Charts (Fraunhofer ISE), CSV-Exporte in `daten/` |
| Endkundenpreis | (Börse + Netzentgelt + Umlagen + Stromsteuer + Konzessionsabgabe) × 1,19 | netztransparenz.de, StromStG, BDEW 2026 |
| Netzentgelt | fest 3,78 ct/kWh oder Modul 3: NT 1,13 / ST 3,78 / HT 6,64 ct/kWh | RheinNetz, Preisblätter 2026 |
| Haushalt SFH28 | gemessene Viertelstundenwerte 2019, auf 2026 übertragen (Annahme), 3.115 kWh | WPuQ, Schlemminger et al. 2022, doi:10.5281/zenodo.5642902 |
| Haushalt H25 | Standardlastprofil, skaliert auf 3.099 kWh/a (Verbrauch SFH28) | BDEW 2025 |
| Restlast | Haushaltslast × (1 − Jahresverbrauch der gewählten Geräte / 3.099 kWh); Nutzungen pro Jahr: 204 Waschen, 113 Trocknen, 238 Spülen | Daten-Logbuch, DEDDIAG Haus 12 |
| Geräte | gemessene Mittelprofile (Waschen 0,48 / Trocknen 1,46 / Waschtrockner 1,94 / Spülen 0,88 kWh) | DEDDIAG Haus 12, Wenninger et al. 2021, doi:10.1038/s41597-021-00963-2 |
| E-Auto | Strecke, Akku, Ladestand bei Abfahrt, Ankunft und Abfahrt wählbar; Energie = km × 18,1 kWh/100 km ab Steckdose; 11-kW-Wallbox, mindestens 6 A je Phase; zusätzlich zum Haushalt | KBA 2025, ADAC Ecotest, VW Newsroom, Stute et al. 2024 |
| Hausanschluss | Haushalt + Geräte ≤ 30 kW (einstellbar) | Netze BW (3 × 50 A, 1–2 Wohneinheiten), § 11 Abs. 3 NAV |
| § 14a-Dimmung | optional: nur Wallbox ≤ 4,2 kW im gewählten Zeitraum, auch in der Referenz | BNetzA BK6-22-300, Anlage 1, Ziffer 4.5 |
| Optimierung | gemeinsames MILP für alle Geräte (PuLP 2.x, Solver CBC): Blockgeräte als Binärvariablen je Startzeit, E-Auto aus oder Mindestleistung bis 11 kW je Viertelstunde bis zur Abfahrt (eine Rest-Viertelstunde erlaubt), Hausanschluss- und § 14a-Grenze. Validiert gegen vollständige Enumeration | Stute et al. 2024 (Formulierung E-Auto) |

Grenzen: Preise im Fenster gelten als bekannt; Programme und Ladung laufen am Stück;
Lieferantenaufschlag steht auf 0, bis ein echter Wert eingetragen ist (Seitenleiste); Lieferanten-Grundpreis und
Messstellenbetrieb sind nicht enthalten; Netz-Grundpreis und Modul-1-Pauschale sind eingerechnet. Der Festpreis ist ein bundesweiter Durchschnitt,
der dynamische Tarif nutzt die Netzentgelte von RheinNetz. Modul 3 gilt für Waschen/Spülen nur
bei gemeinsamem Zähler mit der Wallbox (SteuVE nach § 14a EnWG).

## Dateien

- `app.py` – Oberfläche
- `dene_shift/tarif.py` – Endkundenpreis und Modul-3-Zeitfenster
- `daten_aus_logbuch.py` – Daten aus dem Excel-Logbuch übernehmen
- `dene_shift/haushalt.py` – Haushaltslast SFH28 und Abzug der Geräte
- `dene_shift/tageskosten.py` – Tageskosten des ganzen Haushalts je Tarif, Fixkosten
- `dene_shift/slp.py` – H25-Profil (Feiertage NRW, Sommerzeit)
- `dene_shift/preise.py` – Energy-Charts-CSV einlesen (Stundenwerte werden auf 15 min übertragen)
- `dene_shift/geraete.py` – Geräteprofile und günstigster Start
- `dene_shift/optimierung.py` – MILP für alle Geräte gemeinsam (Leistungsgrenzen, E-Auto)
- `dene_shift/netz.py` – Hausanschluss, Mindestleistung und Dimmung nach § 14a
- `daten/parameter_eauto_netz.csv` – Parameter mit Quellen für das Daten-Logbuch
- `dene_shift/auswertung.py` – Tagesanalyse
- `daten/` – SFH28 2026, H25, Geräteprofile, Nutzungen, Börsenpreise 2026 (bis 22.12.). Nicht mehr verwendet:
  `bdew_h25.csv`, `energy_charts_DE-LU_2025.csv`

Lizenzen: Code MIT; H25 über demandlib (MIT); DEDDIAG CC BY 4.0; SFH28-Lastdaten aus WPuQ v2.0 (Schlemminger et al.,
doi:10.5281/zenodo.5642902), CC BY 4.0, von 2019 auf 2026 übertragen; Energy-Charts laut Datenreihe.
