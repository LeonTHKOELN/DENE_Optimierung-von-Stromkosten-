# DENE – Stromkostenoptimierung im Privathaushalt (Kohorte 1)

Streamlit-App: Für einen gewählten Tag vergleicht sie die Stromkosten des ganzen Haushalts beim Festpreis und beim
dynamischen Tarif (festes Netzentgelt oder § 14a Modul 3) und zeigt, wie viel das Verschieben von Waschtrockner,
Spülmaschine und E-Auto zusätzlich spart, auf Wunsch mit PV-Anlage, Batteriespeicher und Wärmepumpe. Eine zweite Ansicht rechnet das ganze Jahr.

## Installation und Start

Benötigt Python 3.11 oder neuer.

```bash
git clone https://github.com/LeonTHKOELN/DENE_Optimierung-von-Stromkosten-.git
cd DENE_Optimierung-von-Stromkosten-
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Die App öffnet sich im Browser unter `http://localhost:8501`, beendet wird sie im Terminal mit `Ctrl + C`.
Später genügen `source .venv/bin/activate` und die letzte Zeile. Tests: `python -m pytest -q tests`

## Bedienung

- **Seitenleiste:** oben zwei eingeklappte Bereiche, darunter § 14a Modul 3, PV-Anlage, Batteriespeicher, Wärmepumpe und die steuerbaren Geräte mit
  geplantem Start und „fertig in max. h“ (Flexibilitätsfenster).
  - „Preise anpassen“: Festpreis, Lieferantenaufschlag, Einspeisevergütung PV, Stromsteuer 2027
  - „Haushalt und Netzanschluss“: Haushaltslast (SFH28 oder H25), Hausanschluss, § 14a-Dimmung
- **Ansicht „Ganzes Jahr“:** Ersparnis durch Stromtarif, Netzentgelt (Modul 3) und Lastverschiebung über alle Tage mit
  Börsenpreisen, Kosten je Tarif, Ersparnis je Monat und je Gerät. Start über „Jahr berechnen“ (20 Sekunden, mit Speicher 3 bis 5 Minuten).
- **Ansicht „Einzelner Tag“:** Jeder Tag im Jahr 2026 ist wählbar. Darunter stehen:
  - Tageskosten des ganzen Haushalts: Festpreis, dynamisch wie geplant, dynamisch optimiert;
    mit PV-Anlage zusätzlich der Festpreis ohne PV und der Festpreis wie geplant. Verglichen wird geplant mit geplant und
    optimiert mit optimiert
  - Kosten je Verbraucher und Tarif als Balkendiagramm (eingeklappt)
  - Preisbestandteile (eingeklappt), Preis- und Lastdiagramm
  - mit PV-Anlage: Eigenverbrauch, Einspeisung und Abregelung je Viertelstunde
  - Beitrag der einzelnen Geräte mit Laufzeiten und Ersparnis

Für Tage ohne Börsenpreis (23. bis 31.12.2026) zeigt die App nur einen Hinweis.

## Daten aktualisieren

Datenstand ist das Excel-Datenlogbuch (aktuell `Daten-Logbuch_8.xlsx`). Nach Änderungen dort:

```bash
python daten_aus_logbuch.py "Pfad/zu/Daten-Logbuch_8.xlsx"
```

Das Skript schreibt SFH28, H25, Börsenpreise, Geräteprofile, Nutzungen, Strahlung, Temperatur, PV- und Wärmepumpen-Parameter neu nach `daten/`. Netzentgelte, Umlagen,
Festpreis, E-Auto und Hausanschluss stehen als Konstanten im Code und müssen bei Änderungen dort angepasst werden.

## Modell

