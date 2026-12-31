"""Aufruf durch Home Assistant (``start.sh``). Gibt immer gültiges JSON aus, ``stand`` wird der Zustand des Sensors.

    python3 -m dene_ha km=31 pv=on eauto=07:00 waschtrockner=20:00 spuelmaschine=07:00
"""
from __future__ import annotations

import json
import sys
import time as uhr
from datetime import time
from pathlib import Path

from . import live
from .plan import lokal, vergleiche

ORDNER = Path(__file__).resolve().parents[2] / "daten" / "cache" / "home_assistant"
STANDARD = {"km": "31", "pv": "on", "eauto": "07:00", "waschtrockner": "20:00", "spuelmaschine": "07:00"}


def einstellungen(argumente: list[str]) -> tuple[float, bool, dict[str, time]]:
    """(km, mit PV, fertig bis je Verbraucher). Fehlende Werte (Home Assistant startet noch) ersetzt der Standard."""
    w = dict(STANDARD)
    for a in argumente:
        name, _, wert = a.partition("=")
        if name in w and wert not in ("", "unknown", "unavailable"):
            w[name] = wert
    return float(w["km"]), w["pv"] == "on", {"E-Auto": time.fromisoformat(w["eauto"]), "Waschtrockner": time.fromisoformat(w["waschtrockner"]),
                                             "Spülmaschine": time.fromisoformat(w["spuelmaschine"])}


def ausgabe(argumente: list[str], jetzt: float, ordner: Path = ORDNER) -> dict:
    km, mit_pv, fertig = einstellungen(argumente)
    start = int(jetzt // live.VH) * live.VH
    preis = live.boersenpreis(lokal(jetzt).date(), ordner)
    ts = [start]
    while ts[-1] in preis:
        ts.append(ts[-1] + live.VH)
    ts.pop()                                    # erste Viertelstunde ohne Preis
    if not ts:
        return {"stand": "Keine Börsenpreise", "hinweis": "Energy-Charts liefert gerade keinen Preis für jetzt."}
    gti, hinweis = None, ""
    if mit_pv:
        try:
            sonne = live.einstrahlung(ordner)
            gti = [sonne[t] for t in ts]
        except (OSError, KeyError):
            hinweis = "Wettervorhersage nicht verfügbar, gerechnet ohne PV."
    return {"stand": "OK", "hinweis": hinweis, "berechnet": f"{lokal(jetzt):%H:%M}",
            **vergleiche(ts, [preis[t] for t in ts], gti, km, fertig)}


if __name__ == "__main__":
    try:
        ergebnis = ausgabe(sys.argv[1:], uhr.time())
    except Exception as fehler:                 # Home Assistant braucht auch im Fehlerfall gültiges JSON
        ergebnis = {"stand": "Fehler", "hinweis": f"{type(fehler).__name__}: {fehler}"[:500]}
    print(json.dumps(ergebnis, ensure_ascii=False, separators=(",", ":")))
