"""Vorbereitung mit dem Modell ``dene_shift``: alles, was nicht von den Einstellungen abhängt.

Das Laden von pandas dauert deutlich länger als die Rechnung. Deshalb läuft dieses Modul nur einmal je Viertelstunde, sein
Ergebnis liegt in ``grundlage.json``. Geänderte Einstellungen rechnet ``plan.py`` damit sofort.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from dene_shift import geraete, haushalt, pv, slp
from dene_shift.geraete import DT_H
from dene_shift.tarif import STROMSTEUER_2027, Tarif, endkundenpreis

from .live import VH, ZONE
from .plan import lokal


def standardprofil(ts: list[int]) -> np.ndarray:
    """BDEW-Standardlastprofil H25 in kW je Viertelstunde, passend zu Monat und Tagestyp (Werktag, Samstag,
    Sonn- und Feiertag), skaliert auf den Jahresverbrauch aus der Streamlit-App (3.099 kWh)."""
    jahre = [slp.jahresprofil(j, haushalt.VERBRAUCH_KWH)["kw"] for j in sorted({lokal(t).year for t in ts})]
    return pd.concat(jahre).reindex(pd.to_datetime(ts, unit="s", utc=True).tz_convert(str(ZONE))).to_numpy()


def strompreis(ts: list[int], boerse_ct: list[float], modul3: bool = True) -> np.ndarray:
    """Endpreis in ct/kWh brutto, mit variablem Netzentgelt (§ 14a Modul 3) oder festem. Ab 2027 gilt die gesenkte Stromsteuer."""
    boerse = pd.Series(boerse_ct, index=pd.to_datetime(ts, unit="s", utc=True).tz_convert(str(ZONE)), dtype=float)
    alt = endkundenpreis(boerse, Tarif(), modul3)["brutto"].to_numpy()
    neu = endkundenpreis(boerse, Tarif(stromsteuer=STROMSTEUER_2027), modul3)["brutto"].to_numpy()
    return np.where(boerse.index.year == 2027, neu, alt)


def pv_leistung(gti: list[float]) -> np.ndarray:
    """PV-Leistung in kW aus der Einstrahlung auf die Modulfläche (W/m²), wie in ``dene_shift.pv``."""
    return np.minimum(pv.ANLAGE_KWP * np.asarray(gti, float) / 1000 * pv.WIRKUNGSGRAD, pv.WECHSELRICHTER_KW)


def sonne(gti: dict[int, float], jetzt: int) -> dict:
    """Vorhersage ab jetzt bis morgen 24 Uhr und Tagesertrag für heute und morgen."""
    heute = lokal(jetzt).date()
    tage = {"heute": heute, "morgen": heute + timedelta(days=1)}
    zeit = [t for t in sorted(gti) if t >= jetzt and lokal(t).date() <= tage["morgen"]]
    ertrag = {name: round(float(pv_leistung([g for t, g in gti.items() if lokal(t).date() == tag]).sum()) * DT_H, 1)
              for name, tag in tage.items()}
    return {"zeit": zeit, "w_m2": [round(gti[t]) for t in zeit],
            "kw": [round(float(p), 2) for p in pv_leistung([gti[t] for t in zeit])], "ertrag_kwh": ertrag}


def bisher(gti: dict[int, float], jetzt: int) -> dict:
    """PV-Leistung und Haushaltslast heute von Mitternacht bis jetzt, für den Ladestand beim ersten Einschalten des Speichers."""
    ts = [t for t in sorted(gti) if t < jetzt and lokal(t).date() == lokal(jetzt).date()]
    return {"pv": pv_leistung([gti[t] for t in ts]).tolist(), "last": standardprofil(ts).tolist() if ts else []}


def grundlage(ts: list[int], boerse_ct: list[float], gti: dict[int, float] | None, aussen: dict[int, float] | None = None) -> dict:
    """Preise mit variablem („on“) und festem („off“) Netzentgelt, PV-Leistung, Haushaltslast, Wetter und Geräteprofile."""
    if len(ts) != len(boerse_ct) or any(b - a != VH for a, b in zip(ts, ts[1:])):
        raise ValueError("Die Börsenpreise haben Lücken")
    pv_da = gti is not None and all(t in gti for t in ts)
    aussen_da = pv_da and aussen is not None and all(t in aussen for t in ts)
    return {
        "zeit": ts,
        "preis": {name: strompreis(ts, boerse_ct, modul3).tolist() for name, modul3 in (("on", True), ("off", False))},
        "verguetung": pv.einspeiseverguetung(pd.Series(boerse_ct, dtype=float)).tolist(),
        "pv": pv_leistung([gti[t] for t in ts]).tolist() if pv_da else None,
        "strahlung": [gti[t] for t in ts] if pv_da else None,
        "aussen": [round(aussen[t], 2) for t in ts] if aussen_da else None,
        "last": standardprofil(ts).tolist(),
        # Anteil der einzeln gerechneten Geräte am Haushaltsverbrauch, wird wie in der App herausgerechnet
        "anteil": {n: haushalt.geraete_kwh([n]) / haushalt.VERBRAUCH_KWH for n in ("Waschtrockner", "Spülmaschine")},
        "sonne": sonne(gti, ts[0]) if gti else None,
        "bisher": bisher(gti, ts[0]) if gti else None,
        "profile": {n: list(geraete.STANDARD_GERAETE[n].profil_kw) for n in ("Waschtrockner", "Spülmaschine")},
        "eauto_pmin_kw": geraete.EAUTO_PMIN_3P_KW,
        "eauto": {"kw": geraete.EAUTO_WALLBOX_KW, "kwh_100km": geraete.EAUTO_VERBRAUCH_KWH_100KM},
    }