| Baustein | Umsetzung | Quelle |
|---|---|---|
| Börsenpreis | Day-Ahead DE-LU, 15 min | Energy-Charts (Fraunhofer ISE), CSV-Exporte in `daten/` |
| Dynamischer Preis | (Börse + Lieferantenaufschlag + Netzentgelt + Umlagen + Stromsteuer + Konzessionsabgabe) × 1,19 | netztransparenz.de, StromStG, BDEW 2026 |
| Netzentgelt | fest 3,78 ct/kWh oder Modul 3: NT 1,13 / ST 3,78 / HT 6,64 ct/kWh | RheinNetz, Preisblätter 2026 |
| Festpreis | 37,3 ct/kWh brutto (einstellbar), bundesweiter Durchschnitt, Grundpreis anteilig enthalten | BDEW-Strompreisanalyse 2026 |
| Fixkosten dynamisch | Netz-Grundpreis 150 €/a netto, mit Modul 3 abzüglich 95,58 €/a (Modul 1); je Tag 0,49 € bzw. 0,18 € brutto | RheinNetz, Preisblätter 2026 |
| Tageskosten | Haushaltslast 0–24 Uhr + an diesem Tag geplante Geräteläufe (auch nach Mitternacht) + Fixkosten | eigene Festlegung |
| Haushalt SFH28 | gemessene Viertelstundenwerte 2019, auf 2026 übertragen (Annahme), 3.115 kWh | WPuQ, Schlemminger et al. 2022, doi:10.5281/zenodo.5642902 |
| Haushalt H25 | Standardlastprofil, skaliert auf 3.099 kWh/a (Verbrauch SFH28) | BDEW 2025 |
| Restlast | Haushaltslast × (1 − Jahresverbrauch der gewählten Geräte / 3.099 kWh); Nutzungen pro Jahr: 204 Waschen, 113 Trocknen, 238 Spülen | Daten-Logbuch, DEDDIAG Haus 12 |
| Geplanter Start | häufigste gemessene Startstunde: Waschen 8, Trocknen 15, Spülen 8 Uhr; E-Auto: Ankunft 18, Abfahrt 7 Uhr | DEDDIAG Haus 12; Quellen E-Auto in `daten/parameter_eauto_netz.csv` |
| Geräte | gemessene Mittelprofile (Waschen 0,48 / Trocknen 1,46 / Waschtrockner 1,94 / Spülen 0,88 kWh) | DEDDIAG Haus 12, Wenninger et al. 2021, doi:10.1038/s41597-021-00963-2 |
| E-Auto | Strecke, Akku, Ladestand bei Abfahrt, Ankunft und Abfahrt wählbar; Energie = km × 18,1 kWh/100 km ab Steckdose; 11-kW-Wallbox, mindestens 6 A je Phase (dreiphasig 4,1 kW, fest); zusätzlich zum Haushalt | KBA 2025, ADAC Ecotest, VW Newsroom, Stute et al. 2024 |
| Hausanschluss | Haushalt + Geräte ≤ 30 kW (einstellbar) | Netze BW (3 × 50 A, 1–2 Wohneinheiten), § 11 Abs. 3 NAV |
| § 14a-Dimmung | optional, im gewählten Zeitraum: Wallbox ≤ 4,2 kW, Wärmepumpe mit Heizstab ≤ 4,8 kW, beide zusammen ≤ 8,16 kW, auch in der Referenz | BNetzA BK6-22-300, Anlage 1, Ziffer 4.5 |
| Optimierung | gemeinsames MILP für alle Geräte (PuLP 2.x, Solver CBC): Blockgeräte als Binärvariablen je Startzeit, E-Auto aus oder Mindestleistung bis 11 kW je Viertelstunde bis zur Abfahrt (eine Rest-Viertelstunde erlaubt), Hausanschluss- und § 14a-Grenze. Validiert gegen vollständige Enumeration | Stute et al. 2024 (Formulierung E-Auto) |

### PV-Anlage

Leistung = 7,2 kWp × Strahlung auf die Modulfläche (35° Süd) / 1000 × 0,84, höchstens 6 kW; Jahresertrag 2026 bis 23.12.: 8.704 kWh.
In jeder Viertelstunde gilt die Energiebilanz **Haushalt + Geräte − PV = Netzbezug − Einspeisung**.

| Situation | Verwendung des PV-Stroms |
|---|---|
| Normalfall | zuerst Verbrauch im Haus, Überschuss ins Netz für 7,7 ct/kWh (in der App einstellbar) |
| Börsenpreis negativ | zuerst Verbrauch im Haus, Überschuss ohne Vergütung ins Netz (§ 51 EEG) |
| auch Endpreis negativ | optimierter Betrieb: Anlage abgeregelt, weil Netzbezug bezahlt wird |

