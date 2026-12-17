"""Tages- und Jahresauswertung der Lastverschiebung.

Konvention: Kosten in ct (brutto, nur arbeitspreisabhängige Bestandteile), Energie in kWh,
Leistung in kW, Zeitschritt 15 min. Positive Ersparnis = optimierter Start ist günstiger.

Day-Ahead-Realismus (optional): Die Day-Ahead-Auktion für Tag D+1 schließt um 12:00 Uhr,
Ergebnisse liegen gegen 13:00 Uhr vor. Wer vor 13:00 Uhr plant, kennt also nur die Preise
bis Mitternacht; danach bis Ende D+1. Ohne diese Option wird perfekte Voraussicht im
Flexibilitätsfenster angenommen.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .geraete import DT_H, Geraet, Verschiebung, bester_start, lastgang, zeit_zu_slot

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


@dataclass
class TagesErgebnis:
    index: pd.DatetimeIndex | None   # None bei "typischem Tag"
    preis_ct: np.ndarray             # Bruttopreis, 2 Tage (Tag + Folgetag)
    grundlast_kw: np.ndarray         # SLP-Rest, 2 Tage
    verschiebungen: list[Verschiebung]
    geraete: list[Geraet]

    def lastgang_kw(self, optimiert: bool) -> dict[str, np.ndarray]:
        n = len(self.preis_ct)
        return {g.name: lastgang(n, g, v.start_opt if optimiert else v.start_ref)
                for g, v in zip(self.geraete, self.verschiebungen)}


def tag_konkret(preis_brutto: pd.Series, slp_kw: pd.Series, geraete: list[Geraet],
                tag: pd.Timestamp, day_ahead_realistisch: bool = False) -> TagesErgebnis:
    """Analyse für einen Kalendertag mit echten Preisen von Tag D und D+1."""
    idx = preis_brutto.index
    i0 = zeit_zu_slot(idx, tag, "00:00")
    i1 = zeit_zu_slot(idx, tag + pd.Timedelta(days=1), "00:00")
    i2 = zeit_zu_slot(idx, tag + pd.Timedelta(days=2), "00:00")
    preis = preis_brutto.to_numpy()[i0:i2]
    last = slp_kw.to_numpy()[i0:i2]
    versch = []
    for g in geraete:
        s = zeit_zu_slot(idx, tag, g.standard_start) - i0
        h = int(g.standard_start[:2]) + int(g.standard_start[3:5]) / 60
        ende = fenster_ende(s, g, i1 - i0, i2 - i0, h, day_ahead_realistisch)
        versch.append(bester_start(preis, g, s, ende))
    return TagesErgebnis(idx[i0:i2], preis, last, versch, geraete)


def tag_typisch(preis_brutto: pd.Series, slp_kw: pd.Series, geraete: list[Geraet],
                maske_tage: np.ndarray, day_ahead_realistisch: bool = False) -> TagesErgebnis:
    """Mittlerer Tag über alle Tage, für die ``maske_tage`` (je Zeitschritt) True ist.

    Preis und Last werden je Uhrzeit gemittelt (Umstelltage mit 92/100 Werten ausgelassen);
    der Folgetag wird als identischer typischer Tag angenommen.
    """
    df = pd.DataFrame({"p": preis_brutto.to_numpy(), "l": slp_kw.to_numpy(),
                       "tag": preis_brutto.index.date,
                       "slot": preis_brutto.index.hour * 4 + preis_brutto.index.minute // 15})
    df = df[maske_tage]
    n_je_tag = df.groupby("tag")["slot"].transform("size")
    df = df[n_je_tag == SLOTS_TAG]
    if df.empty:
        raise ValueError("Keine passenden Tage gefunden")
    prof = df.groupby("slot")[["p", "l"]].mean()
    preis = np.tile(prof["p"].to_numpy(), 2)
    last = np.tile(prof["l"].to_numpy(), 2)
    versch = []
    for g in geraete:
        h, m = int(g.standard_start[:2]), int(g.standard_start[3:5])
        s = h * 4 + m // 15
        ende = fenster_ende(s, g, SLOTS_TAG, 2 * SLOTS_TAG, h + m / 60, day_ahead_realistisch)
        versch.append(bester_start(preis, g, s, ende))
    return TagesErgebnis(None, preis, last, versch, geraete)


def jahr_je_tag(preis_brutto: pd.Series, geraet: Geraet, tagtyp: pd.Series,
                jahreszeit: pd.Series, day_ahead_realistisch: bool = False) -> pd.DataFrame:
    """Für jeden Tag des Jahres: Kosten bei Referenzstart und bei optimalem Start.

    Am Jahresende wird das Fenster durch das Datenende begrenzt (kein Folgejahr).
    """
    idx = preis_brutto.index
    preis = preis_brutto.to_numpy()
    tage = pd.DatetimeIndex(sorted(set(idx.normalize().tz_localize(None))))
    h = int(geraet.standard_start[:2]) + int(geraet.standard_start[3:5]) / 60
    zeilen = []
    for tag in tage:
        i0 = zeit_zu_slot(idx, tag, "00:00")
        i1 = zeit_zu_slot(idx, tag + pd.Timedelta(days=1), "00:00")
        i2 = zeit_zu_slot(idx, tag + pd.Timedelta(days=2), "00:00")
        s = zeit_zu_slot(idx, tag, geraet.standard_start)
        if s + geraet.dauer_slots > len(preis):
            continue
        ende = fenster_ende(s, geraet, i1, i2, h, day_ahead_realistisch)
        try:
            v = bester_start(preis, geraet, s, ende)
        except ValueError:
            continue                                   # fehlende Preise -> Tag auslassen
        if np.isnan(v.kosten_ref_ct):
            continue
        zeilen.append({"tag": tag, "tagtyp": tagtyp.iloc[i0], "jahreszeit": jahreszeit.iloc[i0],
                       "kosten_ref_ct": v.kosten_ref_ct, "kosten_opt_ct": v.kosten_opt_ct,
                       "verschiebung_h": (v.start_opt - v.start_ref) * DT_H,
                       "start_opt": idx[v.start_opt]})
    df = pd.DataFrame(zeilen)
    df["ersparnis_ct"] = df["kosten_ref_ct"] - df["kosten_opt_ct"]
    return df


def jahresbilanz(je_tag: pd.DataFrame, geraet: Geraet) -> dict:
    """Hochrechnung: mittlere Kosten je Zyklus x Zyklen pro Jahr (Zyklen gleichverteilt)."""
    zyklen = geraet.zyklen_pro_woche * 365 / 7
    ref = je_tag["kosten_ref_ct"].mean() / 100 * zyklen
    opt = je_tag["kosten_opt_ct"].mean() / 100 * zyklen
    return {"Gerät": geraet.name, "Zyklen/a": zyklen, "kWh/a": geraet.energie_kwh * zyklen,
            "Kosten Referenz €/a": ref, "Kosten optimiert €/a": opt,
            "Ersparnis €/a": ref - opt, "Ersparnis %": (ref - opt) / ref * 100 if ref else np.nan,
            "Ø Verschiebung h": je_tag["verschiebung_h"].mean()}
