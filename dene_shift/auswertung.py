"""Tagesauswertung der Lastverschiebung (Tag D und Folgetag D+1).

Konvention: Kosten in ct (brutto, nur arbeitspreisabhängige Bestandteile), Energie in kWh,
Leistung in kW, Zeitschritt 15 min. Positive Ersparnis = optimierter Start ist günstiger.

Die Preise im Flexibilitätsfenster gelten als bekannt (perfekte Voraussicht). Optional
(``day_ahead_realistisch``): vor 13 Uhr sind nur Preise bis Mitternacht bekannt.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .geraete import DT_H, Geraet, Verschiebung, bester_start, laden_sofort, lastgang, zeit_zu_slot
from .optimierung import Fenster, optimiere
from .pv import abregeln, erwartung_folgetag
from .speicher import Fahrplan, Speicher, eigenverbrauch
from .waermepumpe import Auftrag, Betrieb, Waermepumpe, Zustand, thermostat, vorhersage, waermewert_ct

SLOTS_TAG = 96
BEKANNT_AB_STUNDE = 13


def fenster_ende(start: int, geraet: Geraet, ende_tag_d: int, ende_tag_d1: int,
                 stunde_start: float, day_ahead_realistisch: bool) -> int:
    """Exklusiver Index, bis zu dem das Programm spätestens fertig sein muss."""
    ende = start + int(round(geraet.flex_stunden / DT_H))
    if day_ahead_realistisch:
        bekannt = ende_tag_d if stunde_start < BEKANNT_AB_STUNDE else ende_tag_d1
        ende = min(ende, bekannt)
    return ende


@dataclass(frozen=True)
class Uebertrag:
    """Was ein Tag dem nächsten übergibt, jeweils (wie geplant, optimiert)."""
    ladestand_kwh: tuple[float, float] = (0.0, 0.0)
    last_kw: tuple[np.ndarray, np.ndarray] | None = None    # Geräte vom Vortag, die nach Mitternacht noch laufen
    waerme: tuple[Zustand, Zustand] = (Zustand(), Zustand())    # Raumtemperatur und Warmwasser, nur mit Wärmepumpe


@dataclass
class TagesErgebnis:
    index: pd.DatetimeIndex
    preis_ct: np.ndarray             # Bruttopreis, 2 Tage (Tag + Folgetag)
    grundlast_kw: np.ndarray         # SLP-Rest, 2 Tage
    verschiebungen: list[Verschiebung]
    geraete: list[Geraet]
    verfahren: str = "Enumeration"
    status: str = "Optimal"
    opt_last_kw: dict[str, np.ndarray] | None = None   # nur beim MILP gesetzt
    ref_eauto_kw: np.ndarray | None = None             # ungesteuertes Laden (flexibles E-Auto)
    pv_kw: np.ndarray | None = None                    # mögliche PV-Leistung, nur mit PV-Anlage gesetzt
    pv_opt_kw: np.ndarray | None = None                # nach Abregelung bei negativem Endpreis
    verguetung_ct: np.ndarray | None = None
    speicher_ref: Fahrplan | None = None               # Betrieb ohne Preissteuerung, nur mit Batteriespeicher gesetzt
    speicher_opt: Fahrplan | None = None
    speicherwert_ct: tuple[float, float] = (0.0, 0.0)  # Wert je kWh Ladestand um 0 Uhr und um 24 Uhr
    lastwert_ct: np.ndarray | None = None              # Kosten einer zusätzlichen kWh Last, mit Speicher

    pv_plan_kw: np.ndarray | None = None               # Ertrag, mit dem geplant wurde: Folgetag ist eine Erwartung
    vortag_kw: tuple[np.ndarray, np.ndarray] | None = None   # Geräte vom Vortag (wie geplant, optimiert), nur verkettet

    wp_ref: Betrieb | None = None                      # Thermostat, nur mit Wärmepumpe gesetzt
    wp_opt: Betrieb | None = None
    waermewert_ct: tuple[float, float] = (0.0, 0.0)    # Wert je °C Raumtemperatur und je kWh Warmwasser um 24 Uhr

    def wp(self, optimiert: bool) -> Betrieb | None:
        return self.wp_opt if optimiert else self.wp_ref

    def basis_kw(self, optimiert: bool) -> np.ndarray:
        """Haushaltslast plus Wärmepumpe plus Geräte vom Vortag, die nach Mitternacht noch laufen."""
        last = self.grundlast_kw if self.vortag_kw is None else self.grundlast_kw + self.vortag_kw[optimiert]
        return last if self.wp(optimiert) is None else last + self.wp(optimiert).strom_kw

    def uebertrag(self, n_tag: int) -> Uebertrag:
        """Ladestand um 24 Uhr und Gerätelast nach Mitternacht für den nächsten Tag."""
        stand = (0.0, 0.0) if self.speicher_ref is None else tuple(float(self.speicher(o).ladestand_kwh[n_tag]) for o in (False, True))
        waerme = (Zustand(), Zustand()) if self.wp_ref is None else tuple(self.wp(o).zustand(n_tag) for o in (False, True))
        return Uebertrag(stand, tuple(sum(self.lastgang_kw(o).values(), np.zeros(len(self.preis_ct)))[n_tag:] for o in (False, True)), waerme)

    def speicher(self, optimiert: bool) -> Fahrplan | None:
        return self.speicher_opt if optimiert else self.speicher_ref

    def netz_kw(self, optimiert: bool) -> tuple[np.ndarray, np.ndarray]:
        """Netzbezug und Einspeisung in kW je Viertelstunde, nach PV-Eigenverbrauch und Speicher."""
        saldo = self.basis_kw(optimiert) + sum(self.lastgang_kw(optimiert).values())
        if self.pv_kw is not None:
            saldo = saldo - self.pv(optimiert)
        if (plan := self.speicher(optimiert)) is not None:
            saldo = saldo + plan.laden_kw - plan.entladen_kw
        return np.maximum(saldo, 0), np.maximum(-saldo, 0)

    def pv(self, optimiert: bool) -> np.ndarray:
        """Genutzte PV-Leistung. Abgeregelt wird nur im optimierten Betrieb, sonst fehlt die Steuerung."""
        return self.pv_opt_kw if optimiert else self.pv_kw

    def lastgang_kw(self, optimiert: bool) -> dict[str, np.ndarray]:
        if optimiert and self.opt_last_kw is not None:
            return self.opt_last_kw
        n = len(self.preis_ct)
        last = {g.name: lastgang(n, g, v.start_opt if optimiert else v.start_ref)
                for g, v in zip(self.geraete, self.verschiebungen)}
        if not optimiert and self.ref_eauto_kw is not None:
            last["E-Auto"] = self.ref_eauto_kw
        return last

    def kosten_ct(self, optimiert: bool) -> dict[str, float]:
        return {n: float(np.nansum(self.preis_ct * p) * DT_H) for n, p in self.lastgang_kw(optimiert).items()}


def tag_konkret(preis_brutto: pd.Series, slp_kw: pd.Series, geraete: list[Geraet],
                tag: pd.Timestamp, day_ahead_realistisch: bool = False,
                grenze_kw: float | None = None, eauto_flexibel: bool = False,
                eauto_pmin_kw: float = 0.0, steuve_grenze_kw: np.ndarray | None = None,
                pv_kw: pd.Series | None = None, verguetung_ct: pd.Series | None = None,
                speicher: Speicher | None = None, vortag: Uebertrag | None = None,
                bewerten: bool = True, folgetag_bekannt: bool = False,
                waermepumpe: Waermepumpe | None = None) -> TagesErgebnis:
    """Analyse für einen Kalendertag mit echten Preisen von Tag D und D+1.

    Optimiert wird immer mit dem gemeinsamen MILP (``optimierung.py``). Ist die Leistungsgrenze
    nicht einhaltbar, wird ohne Grenze gerechnet und ``status = "Grenze unerfüllbar"`` gesetzt.
    ``verschiebungen`` enthält die Referenz (geplanter Start) und – nur zur Validierung – das
    Ergebnis der Enumeration je Gerät.

    ``steuve_grenze_kw`` (Länge = 2 Tage, siehe ``netz.dimm_profil``) gilt für Referenz und
    Optimierung, damit beide denselben Netzeingriff erleben. Mit PV (``pv_kw``, ``verguetung_ct``) steigt der
    Deckel um den PV-Überschuss nach der Haushaltslast, weil nur der Netzbezug begrenzt ist.

    ``vortag`` (mit Speicher oder Wärmepumpe) gibt Ladestand, Raumtemperatur, Warmwasser und Gerätelast vom Vortag vor,
    siehe ``kette.py``. Mit ``waermepumpe`` ist die Referenz ein Thermostat (``waermepumpe.thermostat``).
    Die Planung kennt die PV-Leistung nur für ``tag``, für den Folgetag gilt ``pv.erwartung_folgetag``. Ohne Speicher
    wird der Folgetag mit dem tatsächlichen Ertrag abgerechnet. Mit Speicher zählt nur ``tag``, der Folgetag wird am
    nächsten Tag neu geplant. ``folgetag_bekannt=True`` rechnet zum Vergleich mit perfekter Vorhersage.
    ``bewerten=False`` spart die Berechnung der Schattenpreise.
    """
    idx = preis_brutto.index
    i0 = zeit_zu_slot(idx, tag, "00:00")
    i1 = zeit_zu_slot(idx, tag + pd.Timedelta(days=1), "00:00")
    i2 = zeit_zu_slot(idx, tag + pd.Timedelta(days=2), "00:00")
    preis = preis_brutto.to_numpy()[i0:i2]
    last = slp_kw.to_numpy()[i0:i2]
    start = vortag.ladestand_kwh if vortag is not None and speicher is not None else (None, None)
    vortag_kw = None
    if vortag is not None and vortag.last_kw is not None:
        vortag_kw = tuple(np.concatenate([p, np.zeros(len(last))])[:len(last)] for p in vortag.last_kw)
    last_ref, last_opt = (last, last) if vortag_kw is None else (last + p for p in vortag_kw)
    pv = pv_opt = pv_plan_opt = verg = None
    deckel_ref = deckel_opt = steuve_grenze_kw
    if pv_kw is not None:
        pv = pv_echt = np.nan_to_num(pv_kw.to_numpy(dtype=float)[i0:i2])
        if not folgetag_bekannt:
            pv = np.concatenate([pv[:i1 - i0], erwartung_folgetag(pv_kw, tag)[:i2 - i1]])
        verg = np.nan_to_num(verguetung_ct.to_numpy(dtype=float)[i0:i2])
        pv_opt = pv_plan_opt = abregeln(pv, preis)
        if steuve_grenze_kw is not None:
            deckel_ref, deckel_opt = (steuve_grenze_kw + np.maximum(p - l, 0) for p, l in ((pv, last_ref), (pv_opt, last_opt)))
    auftrag = wp_ref = None
    if waermepumpe is not None:
        waerme = vortag.waerme if vortag is not None else (Zustand(), Zustand())
        u = vorhersage(tag, idx[i0:i2])
        wp_ref = thermostat(u, waermepumpe.soll, waerme[0], deckel_ref)
        auftrag = Auftrag(waermepumpe, u, waerme[1], i2 - i0 if np.isfinite(preis).all() else i1 - i0, i1 - i0)
        if deckel_ref is not None:                      # Wallbox und Wärmepumpe teilen sich den Deckel
            deckel_ref = np.maximum(deckel_ref - wp_ref.strom_kw, 0)
    versch, fenster, ref_eauto = [], [], None
    for g in geraete:
        s = zeit_zu_slot(idx, tag, g.standard_start) - i0
        h = int(g.standard_start[:2]) + int(g.standard_start[3:5]) / 60
        ende = max(fenster_ende(s, g, i1 - i0, i2 - i0, h, day_ahead_realistisch), s + g.dauer_slots)
        if g.name == "E-Auto" and eauto_flexibel:
            pmax = np.full(len(preis), g.hoechstleistung_kw)
            if deckel_ref is not None:
                pmax = np.minimum(pmax, deckel_ref)
            ref_eauto = laden_sofort(g.energie_kwh, s, pmax, eauto_pmin_kw)
            ende = max(ende, int(np.flatnonzero(ref_eauto)[-1]) + 1)    # Referenz ist immer zulässig
        versch.append(bester_start(preis, g, s, ende))
        fenster.append(Fenster(s, ende))
    erg = TagesErgebnis(idx[i0:i2], preis, last, versch, geraete, verfahren="MILP",
                         ref_eauto_kw=ref_eauto, pv_plan_kw=pv, pv_kw=pv, pv_opt_kw=pv_opt, verguetung_ct=verg, vortag_kw=vortag_kw,
                         wp_ref=wp_ref)
    if auftrag is not None:                             # „optimiert“ gilt nur, falls die Optimierung scheitert
        erg.wp_opt = thermostat(u, waermepumpe.soll, waerme[1], deckel_opt)
        erg.waermewert_ct = waermewert_ct(u, waermepumpe.soll, preis, np.arange(i2 - i0) >= i1 - i0)
    if pv is not None and speicher is None:             # geplant mit der Erwartung, abgerechnet mit dem tatsächlichen Ertrag
        erg.pv_kw, erg.pv_opt_kw = pv_echt, abregeln(pv_echt, preis)
    # Der Speicher plant über beide Tage. Ohne Preise für den Folgetag bleibt es beim gewählten Tag.
    n_plan = i2 - i0 if np.isfinite(preis).all() else i1 - i0
    if speicher is not None:
        erg.speicher_ref, erg.speicher_opt = (              # „optimiert“ gilt nur, falls die Optimierung scheitert
            eigenverbrauch(speicher, erg.basis_kw(o) + sum(erg.lastgang_kw(o).values()),
                           pv if pv is not None else np.zeros(len(last)), n_plan, start[o]) for o in (False, True))
    if not geraete and speicher is None and waermepumpe is None:
        return erg
    opt = optimiere(preis, geraete, fenster, last_opt, grenze_kw, eauto_flexibel,
                    eauto_pmin_kw=eauto_pmin_kw, steuve_grenze_kw=deckel_opt,
                    pv_kw=pv if speicher else pv_plan_opt, verguetung_ct=verg, speicher=speicher, n_plan=n_plan,
                    mitternacht=i1 - i0 if bewerten else None, start_kwh=start[1], waermepumpe=auftrag)
    erg.status = opt.status
    if opt.status != "Optimal" and grenze_kw is not None:
        opt = optimiere(preis, geraete, fenster, last_opt, None, eauto_flexibel,
                        eauto_pmin_kw=eauto_pmin_kw, steuve_grenze_kw=deckel_opt,
                        pv_kw=pv if speicher else pv_plan_opt, verguetung_ct=verg, speicher=speicher, n_plan=n_plan,
                    mitternacht=i1 - i0 if bewerten else None, start_kwh=start[1], waermepumpe=auftrag)   # Rückfall ohne Grenze
        erg.status = "Grenze unerfüllbar"
    if opt.status == "Optimal":
        erg.opt_last_kw = opt.last_kw
        erg.speicher_opt = opt.speicher
        erg.wp_opt = opt.waermepumpe
        if speicher is not None and pv is not None:
            erg.pv_opt_kw = opt.pv_kw
        erg.speicherwert_ct, erg.lastwert_ct = opt.speicherwert_ct, opt.lastwert_ct
    return erg