- Das MILP verschiebt die Geräte und bestimmt so den Eigenverbrauch. Mit PV wird auch der Festpreis optimiert.
- Nutzt ein Gerät nach Mitternacht PV-Strom des Folgetags, zählt das zum Tag des Geräts.
- Die § 14a-Dimmung begrenzt nur den Netzbezug der Wallbox; PV-Überschuss nach der Haushaltslast kommt dazu.

### Batteriespeicher

Energiebilanz je Viertelstunde: **Haushalt + Geräte + Laden − PV − Entladen = Netzbezug − Einspeisung**

| Größe | Wert | Herkunft |
|---|---|---|
| Nutzbare Kapazität | 10 kWh, in der App 1 bis 30 kWh | Festlegung der Gruppe; Obergrenze nach Orth et al. 2022 (HTW Berlin): 1,5 kWh je kWp und je 1.000 kWh Verbrauch |
| Ladegrenzen | untere und obere Grenze für den Ladestand einstellbar, z. B. 1 und 9 kWh; Standard: 0 und volle Kapazität | in der App |
| Leistung | 0,5 kW je kWh, also 5 kW | Daten-Logbuch, Batterie SFH28: 2,5 kW zu 5 kWh |
| Wirkungsgrad | 90 % für Laden und Entladen zusammen | Annahme, Größenordnung aus HTW Berlin/aquu 2026, S. 17–20; Stute et al. 2024: 95 % |

- **Wie geplant:** lädt nur PV-Überschuss und entlädt bei Bedarf, ohne auf den Preis zu achten.
- **Optimiert:** Das MILP plant Laden und Entladen zusammen mit den Geräten.
- **Nur PV-Strom:** Der Speicher lädt nur PV-Überschuss (wie Stute et al. 2024). Ohne PV-Anlage bleibt er aus. Mit der Option „Auch aus dem
  Netz laden“ darf die Optimierung auch Netzstrom laden, außer während einer § 14a-Dimmung. In der Jahresrechnung
  mit PV spart das 27 € mehr (nur Haushalt) bzw. 29 € (mit E-Auto ab 18 Uhr), ohne Ladegrenzen gerechnet. Während der Dimmung lädt der
  Speicher nur, wenn das Haus keinen Netzstrom bezieht.
- **Erst selbst verbrauchen, dann speichern (Regel der Gruppe):** In jeder Viertelstunde deckt PV-Strom zuerst Haushalt und Geräte, nur der
  Überschuss lädt den Speicher. Haushaltsgeräte starten nur, wenn der PV-Überschuss für das ganze Programm reicht. Gibt es im Zeitfenster
  keine solche Zeit, zählt nur der Preis. Jedes Gerät wird einzeln geprüft. Für das flexible Laden des E-Autos gibt es keine Startzeit,
  dort gilt nur die Regel je Viertelstunde. Ohne Speicher gilt die Startregel nicht.
- **Immer vollladen (Regel der Gruppe):** Solange PV-Überschuss da ist, lädt der Speicher so viel wie möglich, bis er voll ist. Eingespeist
  oder abgeregelt wird nur, was er nicht aufnehmen kann. Vorher lud er nur so viel, wie er für den genau bekannten Verbrauch der nächsten Stunden
  brauchte, und verkaufte den Rest. In Wirklichkeit ist dieser Verbrauch nicht bekannt. Beim Entladen kennt das Modell ihn weiterhin.
- **Keine Einspeisung** aus dem Speicher, nie gleichzeitig laden und entladen.
- **Verkettete Tage:** Am 01.01. steht der Speicher an der unteren Ladegrenze (Standard: leer). Er plant über Tag und Folgetag, übernommen wird nur der erste Tag. Sein Ladestand
  um 24 Uhr ist der feste Startwert des nächsten Tages. So nutzt er keinen Strom, der erst später geladen wird. Jeder Tarif hat eine
  eigene Kette.
- **Ende der Planung:** Strom, der am Ende des Folgetags übrig wäre, zählt mit dem mittleren Strompreis beider Tage × Wirkungsgrad beim
  Entladen. Das betrifft nur die Planung, nicht die Kosten.
