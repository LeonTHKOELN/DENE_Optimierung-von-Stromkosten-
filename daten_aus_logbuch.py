"""Daten der App aus dem Excel-Datenlogbuch aktualisieren.

Aufruf:  python daten_aus_logbuch.py "Pfad/zu/Daten-Logbuch_8.xlsx"

Schreibt neun CSV-Dateien in ``daten/``. Das Logbuch bleibt unverändert. Die Datei muss einmal in
Excel gespeichert worden sein, damit die Ergebnisse der Formeln darin stehen.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from dene_shift.slp import MONATE, jahresindex

JAHR = 2026
ZIEL = Path(__file__).resolve().parent / "daten"
SFH28_SPALTEN = {
    "Haushalt (W)": "haushalt_w",
    "Haushalt ohne Geschirrspüler (W)": "ohne_geschirrspueler_w",
    "Haushalt ohne Waschmaschine (W)": "ohne_waschmaschine_w",
    "Haushalt ohne Waschtrockner (W)": "ohne_waschtrockner_w",
    "Haushalt ohne alle drei Geräte (W)": "ohne_alle_drei_w",
}


def _pruefe(df: pd.DataFrame, blatt: str) -> None:
    if df.isna().any().any():
        raise SystemExit(f"Blatt {blatt}: leere Zellen. Logbuch in Excel öffnen, speichern und erneut versuchen.")


def _iso(index: pd.DatetimeIndex) -> list[str]:
    return [t.isoformat(timespec="minutes") for t in index]


def sfh28(mappe: pd.ExcelFile) -> pd.DataFrame:
    blatt = f"Verbrauch_SFH28_{JAHR}"
    df = pd.read_excel(mappe, blatt, header=3, usecols="A:M")
    zeit = pd.DatetimeIndex(pd.to_datetime(df["Zeit (UTC)"]).dt.round("s")).tz_localize("UTC").tz_convert("Europe/Berlin")
    index = jahresindex(JAHR)
    if len(zeit) != len(index) or (zeit != index).any():
        raise SystemExit(f"Blatt {blatt}: Zeitstempel decken das Jahr {JAHR} nicht lückenlos ab.")
    out = df[list(SFH28_SPALTEN)].rename(columns=SFH28_SPALTEN).astype(float).round(3)
    _pruefe(out, blatt)
    out.insert(0, "ortszeit", _iso(index))
    out["quelltag_2019"] = pd.to_datetime(df["Quelltag 2019"]).dt.strftime("%Y-%m-%d")
    return out


def h25(mappe: pd.ExcelFile) -> pd.DataFrame:
    """36 Tagesverläufe (Monat x Tagtyp) in kWh je Viertelstunde, skaliert auf den Jahresverbrauch."""
    roh = pd.read_excel(mappe, "H25_skaliert", header=None)
    z = int(roh.index[roh[0] == "Viertelstunde"][0])
    monate, typen = roh.loc[z - 1, 1:36].ffill(), roh.loc[z, 1:36]
    werte = roh.loc[z + 1:z + 96, 1:36].astype(float)
    if set(monate) != set(MONATE):
        raise SystemExit("Blatt H25_skaliert: Monatsnamen nicht gefunden.")
    _pruefe(werte, "H25_skaliert")
    werte.columns = pd.MultiIndex.from_arrays([list(monate), list(typen)], names=[None, "[kWh]"])
    werte.index = pd.Index(list(roh.loc[z + 1:z + 96, 0]))
    return werte


def boersenpreise(mappe: pd.ExcelFile) -> pd.DataFrame:
    """Das Blatt enthält Ortszeit ohne Zeitzone, lückenlos ab 01.01.: Zuordnung über die Reihenfolge."""
    df = pd.read_excel(mappe, "Energy_Charts_Börsenstrompreis", header=None, skiprows=2, usecols="A:D")
    index = jahresindex(JAHR)[:len(df)]
    if (pd.DatetimeIndex(pd.to_datetime(df[0]).dt.round("s")) != index.tz_localize(None)).any():
        raise SystemExit("Blatt Energy_Charts_Börsenstrompreis: Zeitreihe hat Lücken.")
    df[0] = _iso(index)
    kopf = pd.DataFrame([["Datum (MEZ)", "Nicht Erneuerbar", "Erneuerbar", "Day Ahead Auktion (DE-LU)"],
                         ["", "Leistung (MW)", "Leistung (MW)", "Preis (EUR/MWh, EUR/tCO2)"]])
    return pd.concat([kopf, df.astype(object)])


def geraeteprofile(mappe: pd.ExcelFile) -> pd.DataFrame:
    df = pd.read_excel(mappe, "Verbraucher_Lastprofile", header=None, skiprows=9, nrows=36, usecols="A:F")
    df.columns = ["viertelstunde", "h_ab_start", "waschen_kw", "trocknen_kw", "waschen_trocknen_kw", "spuelen_kw"]
    _pruefe(df, "Verbraucher_Lastprofile")
    return df


def nutzung(mappe: pd.ExcelFile) -> pd.DataFrame:
    df = pd.read_excel(mappe, "Verbraucher_Startzeiten", header=None, skiprows=3, nrows=24, usecols="A:D")
    _pruefe(df, "Verbraucher_Startzeiten")
    return pd.DataFrame([{"geraet": name, "nutzungen_pro_jahr": int(df[spalte].sum()),
                          "haeufigster_start": f"{int(df[spalte].astype(int).idxmax()):02d}:00"}
                         for spalte, name in {1: "Waschmaschine", 2: "Wäschetrockner", 3: "Spülmaschine"}.items()])


def _wetter(mappe: pd.ExcelFile, spalte: str, name: str) -> pd.Series:
    """Eine Spalte des Wetterblatts in Ortszeit. Die Uhrzeit gilt im Logbuch schon ab Stundenbeginn."""
    df = pd.read_excel(mappe, f"Wetter_Hameln_{JAHR}", header=None, skiprows=4, usecols=f"A,{spalte}")
    zeit = pd.DatetimeIndex(pd.to_datetime(df.iloc[:, 0]).dt.round("s")).tz_localize("UTC").tz_convert("Europe/Berlin")
    index = jahresindex(JAHR)
    werte = pd.Series(pd.to_numeric(df.iloc[:, 1], errors="coerce").to_numpy(), index=zeit).reindex(index)
    werte.iloc[:4] = werte.iloc[4]   # 01.01. 00:00-01:00 Uhr fehlt (Blatt beginnt in UTC): Wert der nächsten Stunde
    if werte.first_valid_index() is None or werte[:werte.last_valid_index()].isna().any():
        raise SystemExit(f"Blatt Wetter: Lücken in Spalte {spalte} ({name}).")
    return werte.round(2)


def pv_strahlung(mappe: pd.ExcelFile) -> pd.DataFrame:
    """Strahlung auf die Modulfläche in W/m² (Spalte K)."""
    werte = _wetter(mappe, "K", "Strahlung")
    return pd.DataFrame({"ortszeit": _iso(werte.index), "strahlung_w_m2": werte.to_numpy()})


def temperatur(mappe: pd.ExcelFile) -> pd.DataFrame:
    """Außentemperatur in °C (Spalte H)."""
    werte = _wetter(mappe, "H", "Temperatur")
    return pd.DataFrame({"ortszeit": _iso(werte.index), "temperatur_c": werte.to_numpy()})


def pv_parameter(mappe: pd.ExcelFile) -> pd.DataFrame:
    df = pd.read_excel(mappe, "PV_Anlage_SFH28", header=None, usecols="A:C").dropna(subset=[0]).drop_duplicates(0)
    werte = df.set_index(0)
    namen = {"anlagenleistung_kwp": "Anlagenleistung", "wechselrichter_kw": "Nennleistung Wechselrichter (AC)",
             "anlagenwirkungsgrad": "Anlagenwirkungsgrad (Performance Ratio)",
             "einspeiseverguetung_ct_kwh": "Einspeisevergütung"}
    out = pd.DataFrame([{"parameter": k, "wert": float(werte.loc[v, 1]), "bezeichnung": v} for k, v in namen.items()])
    _pruefe(out, "PV_Anlage_SFH28")
    return out


def waermepumpe_parameter(mappe: pd.ExcelFile) -> pd.DataFrame:
    df = pd.read_excel(mappe, "Waermepumpe_SFH28", header=None, usecols="A:C").dropna(subset=[0]).drop_duplicates(0)
    werte = df.set_index(0)
    namen = {"raum_min_c": "Raumtemperatur, Untergrenze", "raum_max_c": "Raumtemperatur, Obergrenze",
             "raum_soll_c": "Raumtemperatur zu Beginn",
             "leistung_max_kw": "Maximale elektrische Leistung", "heizstab_kw": "Leistung elektrischer Heizstab",
             "cop_m7": "COP bei −7 °C (A-7/W35)", "cop_2": "COP bei 2 °C (A2/W35)", "cop_7": "COP bei 7 °C (A7/W35)",
             "heizleistung_max_m7": "Maximale Heizleistung bei −7 °C", "heizleistung_max_2": "Maximale Heizleistung bei 2 °C",
             "heizleistung_max_7": "Maximale Heizleistung bei 7 °C",
             "heizleistung_min_2": "Minimale Heizleistung bei 2 °C und kälter",
             "heizleistung_min_7": "Minimale Heizleistung bei 7 °C und wärmer",
             "cop_ww_m7": "COP Warmwasser bei −7 °C (A-7/W55)", "cop_ww_2": "COP Warmwasser bei 2 °C (A2/W55)",
             "cop_ww_7": "COP Warmwasser bei 7 °C (A7/W55)",
             "ua_kw_k": "Wärmeverlustkoeffizient UA", "innere_gewinne_kw": "Innere Wärmegewinne",
             "speicherfaehigkeit_kwh_k": "Wärmespeicherfähigkeit C", "sonnenflaeche_m2": "Wirksame Sonnenfläche",
             "warmwasser_kwh_person": "Warmwasserbedarf je Person und Tag",
             "speicherverlust_kwh_tag": "Bereitschaftsverlust des Speichers", "wasserspeicher_kwh": "Nutzbare Wärme im Speicher"}
    fehlend = [v for v in namen.values() if v not in werte.index]
    if fehlend:
        raise SystemExit(f"Blatt Waermepumpe_SFH28: Zeilen fehlen: {fehlend}")
    out = pd.DataFrame([{"parameter": k, "wert": round(float(werte.loc[v, 1]), 6), "einheit": werte.loc[v, 2], "bezeichnung": v}
                        for k, v in namen.items()])
    _pruefe(out, "Waermepumpe_SFH28")
    out.loc[len(out)] = ["personen", 3.0, "–", "Personen im Haushalt (Zeile Wärme für Warmwasser je Tag)"]
    return out


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    with pd.ExcelFile(sys.argv[1]) as mappe:
        # erst alles lesen und prüfen, dann schreiben
        d = {"sfh28_2026.csv": sfh28(mappe), "h25_skaliert.csv": h25(mappe),
             f"energy_charts_DE-LU_{JAHR}.csv": boersenpreise(mappe),
             "geraeteprofile_deddiag_haus12.csv": geraeteprofile(mappe), "geraete_nutzung.csv": nutzung(mappe),
             "pv_strahlung_2026.csv": pv_strahlung(mappe), "pv_parameter.csv": pv_parameter(mappe),
             "temperatur_2026.csv": temperatur(mappe), "waermepumpe_parameter.csv": waermepumpe_parameter(mappe)}
    d["sfh28_2026.csv"].to_csv(ZIEL / "sfh28_2026.csv", sep=";", index=False)
    d["h25_skaliert.csv"].to_csv(ZIEL / "h25_skaliert.csv")
    d[f"energy_charts_DE-LU_{JAHR}.csv"].to_csv(ZIEL / f"energy_charts_DE-LU_{JAHR}.csv", index=False, header=False)
    for name in ("geraeteprofile_deddiag_haus12.csv", "geraete_nutzung.csv", "pv_strahlung_2026.csv",
                 "pv_parameter.csv", "temperatur_2026.csv", "waermepumpe_parameter.csv"):
        d[name].to_csv(ZIEL / name, sep=";", index=False)
    print("Aktualisiert:", ", ".join(d))


if __name__ == "__main__":
    main()
