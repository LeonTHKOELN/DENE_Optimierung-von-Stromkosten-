"""Jahresauswertung: Kosten je Tarif für alle Tage mit Börsenpreisen, Tag für Tag mit dem Modell der App.

Geräte laufen hier nicht täglich, sondern so oft wie im Daten-Logbuch angenommen (204 Wasch-, 113 Trocken- und
238 Spülgänge im Jahr), gleichmäßig verteilt. So passt ihre Energie zu dem Verbrauch, der aus der Haushaltslast
herausgerechnet ist. Das E-Auto lädt jeden Tag. Jeder Tag wird für sich geplant, wie in der Tagesansicht.

Einheiten: Kosten in ct brutto, Energie in kWh.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from os import cpu_count

import numpy as np
import pandas as pd

from .auswertung import tag_konkret
from .geraete import STANDARD_GERAETE, Geraet
from .tageskosten import fixkosten_ct, geraete_mit_pv, kosten_dynamisch, kosten_festpreis, tagesenergie_kwh

NETZ = {False: "netz_fest", True: "modul3"}


def _verteilt(anzahl: int, plaetze: int) -> np.ndarray:
    """``anzahl`` gleichmäßig auf ``plaetze`` verteilte Treffer (ja/nein je Platz)."""
    stand = np.arange(plaetze + 1) * anzahl // plaetze
    return np.diff(stand) > 0


def geraete_je_tag(geraete: list[Geraet], tage: int = 365) -> list[list[Geraet]]:
    """Welche Geräte an welchem Tag des Jahres laufen. Getrocknet wird nur an Waschtagen.

    Der Waschtrockner läuft an 113 Tagen mit Trocknen und an 91 Tagen nur mit dem Waschprogramm. Ist er gewählt,
    entfallen Waschmaschine und Trockner, damit die Wäsche nicht doppelt zählt.
    """
    n = {name: int(g.nutzungen_pro_jahr) for name, g in STANDARD_GERAETE.items()}
    waschen = _verteilt(n["Waschmaschine"], tage)
    trocknen = np.zeros(tage, dtype=bool)
    trocknen[np.flatnonzero(waschen)[_verteilt(n["Trockner"], int(waschen.sum()))]] = True
    spuelen = _verteilt(n["Spülmaschine"], tage)
    kombi = any(g.name == "Waschtrockner" for g in geraete)
    plan = []
    for t in range(tage):
        heute = []
        for g in geraete:
            if g.name == "Waschtrockner" and waschen[t]:
                heute.append(g if trocknen[t] else replace(g, profil_kw=STANDARD_GERAETE["Waschmaschine"].profil_kw))
            elif g.name == "Waschmaschine" and waschen[t] and not kombi:
                heute.append(g)
            elif g.name == "Trockner" and trocknen[t] and not kombi:
                heute.append(g)
            elif g.name == "Spülmaschine" and spuelen[t]:
                heute.append(g)
            elif g.name == "E-Auto":
                heute.append(g)
        plan.append(heute)
    return plan


@dataclass
class Jahr:
    """Summen je Tag. ``kosten``: eine Spalte je Variante. ``geraete``: Ersparnis durch Verschieben je Gerät,
    Spalten (Netzentgelt, Gerät)."""
    kosten: pd.DataFrame
    geraete: pd.DataFrame
    grenze_verletzt: int = 0
    tage: int = field(init=False)

    def __post_init__(self) -> None:
        self.tage = len(self.kosten)


def rechenbare_tage(preis: pd.Series) -> list[pd.Timestamp]:
    """Tage mit Börsenpreisen für den Tag und den Folgetag, weil Geräte nach Mitternacht laufen können."""
    voll = preis.notna().groupby(preis.index.date).all()
    return [pd.Timestamp(t) for t, folge in zip(voll.index[:-1], voll.index[1:]) if voll[t] and voll[folge]]


def _ein_tag(tag: pd.Timestamp, geraete: list[Geraet], preise: dict[bool, pd.Series], last_kw: pd.Series,
             festpreis_ct: float, optionen: dict) -> tuple[dict, dict, bool]:
    pv = optionen.get("pv_kw") is not None
    planen = bool(geraete) or optionen.get("speicher") is not None
    k, je_geraet, verletzt = {}, {}, False
    for m3, preis in preise.items():
        e = tag_konkret(preis, last_kw, geraete, tag, **optionen)
        verletzt |= e.status != "Optimal"
        for optimiert, art in ((False, "geplant"), (True, "optimiert")):
            k[f"{NETZ[m3]}_{art}"] = sum(kosten_dynamisch(e, tag, optimiert, fixkosten_ct(m3)).values())
        ref, opt = (({n: w[0] for n, w in geraete_mit_pv(e, o).items()} if pv else e.kosten_ct(o)) for o in (False, True))
        je_geraet |= {(NETZ[m3], n): ref[n] - opt[n] for n in ref}
    k["kwh"] = sum(tagesenergie_kwh(e, tag).values())
    k["fest_ohne_anlage"] = k["kwh"] * festpreis_ct
    if pv:
        k["fest_geplant"] = sum(kosten_festpreis(e, tag, festpreis_ct).values())
        if planen:
            fest = pd.Series(float(festpreis_ct), index=last_kw.index)
            e = tag_konkret(fest, last_kw, geraete, tag, **optionen)
            verletzt |= e.status != "Optimal"
        k["fest_optimiert"] = sum(kosten_festpreis(e, tag, festpreis_ct, optimiert=planen).values())
    else:           # ohne PV ist beim Festpreis die Uhrzeit egal, ein Speicher bleibt aus
        k["fest_geplant"] = k["fest_optimiert"] = k["fest_ohne_anlage"]
    return k, je_geraet, verletzt


def jahreskosten(preise: dict[bool, pd.Series], last_kw: pd.Series, geraete: list[Geraet], festpreis_ct: float,
                 optionen: dict, tage: list[pd.Timestamp] | None = None,
                 fortschritt: Callable[[float], None] | None = None) -> Jahr:
    """Rechnet alle ``tage`` durch.

    Args:
        preise: Endpreis brutto in ct/kWh, ``{False: festes Netzentgelt, True: Modul 3}``.
        last_kw: Haushaltslast nach Abzug der gewählten Geräte.
        optionen: weitere Argumente für ``tag_konkret`` (Hausanschluss, PV, Speicher, E-Auto).
        fortschritt: wird mit dem erledigten Anteil (0 bis 1) aufgerufen.
    """
    tage = tage if tage is not None else rechenbare_tage(preise[False])
    plan = geraete_je_tag(geraete)
    zeilen, je_geraet, verletzt = {}, {}, 0
    # Threads genügen: Der Solver läuft als eigenes Programm und nutzt so mehrere Kerne
    with ThreadPoolExecutor(max_workers=cpu_count() or 2) as pool:
        auftraege = {pool.submit(_ein_tag, t, plan[t.day_of_year - 1], preise, last_kw, festpreis_ct, optionen): t
                     for t in tage}
        for i, a in enumerate(as_completed(auftraege), 1):
            t = auftraege[a]
            zeilen[t], je_geraet[t], v = a.result()
            verletzt += v
            if fortschritt:
                fortschritt(i / len(tage))
    kosten = pd.DataFrame.from_dict(zeilen, orient="index").sort_index()
    namen = list(dict.fromkeys(g.name for tag in plan for g in tag))
    spalten = pd.MultiIndex.from_product([NETZ.values(), namen]) if namen else None
    ersparnis = (pd.DataFrame.from_dict(je_geraet, orient="index").reindex(columns=spalten).fillna(0.0).sort_index()
                 if namen else pd.DataFrame(index=kosten.index))
    return Jahr(kosten, ersparnis, verletzt)