- **Geräte vom Vortag:** Läuft ein Gerät nach Mitternacht, zählt seine Last am nächsten Tag mit. Seine Kosten zählen zum Vortag.
- **Tagesansicht:** Für den Startwert rechnet die App alle Tage ab dem 01.01. mit den gewählten Einstellungen. Die gewählten Geräte laufen
  dabei jeden Tag. Das dauert bis zu etwa anderthalb Minuten, danach ist ein Tageswechsel schnell. Eine § 14a-Dimmung wirkt nur am gewählten Tag.
- **Jahresansicht:** Es zählen die Kosten am Zähler. Was am letzten Tag im Speicher bleibt, wird nicht gutgeschrieben.
- **Tageskosten:** Gezählt wird nur der gewählte Tag. Strom, der um 24 Uhr mehr im Speicher ist als um 0 Uhr, wird gutgeschrieben,
  sonst abgezogen. Wert je kWh = Schattenpreis der Optimierung, also so viel, wie eine zusätzliche kWh am Folgetag spart.
- **Geräte nach Mitternacht** zahlen mit Speicher ebenfalls den Schattenpreis, weil ihr Strom aus dem Speicher kommen kann.
- Fehlen Preise für den Folgetag (22.12.), plant er nur den gewählten Tag.
- Mit Netzladen, aber ohne PV wirkt er nur beim dynamischen Tarif. Beim Festpreis hätte er nur Verluste.
- Nicht enthalten: Anschaffung, Alterung, Selbstentladung, Standby-Verbrauch.
- Mit PV oder Speicher endet die Suche nach 5 s mit der besten gefundenen Lösung. Das betrifft nur wenige Tage. Gibt es bis dahin keine
  Lösung, plant das Modell erst die Geräte und danach den Speicher.
- Werte in `daten/speicher_parameter.csv`. Sie kommen noch nicht automatisch aus dem Excel-Logbuch.

### Wärmepumpe

Vaillant aroTHERM plus VWL 75/8.1 (Luft-Wasser) mit Heizstab, Parameter aus dem Daten-Logbuch, Blatt `Waermepumpe_SFH28`. Sie heizt das Haus
und den Warmwasserspeicher. Beide dienen als Wärmespeicher. Ihr Strom kommt zum Haushalt dazu (SFH28 hat dafür einen eigenen Zähler).

| Größe | Wert | Herkunft |
|---|---|---|
| Raumtemperatur | 19 bis 22 °C, in der App 17 bis 25 °C | Vorgabe der Gruppe |
| Laufzeit und Stillstand | jeweils mindestens 30 min | Vorgabe der Gruppe, Stillstand eigene Annahme |
| Leistung | bis 3,5 kW, Heizstab bis 8,5 kW | Datenblatt |
| COP Heizen / Warmwasser | 2,94 / 2,13 bei −7 °C, 4,10 / 2,52 bei 2 °C, 4,94 / 2,82 ab 7 °C, dazwischen linear | Datenblatt |
| Wärmeverlust, Wärmespeicherung | 0,27 kW/K, 13,05 kWh/K | Annahmen, im Logbuch hergeleitet |
| Warmwasser | 3 × 1,45 kWh + 1,69 kWh Verlust je Tag, nutzbarer Speicher 2,19 kWh | IKZ-Haustechnik, Datenblatt |
| Uhrzeiten Warmwasser | Zapfprofil M, auf den Tagesbedarf skaliert | Verordnung (EU) Nr. 814/2013, Anhang III |

- **Raumtemperatur:** T(t+1) = T(t) + Δt / C × (Wärmepumpe + Heizstab + Personen und Geräte + Sonne − UA × (T(t) − T außen))
- **Wie geplant:** Ein Thermostat hält 20,5 °C, ohne auf den Preis zu achten. Warmwasser lädt es nach, sobald der Speicher halb leer ist.
- **Optimiert:** Das MILP wählt die Raumtemperatur im Komfortband. Je Viertelstunde heizt die Wärmepumpe oder macht Warmwasser. Am Ende
  des Folgetags muss das Haus wieder 20,5 °C haben, sonst kühlt es zum Schluss aus.
