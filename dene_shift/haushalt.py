"""Haushaltslast SFH28 für 2026 und Abzug der einzeln modellierten Geräte.

ANNAHME: Der Haushalt SFH28 (Datensatz WPuQ, Messung 2019) verbraucht 2026 so viel wie 2019. Jeder
Tag 2026 bekommt das Lastprofil eines passenden Tages aus 2019 (Wochentag, Feiertag). Die Zuordnung
steht im Daten-Logbuch, Blatt ``Verbrauch_SFH28_2026``, exportiert nach ``daten/sfh28_2026.csv``.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from .geraete import STANDARD_GERAETE
from .slp import jahresindex

DATEI_SFH28 = Path(__file__).resolve().parents[1] / "daten" / "sfh28_2026.csv"
JAHR = 2026
VERBRAUCH_KWH = 3099.4492       # SFH28, gemessener Haushaltsstrom 2019 (Blatt Verbrauch_SFH28_2019)


def lade_sfh28() -> pd.DataFrame:
    """Viertelstundenwerte 2026: Spalte ``kw`` (Haushalt gesamt), ``quelltag_2019`` und die
    Vergleichsspalten des Logbuchs in W (``ohne_…_w``)."""
    df = pd.read_csv(DATEI_SFH28, sep=";", parse_dates=["quelltag_2019"])
    index = jahresindex(JAHR)
    if len(df) != len(index):
        raise ValueError(f"{DATEI_SFH28.name}: {len(df)} statt {len(index)} Viertelstunden")
    df.index = index
    df["kw"] = df["haushalt_w"] / 1000
    return df


def geraete_kwh(namen: Iterable[str]) -> float:
    """Jahresverbrauch der ausgewählten Haushaltsgeräte in kWh, wie im Logbuch berechnet.

    Der Waschtrockner enthält das Waschen und das Trocknen. Jeder Anteil wird nur einmal gezählt.
    """
    namen = set(namen)
    anteile = {"Waschmaschine": {"Waschmaschine", "Waschtrockner"},
               "Wäschetrockner": {"Wäschetrockner", "Waschtrockner"},
               "Spülmaschine": {"Spülmaschine"}}
    return sum(STANDARD_GERAETE[g].energie_kwh * STANDARD_GERAETE[g].nutzungen_pro_jahr
               for g, ausloeser in anteile.items() if namen & ausloeser)


def restfaktor(namen: Iterable[str]) -> float:
    """Faktor auf die Haushaltslast: Jede Viertelstunde sinkt um denselben Anteil, nie unter 0."""
    return 1 - geraete_kwh(namen) / VERBRAUCH_KWH
