"""Gesamte Stromkosten eines Tages für den ganzen Haushalt, je Tarif.

Abgrenzung: Haushaltslast von 0 bis 24 Uhr plus alle Geräteläufe, die an diesem Tag geplant sind.
Läuft ein Gerät optimiert erst nach Mitternacht, zählt es trotzdem zu diesem Tag. So ist die
Energiemenge in allen Tarifen gleich.

Mit PV-Anlage werden Haushalt und Geräte zuerst voll zum Strompreis gerechnet. Davon gehen der selbst
verbrauchte PV-Strom (vermiedener Netzbezug) und der Einspeiseerlös als eigene Posten ab. Nutzt ein Gerät
nach Mitternacht PV-Strom des Folgetags, zählen der vermiedene Bezug und der entgangene Erlös zum Tag des Geräts.

Konvention: Kosten in ct brutto.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .auswertung import TagesErgebnis
from .geraete import DT_H

# RheinNetz 2026, Daten-Logbuch Blatt "Dyn.Netzentgelte (RheinNETZ)", netto
NETZ_GRUNDPREIS_EUR_A = 150.0
MODUL1_EUR_A = 95.58               # pauschale Reduzierung; Modul 3 gibt es nur zusammen mit Modul 1
MWST = 0.19
HAUSHALT, FIXKOSTEN = "Haushaltslast", "Fixkosten"
PV_EIGEN, PV_ERLOES = "PV-Eigenverbrauch", "PV-Einspeisung"


def fixkosten_ct(modul3: bool) -> float:
    """Netz-Grundpreis je Tag. Grundpreis des Lieferanten und Messstellenbetrieb fehlen (nicht im Logbuch)."""
    return (NETZ_GRUNDPREIS_EUR_A - (MODUL1_EUR_A if modul3 else 0)) * (1 + MWST) / 365 * 100


def _ist_tag(erg: TagesErgebnis, tag: pd.Timestamp) -> np.ndarray:
    return np.asarray(erg.index.date == pd.Timestamp(tag).date())


def tagesenergie_kwh(erg: TagesErgebnis, tag: pd.Timestamp) -> dict[str, float]:
    energie = {HAUSHALT: float(erg.grundlast_kw[_ist_tag(erg, tag)].sum() * DT_H)}
    return energie | {g.name: g.energie_kwh for g in erg.geraete}


def pv_bilanz_kw(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool) -> tuple[np.ndarray, np.ndarray]:
    """Eigenverbrauch und Einspeisung in kW, die zum Tag zählen. PV-Strom deckt zuerst den Verbrauch im Haus.

    Am Folgetag zählt nur die Änderung durch Geräteläufe: mehr Eigenverbrauch, weniger Einspeisung.
    """
    pv = erg.pv(optimiert)
    last = erg.grundlast_kw + sum(erg.lastgang_kw(optimiert).values())
    eigen, eigen_ohne = np.minimum(last, pv), np.minimum(erg.grundlast_kw, pv)
    heute = _ist_tag(erg, tag)
    return np.where(heute, eigen, eigen - eigen_ohne), np.where(heute, pv - eigen, eigen_ohne - eigen)


def _pv_posten(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, preis_ct: np.ndarray | float) -> dict[str, float]:
    if erg.pv_kw is None:
        return {}
    eigen, einspeisung = pv_bilanz_kw(erg, tag, optimiert)
    return {PV_EIGEN: -float(np.nansum(preis_ct * eigen) * DT_H),
            PV_ERLOES: -float(np.sum(erg.verguetung_ct * einspeisung) * DT_H)}


def kosten_festpreis(erg: TagesErgebnis, tag: pd.Timestamp, festpreis_ct: float, optimiert: bool = False) -> dict[str, float]:
    """Im Festpreis ist der Grundpreis anteilig enthalten, deshalb keine eigenen Fixkosten."""
    return ({name: kwh * festpreis_ct for name, kwh in tagesenergie_kwh(erg, tag).items()}
            | _pv_posten(erg, tag, optimiert, festpreis_ct))


def kosten_dynamisch(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, fix_ct: float) -> dict[str, float]:
    heute = _ist_tag(erg, tag)
    haushalt = float((erg.grundlast_kw * erg.preis_ct)[heute].sum() * DT_H)
    return ({HAUSHALT: haushalt} | erg.kosten_ct(optimiert) | _pv_posten(erg, tag, optimiert, erg.preis_ct)
            | {FIXKOSTEN: fix_ct})


def geraete_mit_pv(erg: TagesErgebnis, optimiert: bool) -> dict[str, tuple[float, float]]:
    """Je Gerät (Kosten in ct, PV-Anteil in kWh). PV-Strom wird in jeder Viertelstunde nach Leistung aufgeteilt.

    Kosten = Netzanteil x Strompreis + PV-Anteil x entgangene Einspeisevergütung.
    """
    geraete = erg.lastgang_kw(optimiert)
    last = erg.grundlast_kw + sum(geraete.values())
    anteil = np.divide(np.minimum(last, erg.pv(optimiert)), last, out=np.zeros_like(last), where=last > 0)
    return {name: (float(np.nansum(p * ((1 - anteil) * erg.preis_ct + anteil * erg.verguetung_ct)) * DT_H),
                   float(np.sum(p * anteil) * DT_H)) for name, p in geraete.items()}
