"""BDEW-Standardlastprofil H25 (Haushalt, 2025) in 15-Minuten-Auflösung.

Datengrundlage: BDEW-Tabelle H25 (12 Monate x Tagtyp WT/SA/FT x 96 Viertelstunden,
normiert auf 1.000.000 kWh/a). Die Datei ``daten/bdew_h25.csv`` stammt in dieser Form aus
dem Paket demandlib (DLR, MIT-Lizenz), das die BDEW-Werte unverändert enthält.

Vorgehen nach BDEW:
1. Tagtyp je Kalendertag: WT (Mo–Fr), SA (Samstag), FT (Sonntag oder gesetzlicher Feiertag).
   24.12. und 31.12. werden – sofern kein Sonntag – wie Samstage behandelt (BDEW-Konvention).
2. Viertelstundenwert aus Monat x Tagtyp.
3. Dynamisierung mit dem Polynom 4. Grades über den Tag des Jahres (H25 ist dynamisch).
4. Skalierung auf den gewünschten Jahresverbrauch.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

DATEI_H25 = Path(__file__).resolve().parents[1] / "daten" / "bdew_h25.csv"
TZ = "Europe/Berlin"

MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]
TAGTYP_NAME = {"WT": "Werktag", "SA": "Samstag", "FT": "Sonn-/Feiertag"}
JAHRESZEIT = {12: "Winter", 1: "Winter", 2: "Winter", 3: "Frühling", 4: "Frühling",
              5: "Frühling", 6: "Sommer", 7: "Sommer", 8: "Sommer", 9: "Herbst",
              10: "Herbst", 11: "Herbst"}


@lru_cache(maxsize=4)
def lade_h25(pfad: str | Path = DATEI_H25) -> dict[tuple[int, str], np.ndarray]:
    """Liefert {(monat, tagtyp): 96 Werte in kWh je Viertelstunde bei 1 Mio. kWh/a}."""
    roh = pd.read_csv(pfad, header=[0, 1], index_col=0)
    if roh.shape[0] != 96:
        raise ValueError(f"H25-Tabelle hat {roh.shape[0]} statt 96 Zeilen")
    tabelle = {}
    for (monat, typ), spalte in roh.items():
        tabelle[(MONATE.index(monat) + 1, typ)] = spalte.to_numpy(dtype=float)
    return tabelle


def feiertage(jahr: int, bundesland: str = "NW") -> set[date]:
    import holidays

    return set(holidays.Germany(years=jahr, subdiv=bundesland).keys())


def tagtyp(tag: date, feiertag_set: set[date]) -> str:
    if tag.weekday() == 6 or tag in feiertag_set:
        return "FT"
    if tag.weekday() == 5 or (tag.month == 12 and tag.day in (24, 31)):
        return "SA"
    return "WT"


def dynamisierung(tag_des_jahres: np.ndarray) -> np.ndarray:
    t = np.asarray(tag_des_jahres, dtype=float)
    return -3.92e-10 * t**4 + 3.2e-7 * t**3 - 7.02e-5 * t**2 + 2.1e-3 * t + 1.24


def jahresindex(jahr: int) -> pd.DatetimeIndex:
    """15-min-Index in Ortszeit, inkl. Sommer-/Winterzeit (92 bzw. 100 Werte am Umstelltag)."""
    return pd.date_range(f"{jahr}-01-01", f"{jahr + 1}-01-01", freq="15min", tz=TZ,
                         inclusive="left")


def jahresprofil(jahr: int, jahresverbrauch_kwh: float, bundesland: str = "NW") -> pd.DataFrame:
    """H25-Jahresprofil, skaliert auf ``jahresverbrauch_kwh``.

    Returns:
        DataFrame (Index Ortszeit, 15 min) mit Spalten ``kwh`` (Energie je Viertelstunde),
        ``kw`` (mittlere Leistung), ``tagtyp``, ``jahreszeit``.
    """
    if jahresverbrauch_kwh <= 0:
        raise ValueError("Jahresverbrauch muss positiv sein")
    tabelle = lade_h25()
    idx = jahresindex(jahr)
    ft = feiertage(jahr, bundesland)
    tage = idx.date
    typ_je_tag = {t: tagtyp(t, ft) for t in sorted(set(tage))}
    typen = np.array([typ_je_tag[t] for t in tage])
    slot = np.asarray(idx.hour * 4 + idx.minute // 15)
    monat = np.asarray(idx.month)
    werte = np.empty(len(idx))
    for (m, ty), reihe in tabelle.items():
        maske = (monat == m) & (typen == ty)
        werte[maske] = reihe[slot[maske]]
    werte *= dynamisierung(np.asarray(idx.dayofyear))
    kwh = werte / werte.sum() * jahresverbrauch_kwh
    return pd.DataFrame({
        "kwh": kwh,
        "kw": kwh * 4,
        "tagtyp": typen,
        "jahreszeit": [JAHRESZEIT[m] for m in monat],
    }, index=idx)
