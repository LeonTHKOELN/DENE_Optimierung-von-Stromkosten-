"""Jahresauswertung: Kosten je Tarif für alle Tage mit Börsenpreisen, Tag für Tag mit dem Modell der App.

Geräte laufen hier nicht täglich, sondern so oft wie im Daten-Logbuch angenommen (204 Wasch-, 113 Trocken- und
238 Spülgänge im Jahr), gleichmäßig verteilt. So passt ihre Energie zu dem Verbrauch, der aus der Haushaltslast
herausgerechnet ist. Das E-Auto lädt jeden Tag.

Ohne Speicher wird jeder Tag für sich geplant. Mit Speicher sind die Tage verkettet (``kette.py``). Dann zählen die
Kosten am Zähler je Kalendertag. Was am letzten Tag im Speicher bleibt, wird nicht gutgeschrieben.

Mit Wärmepumpe wäre eine Kette über das ganze Jahr zu langsam. Jeder Monat ist deshalb eine eigene Kette mit sieben Tagen
Vorlauf, die Monate laufen gleichzeitig. Zusätzlich wird ein Thermostat an der Untergrenze des Komfortbands gerechnet
(Spalten ``…_kalt``): So lässt sich die Ersparnis durch Verschieben von der Ersparnis durch kühlere Räume trennen.

Einheiten: Kosten in ct brutto, Energie in kWh.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from functools import partial
from os import cpu_count

import numpy as np
import pandas as pd

from .auswertung import tag_konkret
from .geraete import STANDARD_GERAETE, Geraet
from .kette import VORLAUF_TAGE, Kette, parallel
from .speicher import eigenverbrauch
from .tageskosten import (fixkosten_ct, geraete_mit_pv, kosten_dynamisch, kosten_festpreis, netzkosten_ct,
                          tagesenergie_kwh)
from .waermepumpe import WETTER, thermostat, umgebung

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


def _je_geraet(e, m3: bool, pv: bool) -> dict:
    ref, opt = (({n: w[0] for n, w in geraete_mit_pv(e, o).items()} if pv else e.kosten_ct(o)) for o in (False, True))
    return {(NETZ[m3], n): ref[n] - opt[n] for n in ref}


def _eine_kette(art: str, preis: pd.Series, last_kw: pd.Series, plan: list[list[Geraet]], optionen: dict,
                tage: list[pd.Timestamp], letzter: pd.Timestamp, fertig: Callable[[], None]) -> dict[pd.Timestamp, tuple[dict, dict, bool]]:
    """Aufeinanderfolgende Tage eines Tarifs. ``art``: "fest" oder ein Wert aus ``NETZ``."""
    wp = optionen.get("waermepumpe")
    beginn = max(tage[0] - pd.Timedelta(days=VORLAUF_TAGE), pd.Timestamp(tage[0].year, 1, 1)) if wp else None
    kette = Kette(preis, last_kw, lambda t: plan[t.day_of_year - 1], optionen, beginn=beginn)
    if wp:
        kette.start(tage[0], fertig)
    rest = []                               # Referenzlast ohne Wärmepumpe, für das Thermostat an der Untergrenze
    m3 = art == NETZ[True]
    ergebnis = {}
    for tag in tage:
        e = kette.rechne_tag(tag)
        k = {}
        for o, name in ((False, "geplant"), (True, "optimiert")):
            k[f"{art}_{name}"] = netzkosten_ct(e, tag, o) + (0 if art == "fest" else fixkosten_ct(m3))
            if tag == letzter:          # Geräte, die nach dem letzten Tag noch laufen: zum vollen Netzpreis
                nach = e.index.date > tag.date()
                k[f"{art}_{name}"] += float(np.nansum(sum(e.lastgang_kw(o).values(), np.zeros(len(nach)))[nach] * e.preis_ct[nach]) / 4)
        k["kwh"] = sum(tagesenergie_kwh(e, tag).values())
        if wp:
            n = int((e.index.date == tag.date()).sum())
            sonst = e.basis_kw(False) + sum(e.lastgang_kw(False).values(), np.zeros(len(e.index))) - e.wp_ref.strom_kw
            leer = np.zeros(n)
            rest.append(pd.DataFrame({"last": sonst[:n], "pv": leer if e.pv_kw is None else e.pv_kw[:n], "preis": e.preis_ct[:n],
                                      "verguetung": leer if e.verguetung_ct is None else e.verguetung_ct[:n]}, index=e.index[:n]))
        ergebnis[tag] = k, {} if art == "fest" else _je_geraet(e, m3, e.pv_kw is not None), e.status != "Optimal"
        fertig()
    if wp:
        zusatz = 0 if art == "fest" else fixkosten_ct(m3)
        for tag, ct in _kalt(pd.concat(rest), wp.t_min, optionen.get("speicher")).items():
            ergebnis[tag][0][f"{art}_kalt"] = ct + zusatz
    return ergebnis


def _kalt(df: pd.DataFrame, soll_c: float, speicher) -> dict[pd.Timestamp, float]:
    """Kosten am Zähler je Tag, wenn das Thermostat auf der Untergrenze steht. Geräte und Speicher wie geplant."""
    w = WETTER.loc[df.index]
    last = df["last"].to_numpy() + thermostat(umgebung(df.index, w["aussen_c"].to_numpy(), w["strahlung"].to_numpy()), soll_c).strom_kw
    saldo = last - df["pv"].to_numpy()
    if speicher is not None:
        f = eigenverbrauch(speicher, last, df["pv"].to_numpy(), len(df), 0.0)
        saldo = saldo + f.laden_kw - f.entladen_kw
    kosten = pd.Series((df["preis"] * np.maximum(saldo, 0) - df["verguetung"] * np.maximum(-saldo, 0)) / 4, index=df.index)
    return {pd.Timestamp(t): float(k) for t, k in kosten.groupby(df.index.date).sum().items()}


def _ein_tag(tag: pd.Timestamp, geraete: list[Geraet], preise: dict[bool, pd.Series], last_kw: pd.Series,
             festpreis_ct: float, optionen: dict) -> tuple[dict, dict, bool]:
    pv = optionen.get("pv_kw") is not None
    k, je_geraet, verletzt = {}, {}, False
    for m3, preis in preise.items():
        e = tag_konkret(preis, last_kw, geraete, tag, **optionen)
        verletzt |= e.status != "Optimal"
        for optimiert, art in ((False, "geplant"), (True, "optimiert")):
            k[f"{NETZ[m3]}_{art}"] = sum(kosten_dynamisch(e, tag, optimiert, fixkosten_ct(m3)).values())
        je_geraet |= _je_geraet(e, m3, pv)
    k["kwh"] = sum(tagesenergie_kwh(e, tag).values())
    k["fest_ohne_anlage"] = k["kwh"] * festpreis_ct
    if pv:
        k["fest_geplant"] = sum(kosten_festpreis(e, tag, festpreis_ct).values())
        if geraete:
            fest = pd.Series(float(festpreis_ct), index=last_kw.index)
            e = tag_konkret(fest, last_kw, geraete, tag, **optionen)
            verletzt |= e.status != "Optimal"
        k["fest_optimiert"] = sum(kosten_festpreis(e, tag, festpreis_ct, optimiert=bool(geraete)).values())
    else:           # ohne PV ist beim Festpreis die Uhrzeit egal
        k["fest_geplant"] = k["fest_optimiert"] = k["fest_ohne_anlage"]
    return k, je_geraet, verletzt


def jahreskosten(preise: dict[bool, pd.Series], last_kw: pd.Series, geraete: list[Geraet], festpreis_ct: float,
                 optionen: dict, tage: list[pd.Timestamp] | None = None,
                 fortschritt: Callable[[float], None] | None = None) -> Jahr:
    """Rechnet alle ``tage`` durch. Mit Speicher oder Wärmepumpe müssen es alle Tage ab dem 01.01. sein.

    Args:
        preise: Endpreis brutto in ct/kWh, ``{False: festes Netzentgelt, True: Modul 3}``.
        last_kw: Haushaltslast nach Abzug der gewählten Geräte.
        optionen: weitere Argumente für ``tag_konkret`` (Hausanschluss, PV, Speicher, E-Auto, Wärmepumpe).
        fortschritt: wird mit dem erledigten Anteil (0 bis 1) aufgerufen.
    """
    tage = tage if tage is not None else rechenbare_tage(preise[False])
    plan = geraete_je_tag(geraete)
    zeilen, je_geraet, verletzt = {t: {} for t in tage}, {t: {} for t in tage}, 0

    def merke(t: pd.Timestamp, werte: tuple[dict, dict, bool]) -> None:
        nonlocal verletzt
        zeilen[t] |= werte[0]
        je_geraet[t] |= werte[1]
        verletzt += werte[2]

    wp = optionen.get("waermepumpe")
    if optionen.get("speicher") is None and wp is None:
        # Threads genügen: Der Solver läuft als eigenes Programm und nutzt so mehrere Kerne
        with ThreadPoolExecutor(max_workers=cpu_count() or 2) as pool:
            auftraege = {pool.submit(_ein_tag, t, plan[t.day_of_year - 1], preise, last_kw, festpreis_ct, optionen): t
                         for t in tage}
            for i, a in enumerate(as_completed(auftraege), 1):
                merke(auftraege[a], a.result())
                if fortschritt:
                    fortschritt(i / len(tage))
    else:
        pv = optionen.get("pv_kw") is not None
        reihen = {NETZ[m3]: p for m3, p in preise.items()}
        if pv or wp:                        # sonst ist beim Festpreis die Uhrzeit egal, der Speicher bleibt aus
            reihen["fest"] = pd.Series(float(festpreis_ct), index=last_kw.index)
        abschnitte = [[t for t in tage if t.month == m] for m in sorted({t.month for t in tage})] if wp else [tage]
        vorlauf = sum(min((a[0] - pd.Timestamp(a[0].year, 1, 1)).days, VORLAUF_TAGE) for a in abschnitte) if wp else 0
        ketten = parallel([partial(_eine_kette, art, p, last_kw, plan, optionen, a, tage[-1])
                           for a in abschnitte for art, p in reihen.items()], len(reihen) * (len(tage) + vorlauf), fortschritt)
        for kette in ketten:
            for t, werte in kette.items():
                merke(t, werte)
        for k in zeilen.values():
            k["fest_ohne_anlage"] = k["kwh"] * festpreis_ct
            if "fest_geplant" not in k:
                k["fest_geplant"] = k["fest_optimiert"] = k["fest_ohne_anlage"]
    kosten = pd.DataFrame.from_dict(zeilen, orient="index").sort_index()
    namen = list(dict.fromkeys(g.name for tag in plan for g in tag))
    spalten = pd.MultiIndex.from_product([NETZ.values(), namen]) if namen else None
    ersparnis = (pd.DataFrame.from_dict(je_geraet, orient="index").reindex(columns=spalten).fillna(0.0).sort_index()
                 if namen else pd.DataFrame(index=kosten.index))
    return Jahr(kosten, ersparnis, verletzt)
