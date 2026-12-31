"""Aufruf durch Home Assistant (``start.sh``). Gibt immer gültiges JSON aus, ``stand`` wird der Zustand des Sensors.

    python3 -m dene_ha km=31 pv=on modul3=on eauto=07:00 eauto_tag=Morgen waschtrockner=20:00 aus=eauto,spuelmaschine

``aus`` nennt abgewählte Verbraucher, sie werden nicht gerechnet.
"""
from __future__ import annotations

import json
import sys
import time as uhr
from datetime import time
from pathlib import Path

from . import live
from .plan import lokal, sonne, vergleiche

ORDNER = Path(__file__).resolve().parents[2] / "daten" / "cache" / "home_assistant"
STANDARD = {"km": "31", "pv": "on", "modul3": "on", "eauto": "07:00", "waschtrockner": "20:00", "spuelmaschine": "07:00",
            "eauto_tag": "Morgen", "waschtrockner_tag": "Morgen", "spuelmaschine_tag": "Morgen", "aus": ""}
NAMEN = {"eauto": "E-Auto", "waschtrockner": "Waschtrockner", "spuelmaschine": "Spülmaschine"}


def einstellungen(argumente: list[str]) -> tuple[float, bool, dict[str, tuple[int, time]], bool]:
    """(km, mit PV, fertig bis je Verbraucher, variables Netzentgelt). Fehlende Werte (Home Assistant startet noch) ersetzt der Standard."""
    w = dict(STANDARD)
    for a in argumente:
        name, _, wert = a.partition("=")
        if name in w and wert not in ("", "unknown", "unavailable"):
            w[name] = wert
    return float(w["km"]), w["pv"] == "on", {
        name: (int(w[f"{k}_tag"] == "Morgen"), time.fromisoformat(w[k])) for k, name in NAMEN.items() if k not in w["aus"].split(",")}, w["modul3"] == "on"


def ausgabe(argumente: list[str], jetzt: float, ordner: Path = ORDNER) -> dict:
    km, mit_pv, fertig, modul3 = einstellungen(argumente)
    start = int(jetzt // live.VH) * live.VH
    preis = live.boersenpreis(lokal(jetzt).date(), ordner)
    ts = [start]
    while ts[-1] in preis:
        ts.append(ts[-1] + live.VH)
    ts.pop()                                    # erste Viertelstunde ohne Preis
    if not ts:
        return {"stand": "Keine Börsenpreise", "hinweis": "Energy-Charts liefert gerade keinen Preis für jetzt."}
    gti, hinweis, wetter = None, "", None
    try:
        werte = live.einstrahlung(ordner)
        wetter = sonne(werte, start)
        if mit_pv:
            gti = [werte[t] for t in ts]
    except (OSError, KeyError):
        hinweis = "Wettervorhersage nicht verfügbar" + (", gerechnet ohne PV." if mit_pv else ".")
    return {"stand": "OK", "hinweis": hinweis, "berechnet": f"{lokal(jetzt):%H:%M}", "sonne": wetter,
            **vergleiche(ts, [preis[t] for t in ts], gti, km, fertig, modul3)}


if __name__ == "__main__":
    try:
        ergebnis = ausgabe(sys.argv[1:], uhr.time())
    except Exception as fehler:                 # Home Assistant braucht auch im Fehlerfall gültiges JSON
        ergebnis = {"stand": "Fehler", "hinweis": f"{type(fehler).__name__}: {fehler}"[:500]}
    print(json.dumps(ergebnis, ensure_ascii=False, separators=(",", ":")))
