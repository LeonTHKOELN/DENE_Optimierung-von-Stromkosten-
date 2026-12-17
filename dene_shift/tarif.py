"""Endkundenpreis aus Börsenpreis + Preisbestandteilen (ct/kWh).

Brutto je Viertelstunde = (Börse + Lieferantenaufschlag + Netzentgelt + Stromsteuer
+ Konzessionsabgabe + Aufschlag besondere Netznutzung + Offshore-Netzumlage + KWKG-Umlage)
x (1 + Umsatzsteuer).

Fixkosten (Grundpreis, Messstellenbetrieb, Modul-1-Pauschale) sind bewusst nicht enthalten:
Sie hängen nicht vom Zeitpunkt des Verbrauchs ab und ändern die Ersparnis durch Verschieben nicht.

Die Parameter-Schlüssel sind identisch mit dem Blatt ``Tarif_Export`` im Daten-Logbuch
bzw. ``daten/parameter/tarif.csv`` im Repo, damit nur eine Stelle gepflegt werden muss.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, fields, replace
from datetime import datetime, time
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Tarif:
    """Preisbestandteile in ct/kWh netto (außer ``mwst``: Anteil, z. B. 0.19)."""

    stromsteuer: float = 2.050          # StromStG § 3, Regelsatz
    konzessionsabgabe: float = 1.666    # BDEW-Strompreisanalyse 2026, Durchschnitt
    p19_aufschlag: float = 1.559        # Aufschlag besondere Netznutzung 2026 (Kat. A)
    offshore_umlage: float = 0.941      # Offshore-Netzumlage 2026
    kwkg_umlage: float = 0.446          # KWKG-Umlage 2026
    lieferant_aufschlag: float = 0.0    # ANNAHME: Marge/Vertrieb des dyn. Tarifs (offen)
    netz_standard: float = 3.78         # RheinNetz 2026, Arbeitspreis Standard
    netz_m3_nt: float = 1.13            # RheinNetz 2026, Modul 3 Niedertarif
    netz_m3_st: float = 3.78            # RheinNetz 2026, Modul 3 Standardtarif
    netz_m3_ht: float = 6.64            # RheinNetz 2026, Modul 3 Hochtarif
    ht_beginn: time = time(17, 0)
    ht_ende: time = time(19, 30)
    nt_beginn: time = time(23, 45)
    nt_ende: time = time(5, 45)         # Folgetag (über Mitternacht)
    mwst: float = 0.19

    @property
    def umlagen(self) -> float:
        return self.p19_aufschlag + self.offshore_umlage + self.kwkg_umlage

    @property
    def steuern_abgaben(self) -> float:
        return self.stromsteuer + self.konzessionsabgabe

    def mit(self, **aenderungen) -> "Tarif":
        return replace(self, **aenderungen)


ZEIT_FELDER = ("ht_beginn", "ht_ende", "nt_beginn", "nt_ende")


def _uhrzeit(v) -> time:
    if isinstance(v, datetime):
        return v.time().replace(second=0, microsecond=0)
    if isinstance(v, time):
        return v.replace(second=0, microsecond=0)
    if isinstance(v, (int, float)) and 0 <= v < 1:          # Excel-Tagesbruchteil
        m = round(v * 24 * 60)
        return time(m // 60, m % 60)
    h, m = str(v).strip().split(":")[:2]
    return time(int(h), int(m))


def _tarif_aus_dict(werte: dict) -> Tarif:
    kw = {}
    for f in fields(Tarif):
        if f.name not in werte or werte[f.name] in (None, ""):
            continue                                       # Standardwert behalten
        v = werte[f.name]
        kw[f.name] = _uhrzeit(v) if f.name in ZEIT_FELDER else float(str(v).replace(",", "."))
    return Tarif(**kw)


def tarif_aus_csv(quelle: str | Path | io.IOBase) -> Tarif:
    """Liest ``tarif.csv`` (Semikolon, Spalten ``schluessel``/``wert``). Fehlende Werte = Standard."""
    if isinstance(quelle, (str, Path)):
        text = Path(quelle).read_text(encoding="utf-8-sig")
    else:
        raw = quelle.read()
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    return _tarif_aus_dict({r["schluessel"].strip(): r["wert"].strip() for r in reader})


def tarif_aus_excel(quelle, blatt: str = "Tarif_Export") -> Tarif:
    """Liest das Blatt ``Tarif_Export`` des Daten-Logbuchs (Schlüssel Spalte A, Wert Spalte C)."""
    from openpyxl import load_workbook

    wb = load_workbook(quelle, data_only=True)
    if blatt not in wb.sheetnames:
        raise ValueError(f"Blatt '{blatt}' fehlt in der Excel-Datei")
    ws = wb[blatt]
    werte = {}
    for r in range(1, ws.max_row + 1):
        key = ws.cell(r, 1).value
        if key is not None:
            werte[str(key).strip()] = ws.cell(r, 3).value
    return _tarif_aus_dict(werte)


def _minuten(t: time) -> int:
    return t.hour * 60 + t.minute


def tarifstufe(index: pd.DatetimeIndex, tarif: Tarif) -> np.ndarray:
    """Modul-3-Tarifstufe je Zeitpunkt ('HT', 'NT', 'ST'). Beginn inklusive, Ende exklusive."""
    m = np.asarray(index.hour * 60 + index.minute)
    hb, he = _minuten(tarif.ht_beginn), _minuten(tarif.ht_ende)
    nb, ne = _minuten(tarif.nt_beginn), _minuten(tarif.nt_ende)
    ist_ht = (m >= hb) & (m < he) if hb <= he else (m >= hb) | (m < he)
    ist_nt = (m >= nb) & (m < ne) if nb <= ne else (m >= nb) | (m < ne)
    stufe = np.full(len(m), "ST", dtype=object)
    stufe[ist_nt] = "NT"
    stufe[ist_ht] = "HT"
    return stufe


def endkundenpreis(boerse_ct: pd.Series, tarif: Tarif, modul3: bool) -> pd.DataFrame:
    """Preisbestandteile je Zeitschritt in ct/kWh.

    Args:
        boerse_ct: Day-Ahead-Preis in ct/kWh mit tz-aware DatetimeIndex (Europe/Berlin).
        tarif: Preisbestandteile.
        modul3: True = zeitvariables Netzentgelt nach § 14a Modul 3, False = fester Arbeitspreis.

    Returns:
        DataFrame mit Spalten boerse, lieferant, netz, umlagen, steuern_abgaben, netto, mwst,
        brutto, stufe.
    """
    if boerse_ct.index.tz is None:
        raise ValueError("Zeitindex muss zeitzonenbehaftet sein (Europe/Berlin).")
    idx = boerse_ct.index
    stufe = tarifstufe(idx, tarif)
    if modul3:
        netz = np.select([stufe == "HT", stufe == "NT"], [tarif.netz_m3_ht, tarif.netz_m3_nt],
                         default=tarif.netz_m3_st)
    else:
        netz = np.full(len(idx), tarif.netz_standard)
        stufe = np.full(len(idx), "fest", dtype=object)
    df = pd.DataFrame({
        "boerse": boerse_ct.to_numpy(dtype=float),
        "lieferant": tarif.lieferant_aufschlag,
        "netz": netz,
        "umlagen": tarif.umlagen,
        "steuern_abgaben": tarif.steuern_abgaben,
    }, index=idx)
    df["netto"] = df[["boerse", "lieferant", "netz", "umlagen", "steuern_abgaben"]].sum(axis=1, skipna=False)
    df["mwst"] = df["netto"] * tarif.mwst
    df["brutto"] = df["netto"] + df["mwst"]
    df["stufe"] = stufe
    return df