- **Sommer:** Über der Obergrenze ist nur das Heizen gesperrt, das Haus darf durch die Sonne wärmer werden. Gekühlt wird nicht.
  Die Wärmepumpe läuft trotzdem mehrmals am Tag kurz, weil sie das Warmwasser macht.
- **Wetter:** Die Außentemperatur ist für 24 Stunden bekannt. Für den Folgetag gilt die Temperatur des gewählten Tages zur selben Uhrzeit.
- **Festpreis:** Auch er wird optimiert, denn kühlere Räume und mehr PV-Eigenverbrauch sparen dort ebenfalls.
- **Tageskosten:** Ist das Haus um 24 Uhr wärmer als um 0 Uhr, wird das gutgeschrieben, sonst abgezogen. Wert = Strom, den dieselbe Wärme am
  Folgetag zum mittleren Preis kostet. Muss dann nicht geheizt werden, ist sie nichts wert.
- **Verkettung:** Ein Tag rechnet einige Sekunden. Die Tagesansicht beginnt deshalb 7 bis 13 Tage vor dem gewählten Tag statt am 01.01., auch
  für den Batteriespeicher. In der Jahresansicht ist jeder Monat eine eigene Kette mit 7 Tagen Vorlauf.
- **Kühlere Räume:** Die Jahresansicht trennt die Ersparnis: erst Thermostat auf der Untergrenze (19 °C) statt 20,5 °C, dann das Verschieben.
- **Genauigkeit:** Die Suche endet bei 5 ct Abstand zum Optimum oder nach 5 s. Mit Speicher plant das Modell zuerst
  Geräte und Wärmepumpe und danach den Speicher. Bleiben mehr als 5 ct offen, löst es zusätzlich alles gemeinsam und nimmt den besseren Plan. Am Folgetag gelten Mindestleistung und Mindestlaufzeit nur näherungsweise.
- **Vereinfachungen:** ein Raum ohne Verzögerung der Fußbodenheizung (Verschieben wird eher überschätzt), COP nur von der Außentemperatur
  abhängig, kein Abtauen, keine Anlaufverluste (Verbrauch eher zu niedrig).

Ergebnis der Jahresrechnung (355 Tage, dynamischer Tarif mit Modul 3, mit Fixkosten, Band 19 bis 22 °C). Die beiden Zeilen mit Speicher
sind noch ohne die Regel „immer vollladen“ gerechnet:

| Ausstattung | wie geplant | davon durch kühlere Räume | durch Steuerung | optimiert |
|---|---|---|---|---|
| Haushalt + Wärmepumpe | 2.505 € | −170 € | −201 € | 2.134 € |
| dazu PV und Speicher | 1.078 € | −132 € | −229 € | 717 € |
| dazu E-Auto | 1.690 € | −146 € | −508 € | 1.037 € |

### Jahresrechnung

- Zeitraum: Tage mit Börsenpreisen für den Tag und den Folgetag, 01.01. bis 21.12.2026 (355 Tage).
- Die Geräte laufen nicht täglich, sondern 204-mal (Waschen), 113-mal (Trocknen) und 238-mal (Spülen) im Jahr, gleichmäßig verteilt.
  Der Waschtrockner läuft an 113 Tagen mit und an 91 Tagen ohne Trocknen. Das E-Auto lädt täglich.
- Zerlegung der Ersparnis: Festpreis → (PV/Speicher) → dynamischer Tarif mit festem Netzentgelt → Modul 3 → Verschieben. Die Anteile
  hängen von dieser Reihenfolge ab, die Summe nicht.
- Ohne Speicher wird jeder Tag für sich geplant, mit Speicher sind die Tage verkettet. Die § 14a-Dimmung ist nicht enthalten.

### Grenzen des Modells

- Preise im Fenster gelten als bekannt. Tatsächlich stehen die Preise des Folgetags erst gegen 13 Uhr fest.
- Haushaltsgeräte laufen am Stück und werden nur nach hinten verschoben, nie vor den geplanten Start. Das E-Auto kann in
  Etappen laden.
