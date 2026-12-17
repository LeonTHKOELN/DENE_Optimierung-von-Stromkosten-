"""Verschiebbare Haushaltsgeräte (Waschmaschine, Trockner, Waschtrockner, Spülmaschine).

Ein Gerät ist ein festes Leistungsprofil je Viertelstunde (kW). Ein Programm wird nicht
unterbrochen; verschoben wird nur der Startzeitpunkt (wie bei einer Startzeitvorwahl).

Optimierung: Für einen Programmstart sind nur endlich viele Startzeitpunkte möglich
(ein Viertelstundenraster im Flexibilitätsfenster). Die Kosten aller Startzeitpunkte
werden per Faltung exakt berechnet und das Minimum gewählt (vollständige Enumeration).
Das ist für einen einzelnen, nicht unterbrechbaren Block global optimal; ein LP/MILP ist
dafür nicht nötig.

Standardprofile: gemessene Form (DEDDIAG) mit Energie/Laufzeit laut Datenblatt, siehe unten.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

DT_H = 0.25  # Zeitschritt in Stunden


@dataclass(frozen=True)
class Geraet:
    name: str
    profil_kw: tuple[float, ...]       # mittlere Leistung je Viertelstunde
    zyklen_pro_woche: float
    standard_start: str = "18:00"
    flex_stunden: float = 24.0          # spätestens fertig nach Start + flex_stunden

    @property
    def dauer_slots(self) -> int:
        return len(self.profil_kw)

    @property
    def dauer_h(self) -> float:
        return self.dauer_slots * DT_H

    @property
    def energie_kwh(self) -> float:
        return float(np.sum(self.profil_kw) * DT_H)

    def angepasst(self, energie_kwh: float | None = None, dauer_h: float | None = None) -> "Geraet":
        """Profil auf neue Dauer strecken und/oder auf neue Energie skalieren (Form bleibt)."""
        p = np.asarray(self.profil_kw, dtype=float)
        if dauer_h is not None:
            n = max(1, int(np.ceil(dauer_h / DT_H - 1e-9)))
            if n != len(p):
                # flächentreue Streckung: kumulierte Energie über normierte Zeit neu abtasten
                kum = np.concatenate([[0.0], np.cumsum(p)])
                kum_neu = np.interp(np.linspace(0, 1, n + 1), np.linspace(0, 1, len(p) + 1), kum)
                p = np.diff(kum_neu)                      # gleiche Summe = gleiche Energie
        if energie_kwh is not None:
            if energie_kwh <= 0:
                raise ValueError("Energie je Zyklus muss positiv sein")
            p *= energie_kwh / (p.sum() * DT_H)
        return replace(self, profil_kw=tuple(float(x) for x in p))


# --- Standardgeräte ----------------------------------------------------------------
# Form: gemessene Mittelprofile (DEDDIAG Haus 12; Wenninger, Maier, Schmidt 2021,
#   Scientific Data 8:176, doi:10.1038/s41597-021-00963-2, CC BY 4.0) aus der Projekt-Excel
#   "Verbraeuche_Haushalt_AP3.xlsx", Blatt "Lastprofile".
# Energie und Laufzeit: Datenblätter (Excel-Blatt "Verbräuche"):
#   Waschtrockner Bosch WNG24442: Waschen+Trocknen 3,06 kWh / 8,67 h; nur Waschen 0,49 kWh / 3,75 h
#   Spülmaschine Bosch SMS6ECW00E: 0,65 kWh / 3,58 h
# "angepasst" = gemessene Form auf Datenblatt-Laufzeit gestreckt und auf Datenblatt-Energie skaliert.
# Trockner allein = Trocknungsteil des Waschtrockners (Differenz Waschen+Trocknen minus Waschen).
DATEI_PROFILE = Path(__file__).resolve().parents[1] / "daten" / "geraeteprofile_deddiag_haus12.csv"
DATEI_STARTZEITEN = Path(__file__).resolve().parents[1] / "daten" / "startzeiten_deddiag_haus12.csv"
NUTZUNGEN_PRO_WOCHE = 182.5 / 365 * 7          # "alle 2 Tage" = 182,5 Nutzungen/a


def _gemessen(spalte: str) -> tuple[float, ...]:
    p = pd.read_csv(DATEI_PROFILE, sep=";")[spalte].to_numpy(dtype=float)
    p = np.trim_zeros(np.nan_to_num(p), "b")
    return tuple(float(x) for x in p)


def _standard_geraete() -> dict[str, Geraet]:
    wasch = Geraet("_", _gemessen("waschen_kw"), 0).angepasst(dauer_h=3.75, energie_kwh=0.49)
    trock = Geraet("_", _gemessen("trocknen_kw"), 0).angepasst(dauer_h=8.75 - 3.75, energie_kwh=3.06 - 0.49)
    spuel = Geraet("_", _gemessen("spuelen_kw"), 0).angepasst(dauer_h=3.5, energie_kwh=0.65)
    w = NUTZUNGEN_PRO_WOCHE
    return {
        "Waschmaschine": replace(wasch, name="Waschmaschine", zyklen_pro_woche=w, standard_start="09:00"),
        "Wäschetrockner": replace(trock, name="Wäschetrockner", zyklen_pro_woche=w, standard_start="13:00"),
        "Waschtrockner": Geraet("Waschtrockner", wasch.profil_kw + trock.profil_kw, w, "09:00", 24.0),
        "Spülmaschine": replace(spuel, name="Spülmaschine", zyklen_pro_woche=w, standard_start="08:00"),
    }


def _gemessene_geraete() -> dict[str, Geraet]:
    """Profile unverändert wie gemessen (DEDDIAG Haus 12, Mittel typischer Zyklen)."""
    w = NUTZUNGEN_PRO_WOCHE
    return {
        "Waschmaschine": Geraet("Waschmaschine", _gemessen("waschen_kw"), w, "09:00"),
        "Wäschetrockner": Geraet("Wäschetrockner", _gemessen("trocknen_kw"), w, "13:00"),
        "Waschtrockner": Geraet("Waschtrockner", _gemessen("waschen_trocknen_kw"), w, "09:00"),
        "Spülmaschine": Geraet("Spülmaschine", _gemessen("spuelen_kw"), w, "08:00"),
    }


STANDARD_GERAETE: dict[str, Geraet] = _standard_geraete()     # Form gemessen, Datenblatt-Werte
GEMESSENE_GERAETE: dict[str, Geraet] = _gemessene_geraete()   # rein gemessen
PROFILSAETZE = {"Gemessen (DEDDIAG Haus 12)": GEMESSENE_GERAETE,
                "Datenblatt angepasst (Bosch, Form gemessen)": STANDARD_GERAETE}

# Welche gemessene Startverteilung zu welchem Gerät gehört
STARTVERTEILUNG_SPALTE = {"Waschmaschine": "waschmaschine", "Wäschetrockner": "trockner",
                          "Waschtrockner": "waschmaschine", "Spülmaschine": "spuelmaschine"}


def startverteilung(geraet_name: str) -> pd.Series:
    """Anteil der gemessenen Programmstarts je Stunde (Summe 1), DEDDIAG Haus 12."""
    df = pd.read_csv(DATEI_STARTZEITEN, sep=";")
    s = df.set_index("stunde")[STARTVERTEILUNG_SPALTE[geraet_name]].astype(float)
    return s / s.sum()


def kosten_je_start(preis_ct: np.ndarray, profil_kw: tuple[float, ...] | np.ndarray) -> np.ndarray:
    """Kosten in ct für jeden möglichen Startindex s (Länge len(preis) - dauer + 1).

    kosten[s] = sum_k preis[s+k] * P[k] * 0.25 h
    """
    p = np.asarray(profil_kw, dtype=float) * DT_H
    preis = np.asarray(preis_ct, dtype=float)
    if len(preis) < len(p):
        return np.array([])
    return np.correlate(preis, p, mode="valid")


@dataclass(frozen=True)
class Verschiebung:
    geraet: str
    start_ref: int
    start_opt: int
    kosten_ref_ct: float
    kosten_opt_ct: float

    @property
    def ersparnis_ct(self) -> float:
        return self.kosten_ref_ct - self.kosten_opt_ct


def bester_start(preis_ct: np.ndarray, geraet: Geraet, start_ref: int,
                 letzter_ende: int | None = None) -> Verschiebung:
    """Günstigster Start im Fenster [start_ref, letzter_ende - dauer].

    Args:
        preis_ct: Bruttopreis je Viertelstunde (ct/kWh), beginnend am Fensteranfang des Arrays.
        start_ref: Index des gewünschten (Referenz-)Starts im Array.
        letzter_ende: Exklusiver Index, bis zu dem das Programm spätestens fertig sein muss.
            Standard: start_ref + flex_stunden.
    """
    d = geraet.dauer_slots
    if letzter_ende is None:
        letzter_ende = start_ref + int(round(geraet.flex_stunden / DT_H))
    letzter_ende = min(letzter_ende, len(preis_ct))
    if start_ref < 0 or start_ref + d > len(preis_ct):
        raise ValueError("Referenzstart liegt außerhalb der Preisdaten")
    letzter_ende = max(letzter_ende, start_ref + d)       # Referenzlauf ist immer zulässig
    k = kosten_je_start(preis_ct[start_ref:letzter_ende], geraet.profil_kw)
    if np.isnan(k).all():
        raise ValueError("Keine Preise im Flexibilitätsfenster")
    s_rel = int(np.nanargmin(k))
    if not np.isnan(k[0]) and k[s_rel] >= k[0] - 1e-12:   # bei Gleichstand nicht verschieben
        s_rel = 0
    return Verschiebung(geraet.name, start_ref, start_ref + s_rel, float(k[0]), float(k[s_rel]))


def lastgang(n: int, geraet: Geraet, start: int) -> np.ndarray:
    """Leistung (kW) des Geräts auf einem Array der Länge n bei gegebenem Start."""
    out = np.zeros(n)
    p = np.asarray(geraet.profil_kw)
    ende = min(n, start + len(p))
    if start < n:
        out[start:ende] = p[: ende - start]
    return out


def zeit_zu_slot(index: pd.DatetimeIndex, tag: pd.Timestamp, uhrzeit: str) -> int:
    """Index-Position des ersten Zeitpunkts >= tag + uhrzeit (DST-sicher)."""
    h, m = (int(x) for x in uhrzeit.split(":")[:2])
    wand = pd.Timestamp(tag.date()) + pd.Timedelta(hours=h, minutes=m)   # Ortszeit (naiv)
    ziel = wand.tz_localize(index.tz, nonexistent="shift_forward", ambiguous=True)
    return int(index.searchsorted(ziel))
