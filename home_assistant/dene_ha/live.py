"""Live-Daten: Börsenpreis (Energy-Charts) und Wettervorhersage (Open-Meteo, Modell DWD ICON).

Beide Reihen kommen als {Unix-Zeit des Viertelstundenbeginns: Wert}. Antworten werden 10 Minuten zwischengespeichert,
bei einer Störung gilt der letzte Stand weiter.

    Börsenpreis   https://api.energy-charts.info   Gebotszone DE-LU, EUR/MWh, hier umgerechnet in ct/kWh
    Wetter        https://open-meteo.com           W/m² auf die Modulfläche und Außentemperatur, CC BY 4.0
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Berlin")
VH = 900                                        # Viertelstunde in Sekunden
CACHE_S = 600
PAUSE_S = 3                                     # vor dem zweiten Versuch beim Börsenpreis
STANDORT = {"latitude": 52.08, "longitude": 9.39}     # Hameln, Standort von SFH28 (Daten-Logbuch, Wetter_Hameln_2026)
MODUL = {"tilt": 35, "azimuth": 0}                   # 35° Süd wie im PV-Modell (Daten-Logbuch, PV_Anlage_SFH28)


def tagesbeginn(tag: date) -> int:
    return int(datetime(tag.year, tag.month, tag.day, tzinfo=ZONE).timestamp())


def _json(url: str, params: dict) -> dict:
    import urllib.parse
    import urllib.request

    anfrage = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", headers={"User-Agent": "DENE TH Koeln"})
    with urllib.request.urlopen(anfrage, timeout=30) as antwort:
        return json.loads(antwort.read().decode("utf-8"))


def _abruf(name: str, url: str, params: dict, ordner: Path) -> dict:
    datei = ordner / f"{name}.json"
    alt = json.loads(datei.read_text(encoding="utf-8")) if datei.exists() else None
    if alt is not None and alt["params"] != params:
        alt = None
    if alt is not None and time.time() - datei.stat().st_mtime < CACHE_S:
        return alt["daten"]
    try:
        daten = _json(url, params)
    except OSError:                             # Internet oder Dienst gestört: letzter Stand von heute gilt weiter
        if alt is None:
            raise
        return alt["daten"]
    ordner.mkdir(parents=True, exist_ok=True)
    datei.write_text(json.dumps({"params": params, "daten": daten}), encoding="utf-8")
    return daten


def boersenpreis(heute: date, ordner: Path) -> dict[int, float]:
    """Day-Ahead-Preis in ct/kWh für heute und, sobald veröffentlicht (ca. 13 Uhr), morgen."""
    def lies(d: dict) -> dict[int, float]:
        return {int(t): p / 10 for t, p in zip(d["unix_seconds"], d["price"]) if p is not None}

    for versuch in range(2):                    # Energy-Charts ist manchmal kurz überlastet (504)
        try:
            return lies(_abruf("preis", "https://api.energy-charts.info/price",
                               {"bzn": "DE-LU", "start": heute.isoformat(), "end": (heute + timedelta(days=1)).isoformat()}, ordner))
        except OSError as fehler:
            grund = fehler
            if not versuch:
                time.sleep(PAUSE_S)
    # Gestern abgerufene Preise reichen bis heute 24 Uhr, wenn sie nach 13 Uhr geholt wurden
    datei = ordner / "preis.json"
    alt = lies(json.loads(datei.read_text(encoding="utf-8"))["daten"]) if datei.exists() else {}
    if max(alt, default=0) < max(time.time() // VH * VH, tagesbeginn(heute)):
        raise grund
    return alt


def _wetter(ordner: Path) -> dict:
    return _abruf("wetter", "https://api.open-meteo.com/v1/dwd-icon",
               {**STANDORT, **MODUL, "minutely_15": "global_tilted_irradiance", "hourly": "temperature_2m", "past_days": 0, "forecast_days": 3,
                "timeformat": "unixtime", "timezone": "Europe/Berlin"}, ordner)


def einstrahlung(ordner: Path) -> dict[int, float]:
    """W/m² auf die Modulfläche, heute und morgen. Open-Meteo stempelt das Ende des Intervalls, hier gilt der Beginn."""
    d = _wetter(ordner)["minutely_15"]
    return {int(t) - VH: float(g) for t, g in zip(d["time"], d["global_tilted_irradiance"]) if g is not None}


def aussentemperatur(ordner: Path) -> dict[int, float]:
    """°C in 2 m Höhe. Open-Meteo liefert Stundenwerte, dazwischen wird linear gerechnet."""
    d = _wetter(ordner)["hourly"]
    werte = sorted((int(t), float(x)) for t, x in zip(d["time"], d["temperature_2m"]) if x is not None)
    return {t: a + (b - a) * (t - t0) / (t1 - t0) for (t0, a), (t1, b) in zip(werte, werte[1:]) for t in range(t0, t1, VH)}
