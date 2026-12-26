"""PV-Anlage: Leistung je Viertelstunde und Einspeisevergütung.

Datengrundlage: Daten-Logbuch, Blätter ``Wetter_Hameln_2026`` (Strahlung auf die Modulfläche, 35° Süd)
und ``PV_Anlage_SFH28`` (Parameter), exportiert nach ``daten/pv_strahlung_2026.csv`` und
``daten/pv_parameter.csv``.

    P_PV = Anlagenleistung x Strahlung / 1000 x Anlagenwirkungsgrad, höchstens Nennleistung Wechselrichter

Der Ertrag gilt als bekannt (perfekte Voraussicht), wie die Börsenpreise. Die Einspeisegrenze (7,2 kW) liegt
über der Wechselrichterleistung (6 kW) und wirkt deshalb nie. Abgeregelt wird nur bei negativem Endpreis,
siehe ``abregeln``.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .slp import jahresindex

DATEN_DIR = Path(__file__).resolve().parents[1] / "daten"
JAHR = 2026
_P = pd.read_csv(DATEN_DIR / "pv_parameter.csv", sep=";").set_index("parameter")["wert"]
ANLAGE_KWP = float(_P["anlagenleistung_kwp"])
WECHSELRICHTER_KW = float(_P["wechselrichter_kw"])
WIRKUNGSGRAD = float(_P["anlagenwirkungsgrad"])
VERGUETUNG_CT = float(_P["einspeiseverguetung_ct_kwh"])


def pv_leistung() -> pd.Series:
    """PV-Leistung 2026 in kW. ``NaN``, wo das Logbuch noch keine Wetterdaten hat (ab 24.12.2026)."""
    df = pd.read_csv(DATEN_DIR / "pv_strahlung_2026.csv", sep=";")
    index = jahresindex(JAHR)
    if len(df) != len(index):
        raise ValueError(f"pv_strahlung_2026.csv: {len(df)} statt {len(index)} Viertelstunden")
    kw = ANLAGE_KWP * df["strahlung_w_m2"].to_numpy(dtype=float) / 1000 * WIRKUNGSGRAD
    return pd.Series(np.minimum(kw, WECHSELRICHTER_KW), index=index, name="pv_kw")


def einspeiseverguetung(boerse_ct: pd.Series) -> pd.Series:
    """Vergütung in ct/kWh: fester EEG-Satz, 0 bei negativem Börsenpreis (§ 51 EEG)."""
    return pd.Series(np.where(boerse_ct < 0, 0.0, VERGUETUNG_CT), index=boerse_ct.index, name="verguetung_ct")


def abregeln(pv_kw: np.ndarray, preis_ct: np.ndarray) -> np.ndarray:
    """Optimale PV-Leistung: 0, solange der Endpreis negativ ist, sonst unverändert.

    Bei negativem Endpreis wird Netzbezug bezahlt und die Einspeisung nicht vergütet. Jede kWh PV-Strom würde
    dann bezahlten Bezug verdrängen. Bei Preisen ab 0 ist Eigenverbrauch oder Einspeisung nie schlechter.
    """
    return np.where(preis_ct < 0, 0.0, pv_kw)