- Beim Start ist kein Gerät ausgewählt. Ein ausgewähltes Gerät läuft am gewählten Tag genau einmal. Tageswerte lassen sich nicht einfach auf das Jahr hochrechnen, dafür gibt es die Jahresansicht.
- Waschmaschine und Trockner werden unabhängig voneinander geplant. Für die feste Reihenfolge den Waschtrockner wählen.
- Der Lieferantenaufschlag ist eine Annahme: 2 ct/kWh netto (2,38 brutto), in der Seitenleiste änderbar. Grundpreis des Lieferanten und
  Messstellenbetrieb fehlen. Der dynamische Tarif wirkt dadurch etwas zu günstig.
- Der Festpreis enthält das bundesweite Netzentgelt (9,24 ct/kWh), der dynamische Tarif das günstigere von RheinNetz. Ein Teil
  des Unterschieds kommt deshalb vom Netzgebiet.
- Der Schalter „Stromsteuer 2027“ wirkt nur auf den dynamischen Tarif.
- Modul 1 und 3 setzen eine steuerbare Verbrauchseinrichtung voraus (Wallbox). Für Waschen und Spülen gilt Modul 3 nur bei
  gemeinsamem Zähler mit der Wallbox.
- Die Wettervorhersage reicht 24 Stunden: Der PV-Ertrag ist um 0 Uhr nur für den gewählten Tag bekannt. Für den Folgetag gilt je Uhrzeit
  der Durchschnitt der letzten sieben Tage. Die Vorhersage für den gewählten Tag gilt als fehlerfrei. Börsenpreise und
  Haushaltslast sind weiterhin für beide Tage bekannt. Anschaffungskosten der PV-Anlage sind nicht enthalten.
- Der Heizstab ist nur als Teil der Wärmepumpe enthalten, nicht als eigener Verbraucher für PV-Überschuss.

## Dateien

- `app.py` – Oberfläche
- `ansicht_jahr.py` – Oberfläche der Jahresansicht
- `daten_aus_logbuch.py` – Daten aus dem Excel-Logbuch übernehmen
- `dene_shift/haushalt.py` – Haushaltslast SFH28 und Abzug der Geräte
- `dene_shift/slp.py` – H25-Profil (Feiertage NRW, Sommerzeit)
- `dene_shift/geraete.py` – Geräteprofile, Nutzungen und günstigster Start
- `dene_shift/preise.py` – Energy-Charts-CSV einlesen
- `dene_shift/pv.py` – PV-Leistung, Einspeisevergütung und Abregelung
- `dene_shift/speicher.py` – Batteriespeicher: Parameter, Ladestand, Betrieb ohne Preissteuerung
- `dene_shift/waermepumpe.py` – Wärmepumpe, Haus und Warmwasserspeicher, Thermostat
- `dene_shift/tarif.py` – dynamischer Preis und Modul-3-Zeitfenster
- `dene_shift/netz.py` – Hausanschluss, Mindestleistung und Dimmung nach § 14a
- `dene_shift/optimierung.py` – MILP für alle Geräte gemeinsam (Leistungsgrenzen, E-Auto)
- `dene_shift/auswertung.py` – Tagesanalyse der Geräte
- `dene_shift/kette.py` – verkettet die Tage mit Speicher: Ladestand um 24 Uhr = Startwert des nächsten Tages
- `dene_shift/jahr.py` – Jahresrechnung, Verteilung der Geräteläufe
- `dene_shift/tageskosten.py` – Tageskosten des ganzen Haushalts je Tarif, Fixkosten
- `daten/parameter_eauto_netz.csv` – Parameter mit Quellen
- `daten/` – SFH28 2026, H25, Geräteprofile, Nutzungen, Börsenpreise 2026 (bis 22.12.), Strahlung und Temperatur (bis 23.12.),
  PV- und Wärmepumpen-Parameter. Nicht mehr verwendet:
  `bdew_h25.csv`, `energy_charts_DE-LU_2025.csv`

Lizenzen: Code MIT; H25 über demandlib (MIT); DEDDIAG CC BY 4.0; SFH28-Lastdaten aus WPuQ v2.0 (Schlemminger et al.,
doi:10.5281/zenodo.5642902), CC BY 4.0, von 2019 auf 2026 übertragen; Wetterdaten: Open-Meteo.com, CC BY 4.0; Energy-Charts laut Datenreihe.
