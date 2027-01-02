"""Aufruf durch Home Assistant (``start.sh``). Gibt immer gültiges JSON aus, ``stand`` wird der Zustand des Sensors.

    python3 -m dene_ha km=31 pv=on modul3=on eauto=07:00 eauto_tag=Morgen waschtrockner=20:00 aus=eauto,spuelmaschine

``aus`` nennt abgewählte Verbraucher, sie werden nicht gerechnet.
"""
from __future__ import annotations

import json
import os
import sys
import time as uhr
from datetime import time
from pathlib import Path

from . import live
from .plan import deckung, lastgaenge, lokal, restlast, vergleiche

VERSION = 7                                     # bei neuem Inhalt von grundlage.json erhöhen
ORDNER = Path(__file__).resolve().parents[2] / "daten" / "cache" / "home_assistant"
STANDARD = {"km": "31", "pv": "on", "modul3": "on", "eauto": "07:00", "waschtrockner": "20:00", "spuelmaschine": "07:00",
            "speicher": "off", "speicher_kwh": "10", "netzladen": "off", "teilen": "on", "waermepumpe": "off", "wp_min": "19", "wp_max": "22", "eauto_tag": "Morgen", "waschtrockner_tag": "Morgen", "spuelmaschine_tag": "Morgen", "aus": ""}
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


def speicher_einstellungen(argumente: list[str]) -> tuple[bool, float, bool]:
    """(Speicher an, Kapazität in kWh, Laden aus dem Netz erlaubt)."""
    w = STANDARD | {k: v for k, _, v in (a.partition("=") for a in argumente) if v not in ("", "unknown", "unavailable")}
    return w["speicher"] == "on", float(w["speicher_kwh"]), w["netzladen"] == "on"


def eauto_teilen(argumente: list[str]) -> bool:
    return "teilen=off" not in argumente


def waermepumpe_einstellungen(argumente: list[str]) -> tuple[float, float] | None:
    """Komfortband in °C, ``None`` ohne Wärmepumpe."""
    w = STANDARD | {k: v for k, _, v in (a.partition("=") for a in argumente) if v not in ("", "unknown", "unavailable")}
    return (float(w["wp_min"]), float(w["wp_max"])) if w["waermepumpe"] == "on" else None


def _grundlage(start: int, jetzt: float, ordner: Path) -> dict | None:
    """Vorbereitete Daten der laufenden Viertelstunde, bei Bedarf neu gerechnet. ``None`` ohne Börsenpreis für jetzt."""
    datei = ordner / "grundlage.json"
    if datei.exists():
        g = json.loads(datei.read_text(encoding="utf-8"))
        # Ohne Wetterdaten nach 5 Minuten erneut versuchen
        if g.get("version") == VERSION and g["zeit"][0] == start and (g["sonne"] is not None or jetzt - g["erstellt"] < 300):
            return g
    from .modell import grundlage               # erst hier: pandas zu laden dauert am längsten
    preis, ts = live.boersenpreis(lokal(jetzt).date(), ordner), [start]
    while ts[-1] in preis:
        ts.append(ts[-1] + live.VH)
    ts.pop()                                    # erste Viertelstunde ohne Preis
    if not ts:
        return None
    try:
        gti = live.einstrahlung(ordner)
    except (OSError, KeyError):
        gti = None
    try:
        aussen = live.aussentemperatur(ordner) if gti is not None else None
    except (OSError, KeyError):
        aussen = None
    g = {"version": VERSION, "erstellt": jetzt, **grundlage(ts, [preis[t] for t in ts], gti, aussen)}
    ordner.mkdir(parents=True, exist_ok=True)
    neu = datei.with_suffix(f".{os.getpid()}.tmp")
    neu.write_text(json.dumps(g), encoding="utf-8")
    neu.replace(datei)
    return g


def ausgabe(argumente: list[str], jetzt: float, ordner: Path = ORDNER) -> dict:
    km, mit_pv, fertig, modul3 = einstellungen(argumente)
    try:
        g = _grundlage(int(jetzt // live.VH) * live.VH, jetzt, ordner)
    except OSError as fehler:                   # Wetterfehler sind schon abgefangen, hier fehlt der Preis
        return {"stand": "Energy-Charts antwortet nicht",
                "hinweis": f"Ohne Börsenpreis kann nicht geplant werden. Neuer Versuch alle 5 Minuten. ({fehler})"[:500]}
    if g is None:
        return {"stand": "Keine Börsenpreise", "hinweis": "Energy-Charts liefert gerade keinen Preis für jetzt."}
    hinweis = ""
    if g["pv"] is None:
        hinweis = "Wettervorhersage nicht verfügbar" + (", gerechnet ohne PV." if mit_pv else ".")
    teilen = eauto_teilen(argumente)
    erg, speicher = vergleiche(g, km, fertig, modul3, mit_pv, teilen), None
    band, waerme = waermepumpe_einstellungen(argumente), None
    an, kwh, netzladen = speicher_einstellungen(argumente)
    if an:
        try:
            from .speicher import mit_speicher  # erst hier: lädt pandas und den Löser
            erg["verbraucher"], speicher, waerme = mit_speicher(
                g, erg["verbraucher"], ordner, sorted(argumente), kwh, band, km=km, modul3=modul3, mit_pv=mit_pv, netzladen=netzladen, teilen=teilen)
        except Exception as fehler:             # dann wenigstens die Zeiten ohne Speicher zeigen
            hinweis = f"{hinweis} Speicher nicht gerechnet: {type(fehler).__name__}: {fehler}"[:400].strip()
    last = lastgaenge(g, erg["verbraucher"])
    if band is not None and speicher is None:
        try:
            from .heizung import allein
            haus = [sum(x) for x in zip(restlast(g, fertig), *last.values())]
            waerme = allein(g, haus, ordner, sorted(argumente), modul3, mit_pv, *band)
        except Exception as fehler:             # dann wenigstens alles andere zeigen
            hinweis = f"{hinweis} Wärmepumpe nicht gerechnet: {type(fehler).__name__}: {fehler}"[:400].strip()
    if waerme is not None:
        last["Wärmepumpe"] = [round(a + b, 2) for a, b in zip(waerme["heizen"], waerme["warmwasser"])]
    return {"stand": "OK", "hinweis": hinweis, "berechnet": f"{lokal(jetzt):%H:%M}", "sonne": g["sonne"],
            "deckung": deckung(g, fertig, mit_pv, speicher and speicher["entlaedt"]),
            "last": last, "speicher": speicher, "waermepumpe": waerme, **erg}


if __name__ == "__main__":
    try:
        ergebnis = ausgabe(sys.argv[1:], uhr.time())
    except Exception as fehler:                 # Home Assistant braucht auch im Fehlerfall gültiges JSON
        ergebnis = {"stand": "Fehler", "hinweis": f"{type(fehler).__name__}: {fehler}"[:500]}
    print(json.dumps(ergebnis, ensure_ascii=False, separators=(",", ":")))
