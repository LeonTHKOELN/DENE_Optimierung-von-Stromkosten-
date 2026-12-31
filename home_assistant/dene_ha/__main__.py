"""Aufruf durch Home Assistant (``start.sh``). Gibt immer gültiges JSON aus, ``stand`` wird der Zustand des Sensors.

    python3 -m dene_ha szenario=3 haushalt=SFH28 modul3=on km=31 speicher_kwh=10 netzladen=off

Gerechnet wird nur, wenn neue Preise da sind oder sich eine Einstellung geändert hat. Zu jedem Plan werden alle Eingaben
unter ``daten/cache/home_assistant/`` abgelegt, damit er sich nachrechnen lässt.
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

from . import live
from .plan import Einstellungen, lokal, plane

ORDNER = Path(__file__).resolve().parents[2] / "daten" / "cache" / "home_assistant"


def einstellungen(argumente: list[str]) -> Einstellungen:
    """Unbekannte Werte (Home Assistant startet gerade noch) werden durch den Standard ersetzt."""
    arten = {"szenario": int, "haushalt": str, "modul3": "on".__eq__, "km": float, "speicher_kwh": float, "netzladen": "on".__eq__}
    werte = {}
    for a in argumente:
        name, _, wert = a.partition("=")
        if name in arten and wert not in ("", "u", "unknown", "unavailable"):
            werte[name] = arten[name](wert)
    return Einstellungen(**werte)


def _schreibe(datei: Path, inhalt: dict) -> None:
    datei.parent.mkdir(parents=True, exist_ok=True)
    neu = datei.with_suffix(".tmp")
    neu.write_text(json.dumps(inhalt, ensure_ascii=False), encoding="utf-8")
    neu.replace(datei)


def ausgabe(e: Einstellungen, jetzt: float, ordner: Path = ORDNER) -> dict:
    start, heute = int(jetzt // live.VH) * live.VH, lokal(jetzt).date()
    ts = list(range(start, live.tagesbeginn(heute + timedelta(days=2)), live.VH))
    datei = ordner / "plan_aktuell.json"
    alt = json.loads(datei.read_text(encoding="utf-8")) if datei.exists() else None
    gilt = alt is not None and alt["plan"]["ende_unix"] > jetzt

    def zeige(p: dict, hinweis: str = "") -> dict:
        return {"stand": "Plan aktiv", "berechnet": p["berechnet"], "hinweis": hinweis, **p["plan"]}
    gleich = alt is not None and alt["eingaben"]["einstellungen"] == asdict(e)
    if gilt and gleich and alt["plan"]["ende_unix"] == ts[-1] + live.VH:
        return zeige(alt)
    preis = live.boersenpreis(heute, ordner)
    if any(t not in preis for t in ts):
        if gilt:
            return zeige(alt, "" if gleich else "Neue Einstellungen gelten, sobald die Preise für morgen da sind (ca. 13 Uhr).")
        return {"stand": "Wartet auf Preise", "hinweis": "Die Börsenpreise für morgen kommen gegen 13 Uhr."}
    sonne = live.einstrahlung(ordner)
    if any(t not in sonne for t in ts):
        return {"stand": "Wartet auf Wetter", "hinweis": "Die Wettervorhersage reicht noch nicht bis morgen 24 Uhr."}
    kwh = 0.0                                   # erster Plan: Speicher leer, danach läuft der virtuelle Speicher weiter
    if alt is not None:
        reihen = alt["plan"]["reihen"]
        kwh = reihen["speicher_optimiert"][reihen["zeit"].index(start) if start in reihen["zeit"] else -1]
    eingaben = {"einstellungen": asdict(e), "start_kwh": kwh, "zeit": ts,
                "boerse_ct": [preis[t] for t in ts], "gti_w_m2": [sonne[t] for t in ts]}
    neu = {"berechnet": f"{lokal(jetzt):%d.%m. %H:%M}", "eingaben": eingaben,
           "plan": plane(ts, eingaben["boerse_ct"], eingaben["gti_w_m2"], e, kwh)}
    _schreibe(datei, neu)
    _schreibe(ordner / f"plan_{lokal(jetzt):%Y-%m-%d_%H%M%S}.json", neu)
    return zeige(neu)


if __name__ == "__main__":
    try:
        ergebnis = ausgabe(einstellungen(sys.argv[1:]), time.time())
    except Exception as fehler:                 # Home Assistant braucht auch im Fehlerfall gültiges JSON
        ergebnis = {"stand": "Fehler", "hinweis": f"{type(fehler).__name__}: {fehler}"[:500]}
    print(json.dumps(ergebnis, ensure_ascii=False, separators=(",", ":")))
