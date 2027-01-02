"""Wärmepumpe: normaler Thermostat gegen optimierten Betrieb, mit dem Modell aus ``dene_shift.waermepumpe``.

Beide starten jetzt mit derselben Raumtemperatur und demselben Warmwasserspeicher. Der Thermostat hält 20,5 °C und achtet nicht auf
den Preis. Optimiert darf die Raumtemperatur im Komfortband frei laufen.

    Kosten = Kosten des Haushalts mit Wärmepumpe - ohne Wärmepumpe - Wert der am Ende zusätzlich gespeicherten Wärme

Vereinfachungen
    - Die Wärmepumpe ist virtuell, Raumtemperatur und Warmwasser sind gerechnet. Sie folgen dem jeweils letzten Plan, beim ersten Mal
      starten sie mit 20,5 °C und halb vollem Speicher.
    - Ohne Batteriespeicher wird sie nach den Geräten geplant: PV-Überschuss bekommt zuerst das E-Auto und die Geräte.
      Mit Batteriespeicher plant ``speicher.py`` alles gemeinsam.
    - Mindestleistung und 30 min Mindestlaufzeit gelten nur in den nächsten 8 Stunden genau, danach vereinfacht. Jede
      Viertelstunde wird neu geplant. Genauigkeit: 5 ct zum Optimum wie in der Streamlit-App.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pulp

from dene_shift import optimierung
from dene_shift.geraete import DT_H
from dene_shift.waermepumpe import Auftrag, Betrieb, Waermepumpe, Zustand, thermostat, umgebung, waermewert_ct

from .loeser import highs

GENAU = 32                                      # Viertelstunden mit allen Betriebsregeln


def _schreibe(datei: Path, inhalt: dict) -> None:
    neu = datei.with_suffix(f".{os.getpid()}.tmp")
    neu.write_text(json.dumps(inhalt), encoding="utf-8")
    neu.replace(datei)


def zustand(g: dict, ordner: Path) -> Zustand:
    """Raumtemperatur, Warmwasser und Betrieb, die der letzte Plan für jetzt vorsieht. Ohne gültigen Plan der Startwert."""
    datei, jetzt = ordner / "waermepumpe.json", g["zeit"][0]
    alt = json.loads(datei.read_text(encoding="utf-8")) if datei.exists() else None
    if alt is None or jetzt not in alt["zeit"]:
        return Zustand()
    k = alt["zeit"].index(jetzt)
    lief = [*alt["lief"], *alt["an"]][k:k + 2]
    return Zustand(alt["raum"][k], alt["wasser"][k], tuple(lief))


def auftrag(g: dict, ordner: Path, t_min: float, t_max: float) -> Auftrag:
    if g["aussen"] is None:
        raise RuntimeError("keine Außentemperatur verfügbar")
    index = pd.to_datetime(g["zeit"], unit="s", utc=True).tz_convert("Europe/Berlin")
    u = umgebung(index, np.array(g["aussen"]), np.array(g["strahlung"], dtype=float))
    n = len(index)
    return Auftrag(Waermepumpe(t_min, t_max), u, zustand(g, ordner), n, min(GENAU, n))


def referenz(a: Auftrag) -> Betrieb:
    return thermostat(a.u, a.wp.soll, a.start)


def waerme_ct(a: Auftrag, b: Betrieb, preis: np.ndarray) -> float:
    """Wert der Wärme, die am Ende mehr in Haus und Warmwasserspeicher ist als jetzt (wie ``tageskosten.waermeaenderung_ct``)."""
    je_grad, je_kwh = waermewert_ct(a.u, a.wp.soll, preis, np.ones(len(preis), dtype=bool))
    raum = np.minimum(b.raum_c[[0, -1]], a.wp.t_max)
    return float(je_grad * (raum[1] - raum[0]) + je_kwh * (b.wasser_kwh[-1] - b.wasser_kwh[0]))


def merke(g: dict, ordner: Path, a: Auftrag, b: Betrieb) -> None:
    """Hält den Plan fest, damit der nächste dort weitermacht."""
    _schreibe(ordner / "waermepumpe.json", {"zeit": g["zeit"], "lief": [int(x) for x in a.start.lief],
                                            "an": [int(x > 0.5) for x in b.an[:len(g["zeit"])]],
                                            "raum": b.raum_c.tolist(), "wasser": b.wasser_kwh.tolist()})


def ergebnis(g: dict, a: Auftrag, b: Betrieb, ref: Betrieb) -> dict:
    """Werte für das Dashboard, ohne Kosten."""
    n = len(g["zeit"])

    def reihe(x, stellen: int = 2) -> list[float]:
        return [round(float(v), stellen) for v in x[:n]]
    return {"heizen": reihe(b.strom_kw - b.ww_kw), "warmwasser": reihe(b.ww_kw), "thermostat": reihe(ref.strom_kw),
            "raum": reihe(b.raum_c), "raum_thermostat": reihe(ref.raum_c),
            "kwh": round(float(b.strom_kw.sum()) * DT_H, 1), "kwh_thermostat": round(float(ref.strom_kw.sum()) * DT_H, 1),
            "kwh_heizstab": round(float(b.stab_kw.sum()) * DT_H, 1),
            "raum_min": round(float(b.raum_c[1:].min()), 1), "raum_max": round(float(b.raum_c[1:].max()), 1),
            "aussen_min": round(min(g["aussen"])), "aussen_max": round(max(g["aussen"]))}


def plane(g: dict, last_kw: np.ndarray, modul3: bool, mit_pv: bool, a: Auftrag) -> tuple[Betrieb, dict]:
    """Wärmepumpe ohne Batteriespeicher. ``last_kw``: Grundlast, E-Auto und Geräte zu ihrer besten Zeit."""
    preis, verguetung = np.array(g["preis"]["on" if modul3 else "off"]), np.array(g["verguetung"])
    n = len(preis)
    pv = np.array(g["pv"]) if mit_pv and g["pv"] is not None else np.zeros(n)
    with highs():
        erg = optimierung.optimiere(preis, [], [], last_kw, pv_kw=pv, verguetung_ct=verguetung, n_plan=n, waermepumpe=a)
    if erg.status != "Optimal" or erg.waermepumpe is None:
        raise RuntimeError(f"kein optimaler Plan ({erg.status})")

    def kosten(b: Betrieb) -> float:
        def strom(last) -> float:
            saldo = last - pv
            return float((np.maximum(saldo, 0) * preis - np.maximum(-saldo, 0) * verguetung).sum()) * DT_H
        return (strom(last_kw + b.strom_kw) - strom(last_kw) - waerme_ct(a, b, preis)) / 100
    ref, b = referenz(a), erg.waermepumpe
    plan_eur, normal_eur = round(kosten(b), 2), round(kosten(ref), 2)
    return b, ergebnis(g, a, b, ref) | {"plan_eur": plan_eur, "normal_eur": normal_eur, "ersparnis_eur": round(normal_eur - plan_eur, 2)}


def allein(g: dict, last_kw: list[float], ordner: Path, schluessel: list, modul3: bool, mit_pv: bool, t_min: float, t_max: float) -> dict:
    """Wie ``plane``, rechnet je Viertelstunde und Einstellung aber nur einmal."""
    datei = ordner / "waermepumpe_ergebnis.json"
    schluessel = json.loads(json.dumps([g["version"], g["erstellt"], *schluessel]))
    alt = json.loads(datei.read_text(encoding="utf-8")) if datei.exists() else None
    if alt is not None and alt["schluessel"] == schluessel:
        return alt["ergebnis"]
    a = auftrag(g, ordner, t_min, t_max)
    b, erg = plane(g, np.array(last_kw), modul3, mit_pv, a)
    merke(g, ordner, a, b)
    _schreibe(datei, {"schluessel": schluessel, "ergebnis": erg})
    return erg
