"""Endkundenpreis aus Börsenpreis + Preisbestandteilen (ct/kWh).

Brutto je Viertelstunde = (Börse + Lieferantenaufschlag + Netzentgelt + Stromsteuer
+ Konzessionsabgabe + Aufschlag besondere Netznutzung + Offshore-Netzumlage + KWKG-Umlage)
x (1 + Umsatzsteuer).

Fixkosten (Grundpreis, Messstellenbetrieb, Modul-1-Pauschale) sind bewusst nicht enthalten:
Sie hängen nicht vom Zeitpunkt des Verbrauchs ab und ändern die Ersparnis durch Verschieben nicht.

Die Parameternamen entsprechen dem Blatt ``Tarif_Export`` im Daten-Logbuch.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import time

import numpy as np
import pandas as pd

# Haushaltsbegleitgesetz 2027: Stromsteuer für alle Verbraucher vom 01.01. bis 31.12.2027
# auf dem EU-Mindestsatz (Bundesrat 18.12.2026).
STROMSTEUER_2027 = 0.10             # ct/kWh netto, statt 2,05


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
