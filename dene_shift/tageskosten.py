"""Gesamte Stromkosten eines Tages für den ganzen Haushalt, je Tarif.

Abgrenzung: Haushaltslast von 0 bis 24 Uhr plus alle Geräteläufe, die an diesem Tag geplant sind.
Läuft ein Gerät optimiert erst nach Mitternacht, zählt es trotzdem zu diesem Tag. So ist die
Energiemenge in allen Tarifen gleich.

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


def fixkosten_ct(modul3: bool) -> float:
    """Netz-Grundpreis je Tag. Grundpreis des Lieferanten und Messstellenbetrieb fehlen (nicht im Logbuch)."""
    return (NETZ_GRUNDPREIS_EUR_A - (MODUL1_EUR_A if modul3 else 0)) * (1 + MWST) / 365 * 100


def _ist_tag(erg: TagesErgebnis, tag: pd.Timestamp) -> np.ndarray:
    return np.asarray(erg.index.date == pd.Timestamp(tag).date())


def tagesenergie_kwh(erg: TagesErgebnis, tag: pd.Timestamp) -> dict[str, float]:
    energie = {HAUSHALT: float(erg.grundlast_kw[_ist_tag(erg, tag)].sum() * DT_H)}
    return energie | {g.name: g.energie_kwh for g in erg.geraete}


def kosten_festpreis(erg: TagesErgebnis, tag: pd.Timestamp, festpreis_ct: float) -> dict[str, float]:
    """Im Festpreis ist der Grundpreis anteilig enthalten, deshalb keine eigenen Fixkosten."""
    return {name: kwh * festpreis_ct for name, kwh in tagesenergie_kwh(erg, tag).items()}


def kosten_dynamisch(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, fix_ct: float) -> dict[str, float]:
    heute = _ist_tag(erg, tag)
    haushalt = float((erg.grundlast_kw * erg.preis_ct)[heute].sum() * DT_H)
    return {HAUSHALT: haushalt} | erg.kosten_ct(optimiert) | {FIXKOSTEN: fix_ct}
