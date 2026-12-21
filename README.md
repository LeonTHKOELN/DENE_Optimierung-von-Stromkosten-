# DENE – Lastverschiebung im Haushalt (Kohorte 1)

Streamlit-App: Für einen gewählten Tag zeigt sie, wann Waschtrockner, Spülmaschine und
E-Auto am günstigsten laufen und wie viel das gegenüber der geplanten Startzeit spart.

```bash
pip install -r requirements.txt
streamlit run app.py
python -m pytest -q tests
```

## Bedienung

- **Seitenleiste:** Jahr der Börsenpreise, Schalter § 14a Modul 3, Geräte mit geplantem Start
  und „fertig in max. h“ (Flexibilitätsfenster).
- **Hauptseite:** Jahreszeit, Tagtyp (Werktag / Samstag / Sonn- und Feiertag) und Datum wählen.
  Darunter Kosten, Diagramm (Preis, Last, H25 unverändert im Vergleich) und Tabelle je Gerät.

## Modell

| Baustein | Umsetzung | Quelle |
|---|---|---|
| Börsenpreis | Day-Ahead DE-LU, 15 min | Energy-Charts (Fraunhofer ISE), CSV-Exporte in `daten/` |
| Endkundenpreis | (Börse + Netzentgelt + Umlagen + Stromsteuer + Konzessionsabgabe) × 1,19 | netztransparenz.de, StromStG, BDEW 2026 |
| Netzentgelt | fest 3,78 ct/kWh oder Modul 3: NT 1,13 / ST 3,78 / HT 6,64 ct/kWh | RheinNetz, Preisblätter 2026 |
| Haushalt | BDEW H25 als Restlast: 3.500 kWh/a minus Waschtrockner und Spülmaschine | BDEW 2025, Stromspiegel 2025 |
| Geräte | gemessene Mittelprofile (Waschen 0,48 / Trocknen 1,46 / Waschtrockner 1,94 / Spülen 0,88 kWh) | DEDDIAG Haus 12, Wenninger et al. 2021, doi:10.1038/s41597-021-00963-2 |
| E-Auto | Reichweite in km wählbar (31 km/Tag bis 425 km = Akku voll); Energie = km × 18,1 kWh/100 km; 11-kW-Wallbox; zusätzlich zum Haushalt | KBA 2025, ADAC Ecotest, VW Newsroom (77 kWh netto) |
| Optimierung | gemeinsames MILP für alle Geräte (PuLP 2.x, Solver CBC): Blockgeräte als Binärvariablen je Startzeit, E-Auto 0–11 kW je Viertelstunde bis zur Abfahrt, optionale Leistungsgrenze. Validiert gegen vollständige Enumeration | Stute et al. 2024 (Formulierung E-Auto) |

Grenzen: Preise im Fenster gelten als bekannt; Programme und Ladung laufen am Stück;
nur arbeitspreisabhängige Kosten (ohne Grundpreis, Messstellenbetrieb, Modul-1-Pauschale);
Lieferantenaufschlag 0 (ändert die Ersparnis nicht). Modul 3 gilt für Waschen/Spülen nur
bei gemeinsamem Zähler mit der Wallbox (SteuVE nach § 14a EnWG).

## Dateien

- `app.py` – Oberfläche
- `dene_shift/tarif.py` – Endkundenpreis und Modul-3-Zeitfenster
- `dene_shift/slp.py` – H25-Profil (Feiertage NRW, Sommerzeit)
- `dene_shift/preise.py` – Energy-Charts-CSV einlesen (Stundenwerte werden auf 15 min übertragen)
- `dene_shift/geraete.py` – Geräteprofile und günstigster Start
- `dene_shift/optimierung.py` – MILP für alle Geräte gemeinsam (Leistungsgrenze, E-Auto 0–11 kW)
- `dene_shift/auswertung.py` – Tagesanalyse
- `daten/` – H25, Geräteprofile, Börsenpreise 2025 (ab 01.10.) und 2026

Lizenzen: Code MIT; H25 über demandlib (MIT); DEDDIAG CC BY 4.0; Energy-Charts laut Datenreihe.
