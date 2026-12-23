"""Netzanschluss und Dimmung steuerbarer Verbrauchseinrichtungen (SteuVE) nach § 14a EnWG.

Zwei getrennte Grenzen:
    1. Hausanschluss: Haushalt + alle Geräte <= HAUSANSCHLUSS_KW (gilt immer).
    2. § 14a-Dimmung: nur der Netzbezug der SteuVE <= Mindestleistung (gilt nur während eines
       Eingriffs des Netzbetreibers). Haushaltsgeräte sind nicht betroffen.

Quelle: Bundesnetzagentur, Festlegung BK6-22-300 vom 27.11.2023, Anlage 1, Ziffern 2.4 und 4.5.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# Standard-Stromanschluss für Wohngebäude mit 1-2 Wohneinheiten: 3 x 50 A (30 kW), Netze BW.
# Oberhalb 30 kW darf der Netzbetreiber einen Baukostenzuschuss verlangen (§ 11 Abs. 3 NAV).
HAUSANSCHLUSS_KW = 30.0
STEUVE_SCHWELLE_KW = 4.2            # SteuVE erst bei MEHR als 4,2 kW Netzanschlussleistung
GROSSANLAGE_KW = 11.0               # Wärmepumpe/Klima darüber: Skalierungsfaktor 0,4
SKALIERUNG_GROSSANLAGE = 0.4
_GZF = {2: 0.80, 3: 0.75, 4: 0.70, 5: 0.65, 6: 0.60, 7: 0.55, 8: 0.50}


def ist_steuve(anschlussleistung_kw: float) -> bool:
    """Leistungskriterium für Wallbox, Wärmepumpe (inkl. Zusatzheizung), Klima, Speicher."""
    return anschlussleistung_kw > STEUVE_SCHWELLE_KW


def gleichzeitigkeitsfaktor(anzahl: int) -> float:
    """GZF nach Ziffer 4.5.2 (ab 9 Einrichtungen 0,45)."""
    if anzahl < 1:
        raise ValueError("Mindestens eine SteuVE nötig")
    return 1.0 if anzahl == 1 else _GZF.get(anzahl, 0.45)


def mindestleistung_ems(anzahl: int, p_wp_kw: float = 0.0, p_klima_kw: float = 0.0) -> float:
    """Gesamtleistung in kW, die allen SteuVE zusammen bei Dimmung per EMS bleibt.

    ``p_wp_kw``/``p_klima_kw``: Summe der Anschlussleistungen, nur über 11 kW relevant.
    Beispiele: 1 -> 4,2 kW; 2 -> 7,56 kW; 3 -> 10,5 kW.
    """
    gross = max(p_wp_kw, p_klima_kw)
    basis = SKALIERUNG_GROSSANLAGE * gross if gross > GROSSANLAGE_KW else STEUVE_SCHWELLE_KW
    return basis + (anzahl - 1) * gleichzeitigkeitsfaktor(anzahl) * STEUVE_SCHWELLE_KW


def dimm_profil(index: pd.DatetimeIndex, beginn: pd.Timestamp, dauer_h: float,
                grenze_kw: float) -> np.ndarray:
    """Leistungsdeckel für die SteuVE je Zeitschritt; ``inf`` außerhalb des Eingriffs."""
    ende = beginn + pd.Timedelta(hours=dauer_h)
    return np.where((index >= beginn) & (index < ende), grenze_kw, np.inf)
