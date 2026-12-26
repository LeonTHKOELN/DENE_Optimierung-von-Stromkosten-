"""Verschiebbare Haushaltsgeräte (Waschmaschine, Trockner, Waschtrockner, Spülmaschine).

Ein Gerät ist ein festes Leistungsprofil je Viertelstunde (kW). Ein Programm wird nicht
unterbrochen; verschoben wird nur der Startzeitpunkt (wie bei einer Startzeitvorwahl).

Optimierung: Für einen Programmstart sind nur endlich viele Startzeitpunkte möglich
(ein Viertelstundenraster im Flexibilitätsfenster). Die Kosten aller Startzeitpunkte
werden per Faltung exakt berechnet und das Minimum gewählt (vollständige Enumeration).
Das ist für einen einzelnen, nicht unterbrechbaren Block global optimal; ein LP/MILP ist
dafür nicht nötig.

Standardprofile: gemessene Mittelprofile (DEDDIAG), unverändert, siehe unten.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

DT_H = 0.25  # Zeitschritt in Stunden


@dataclass(frozen=True)
class Geraet:
    name: str
    profil_kw: tuple[float, ...]       # mittlere Leistung je Viertelstunde
    nutzungen_pro_jahr: float
    standard_start: str = "18:00"
    flex_stunden: float = 24.0          # spätestens fertig nach Start + flex_stunden
    im_h25: bool = True                 # Energie im H25 enthalten (wird dort herausgerechnet)
    pmax_kw: float | None = None        # Höchstleistung, falls regelbar (Wallbox); sonst Profilspitze

    @property
    def hoechstleistung_kw(self) -> float:
        return self.pmax_kw if self.pmax_kw is not None else max(self.profil_kw)

    @property
    def dauer_slots(self) -> int:
        return len(self.profil_kw)

    @property
    def dauer_h(self) -> float:
        return self.dauer_slots * DT_H

    @property
    def energie_kwh(self) -> float:
        return float(np.sum(self.profil_kw) * DT_H)



# --- Standardgeräte ----------------------------------------------------------------
# Gemessene Mittelprofile, unverändert übernommen: DEDDIAG Haus 12 (Wenninger, Maier, Schmidt
# 2021, Scientific Data 8:176, doi:10.1038/s41597-021-00963-2, CC BY 4.0), Projekt-Excel
# "Verbraeuche_Haushalt_AP3.xlsx", Blatt "Lastprofile". Energie: Waschen 0,48 kWh,
# Trocknen 1,46 kWh, Waschen+Trocknen 1,94 kWh, Spülmaschine 0,88 kWh.
DATEI_PROFILE = Path(__file__).resolve().parents[1] / "daten" / "geraeteprofile_deddiag_haus12.csv"
# Nutzungen pro Jahr und häufigste Startstunde: Daten-Logbuch, Blatt "Verbraucher_Startzeiten".
# Die Starts aus ca. 320 Messtagen gelten als Jahreswert (Annahme der Gruppe).
NUTZUNG = pd.read_csv(DATEI_PROFILE.with_name("geraete_nutzung.csv"), sep=";").set_index("geraet")
FLEX_WASCHTROCKNER_H = 24.0                    # Waschtrockner: fertig bis 24 h nach geplantem Start
FLEX_SPUELEN_H = 23.0                          # Spülmaschine: fertig bis 07:00 Uhr am Folgetag


def _gemessen(spalte: str) -> tuple[float, ...]:
    p = pd.read_csv(DATEI_PROFILE, sep=";")[spalte].to_numpy(dtype=float)
    p = np.trim_zeros(np.nan_to_num(p), "b")
    return tuple(float(x) for x in p)


# E-Auto (AP3-Excel, Blatt "E-Auto"): VW ID.7 Pro
EAUTO_VERBRAUCH_KWH_100KM = 18.1   # ADAC Ecotest, Mischbetrieb inkl. Ladeverluste
EAUTO_AKKU_KWH = 77.0              # Netto-Energiegehalt (VW Newsroom)
EAUTO_WALLBOX_KW = 11.0            # AC-Laden zu Hause, max. 11 kW
EAUTO_KM_PRO_TAG = 31              # 11.312 km/a (KBA 2025, Ø Elektro-Pkw) / 365
EAUTO_SOC_ABFAHRT = 0.80           # Ladestand bei Abfahrt (Stute et al. 2024, Gl. 12)
EAUTO_SOC_MIN = 0.20               # Reserve bei Ankunft (Stute et al. 2024, Gl. 13)
EAUTO_PMIN_3P_KW = 4.14            # 3 x 230 V x 6 A: kleinste Ladeleistung dreiphasig
EAUTO_PMIN_1P_KW = 1.38            # 1 x 230 V x 6 A: nur mit Phasenumschaltung


def eauto_soc_ankunft(km: float, soc_abfahrt: float = EAUTO_SOC_ABFAHRT, akku_kwh: float = EAUTO_AKKU_KWH) -> float:
    """Ladestand (0-1) bei Ankunft nach ``km``, wenn mit ``soc_abfahrt`` losgefahren wurde.

    Der ADAC-Verbrauch enthält die Ladeverluste bereits, deshalb gibt es keinen eigenen
    Wirkungsgrad. Vereinfachung: Der Ladestand bei Ankunft wird dadurch leicht unterschätzt.
    """
    return soc_abfahrt - km * EAUTO_VERBRAUCH_KWH_100KM / 100 / akku_kwh


def eauto_km_max(soc_abfahrt: float = EAUTO_SOC_ABFAHRT, akku_kwh: float = EAUTO_AKKU_KWH,
                 soc_min: float = EAUTO_SOC_MIN) -> int:
    """Längste Strecke, nach der bei Ankunft noch ``soc_min`` im Akku ist."""
    return int((soc_abfahrt - soc_min) * akku_kwh / (EAUTO_VERBRAUCH_KWH_100KM / 100))


def laden_sofort(energie_kwh: float, start: int, pmax_kw: np.ndarray, pmin_kw: float = 0.0) -> np.ndarray:
    """Referenz: ungesteuertes Laden ab Ankunft mit der jeweils erlaubten Höchstleistung.

    ``pmax_kw`` ist die erlaubte Leistung je Viertelstunde (Wallbox, ggf. gedimmt). Liegt sie unter
    ``pmin_kw``, pausiert die Ladung. Die letzte Viertelstunde ist ein Mittelwert: Das Auto ist
    mittendrin fertig (0,44 kW im Mittel = 36 s mit 11 kW).
    """
    p = np.zeros(len(pmax_kw))
    rest = energie_kwh / DT_H                                      # in kW-Viertelstunden
    for t in range(start, len(p)):
        if rest <= 1e-9:
            return p
        if pmax_kw[t] >= pmin_kw:
            p[t] = min(pmax_kw[t], rest)
            rest -= p[t]
    if rest > 1e-9:
        raise ValueError("Energie passt nicht in den Zeitraum")
    return p


def eauto(km: float = EAUTO_KM_PRO_TAG, wallbox_kw: float = EAUTO_WALLBOX_KW,
          verbrauch_kwh_100km: float = EAUTO_VERBRAUCH_KWH_100KM) -> Geraet:
    """Ladevorgang für ``km`` Reichweite: volle Wallbox-Leistung, letzte Viertelstunde anteilig.

    Ladeenergie = km x Verbrauch/100 (Ladeverluste sind im ADAC-Verbrauch enthalten).
    Beispiel 31 km -> 5,61 kWh -> 11 / 11 / 0,44 kW (wie AP3-Excel).
    Nicht im H25 enthalten (Zusatzverbraucher, AP4).
    """
    if km <= 0:
        raise ValueError("Reichweite muss positiv sein")
    energie = round(km * verbrauch_kwh_100km / 100, 4)
    je_vs = wallbox_kw * DT_H
    voll = int(energie // je_vs)
    rest = energie - voll * je_vs
    profil = (wallbox_kw,) * voll + ((rest / DT_H,) if rest > 1e-9 else ())
    return Geraet("E-Auto", profil, nutzungen_pro_jahr=365, standard_start="18:00",
                  flex_stunden=13.0, im_h25=False, pmax_kw=wallbox_kw)


def _standard_geraete() -> dict[str, Geraet]:
    n, start = NUTZUNG["nutzungen_pro_jahr"], NUTZUNG["haeufigster_start"]
    return {
        "Waschmaschine": Geraet("Waschmaschine", _gemessen("waschen_kw"), n["Waschmaschine"], start["Waschmaschine"]),
        "Wäschetrockner": Geraet("Wäschetrockner", _gemessen("trocknen_kw"), n["Wäschetrockner"],
                                 start["Wäschetrockner"]),
        # Nicht jede Wäsche wird getrocknet: So viele vollständige Durchgänge (Waschen + Trocknen) gibt es pro Jahr.
        "Waschtrockner": Geraet("Waschtrockner", _gemessen("waschen_trocknen_kw"), n["Wäschetrockner"],
                                start["Waschmaschine"], FLEX_WASCHTROCKNER_H),
        "Spülmaschine": Geraet("Spülmaschine", _gemessen("spuelen_kw"), n["Spülmaschine"], start["Spülmaschine"],
                               FLEX_SPUELEN_H),
        "E-Auto": eauto(),
    }


STANDARD_GERAETE: dict[str, Geraet] = _standard_geraete()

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
