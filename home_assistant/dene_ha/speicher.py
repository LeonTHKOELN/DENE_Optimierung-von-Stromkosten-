"""Gemeinsame Planung aller Verbraucher mit Batteriespeicher (MILP aus ``dene_shift.optimierung``, wie in der Streamlit-App).

Mit Speicher hängen die Verbraucher voneinander ab, deshalb gibt es nur Gesamtkosten: „alle jetzt starten“ gegen „Plan“.
In beiden Fällen ist der Speicher dabei. Beim Vergleich „jetzt“ lädt er jeden PV-Überschuss und entlädt bei Bedarf sofort.

Vereinfachungen
    - Der Speicher ist virtuell. Sein Ladestand folgt dem jeweils letzten Plan, beim allerersten Plan wird er
      ab Mitternacht nachgerechnet (``ladestand_heute``).
    - Strom, der am Ende im Speicher bleibt, wird mit dem mittleren Strompreis gutgeschrieben (wie im Modell).
    - Die Geräte laufen ohne Pause. Das E-Auto lädt aufgeteilt mit 4,14 bis 11 kW wie in der Streamlit-App oder am Stück (``teilen``), „jetzt“ am Stück mit 11 kW.
    - Mit Wärmepumpe (``heizung.py``) plant das Modell sie gemeinsam mit allem anderen. „Jetzt“ heißt dort: normaler Thermostat.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from dene_shift import optimierung
from dene_shift.speicher import C_RATE, Speicher, eigenverbrauch
from dene_shift.geraete import DT_H, Geraet, lastgang

from .live import VH
from .loeser import highs
from .plan import eauto_profil, ladeplan, restlast, zeitraum

VERSION = 5                                     # bei neuem Inhalt von speicher.json erhöhen


def plane(g: dict, verbraucher: list[dict], km: float, modul3: bool, mit_pv: bool,
          kwh: float, netzladen: bool, start_kwh: float, wp=None, teilen: bool = True) -> tuple[list[dict], dict, tuple | None]:
    """(Verbraucher mit neuen Zeiten, Ergebnis des Speichers). ``verbraucher`` kommt aus ``plan.vergleiche``.

    ``wp``: Auftrag aus ``heizung.auftrag``. Dann ist der dritte Wert (Betrieb optimiert, Betrieb mit Thermostat).
    """
    ts, n = g["zeit"], len(g["zeit"])
    preis = np.array(g["preis"]["on" if modul3 else "off"])
    pv = np.array(g["pv"]) if mit_pv and g["pv"] is not None else np.zeros(n)
    verguetung = np.array(g["verguetung"])
    grund = np.array(restlast(g, [v["name"] for v in verbraucher]))
    aktiv = [v for v in verbraucher if "start" in v]
    geraete = [Geraet(v["name"], tuple(eauto_profil(km, **g["eauto"]) if v["name"] == "E-Auto" else g["profile"][v["name"]]), 1)
               for v in aktiv]
    fenster = [optimierung.Fenster(0, (v["spaetestens"] - ts[0]) // VH) for v in aktiv]
    sp = Speicher(kwh, kwh * C_RATE, netzladen=netzladen)
    start_kwh = sp.begrenze(start_kwh)

    with highs():
        erg = optimierung.optimiere(preis, geraete, fenster, grund, pv_kw=pv, verguetung_ct=verguetung, speicher=sp,
                                    n_plan=n, start_kwh=start_kwh,
                                    eauto_flexibel=teilen, eauto_pmin_kw=g["eauto_pmin_kw"], waermepumpe=wp)
    if erg.status != "Optimal":
        raise RuntimeError(f"kein optimaler Plan ({erg.status})")

    wert = max(float(preis.mean()), 0.0) * sp.eta
    heizt = heizt_jetzt = None
    if wp is not None:
        from .heizung import referenz, waerme_ct
        heizt, heizt_jetzt = erg.waermepumpe, referenz(wp)

    def strom(b) -> np.ndarray:
        return np.zeros(n) if b is None else b.strom_kw

    def kosten(last, plan, pv_kw, b) -> float:
        saldo = grund + strom(b) + sum(last, np.zeros(n)) + plan.laden_kw - plan.entladen_kw - pv_kw
        netz = float((np.maximum(saldo, 0) * preis - np.maximum(-saldo, 0) * verguetung).sum()) * DT_H
        return round((netz - float(plan.ladestand_kwh[n] - plan.ladestand_kwh[0]) * wert - (waerme_ct(wp, b, preis) if b is not None else 0)) / 100, 2)
    last_jetzt = [lastgang(n, x, 0) for x in geraete]
    sp_jetzt = eigenverbrauch(sp, grund + strom(heizt_jetzt) + sum(last_jetzt, np.zeros(n)), pv, n, start_kwh)
    jetzt_eur, plan_eur = kosten(last_jetzt, sp_jetzt, pv, heizt_jetzt), kosten(erg.last_kw.values(), erg.speicher, erg.pv_kw, heizt)
    starts = {x.name: int(np.flatnonzero(erg.last_kw[x.name] > 1e-6)[0]) for x in geraete}
    eauto_kw, sofort = erg.last_kw.get("E-Auto"), False
    plan, last, erzeugung = erg.speicher, sum(erg.last_kw.values(), np.zeros(n)), erg.pv_kw
    if plan_eur >= jetzt_eur:                   # die PV-Regel des Modells kann in Einzelfällen teurer sein: dann jetzt starten
        starts, plan_eur, sofort = dict.fromkeys(starts, 0), jetzt_eur, True
        eauto_kw = next((x for x, y in zip(last_jetzt, geraete) if y.name == "E-Auto"), None)
        plan, last, erzeugung = sp_jetzt, sum(last_jetzt, np.zeros(n)), pv
        heizt = heizt_jetzt
    aus_pv = np.minimum(plan.laden_kw, np.maximum(erzeugung - grund - strom(heizt) - last, 0))

    neu = []
    for v in verbraucher:
        v = {k: x for k, x in v.items() if k not in ("jetzt_eur", "beste_eur", "ersparnis_eur", "solar_kwh")}
        if v["name"] in starts:
            s, dauer = starts[v["name"]], v["ende"] - v["start"]
            v |= {"jetzt": s == 0, "start": ts[s], "ende": ts[s] + dauer, "zeit": zeitraum(ts[s], ts[s] + dauer)}
            if v["name"] == "E-Auto":
                v |= {"jetzt": sofort or not teilen and s == 0} | ladeplan(ts, list(eauto_kw))
        neu.append(v)
    return neu, {"kwh": kwh, "jetzt_eur": jetzt_eur, "plan_eur": plan_eur, "ersparnis_eur": round(jetzt_eur - plan_eur, 2),
                 "stand": [round(float(x), 2) for x in plan.ladestand_kwh[:n]],
                 **{k: [round(float(x), 3) for x in r] for k, r in (("laedt_pv", aus_pv), ("laedt_netz", plan.laden_kw - aus_pv), ("entlaedt", plan.entladen_kw))},
                 "kwh_pv": round(float(aus_pv.sum()) * DT_H, 1), "kwh_netz": round(float((plan.laden_kw - aus_pv).sum()) * DT_H, 1),
                 "kwh_haus": round(float(plan.entladen_kw.sum()) * DT_H, 1)}, (heizt, heizt_jetzt) if wp is not None else None


def ladestand_heute(g: dict, kwh: float, mit_pv: bool) -> float:
    """Ladestand jetzt, wenn der Speicher um Mitternacht leer war und seitdem PV-Überschuss für die Haushaltslast gespeichert hat."""
    b = g["bisher"]
    if not (mit_pv and b and b["pv"]):
        return 0.0
    return float(eigenverbrauch(Speicher(kwh, kwh * C_RATE), np.array(b["last"]), np.array(b["pv"]), len(b["pv"]), 0.0).ladestand_kwh[-1])


def mit_speicher(g: dict, verbraucher: list[dict], ordner: Path, schluessel: list, kwh: float, band: tuple[float, float] | None = None,
                 **einstellungen) -> tuple[list[dict], dict, dict | None]:
    """Wie ``plane``, merkt sich aber den virtuellen Ladestand und rechnet je Viertelstunde und Einstellung nur einmal.

    ``band``: Komfortband der Wärmepumpe in °C, ``None`` ohne Wärmepumpe. Der dritte Wert ist ihr Ergebnis.
    """
    datei, start = ordner / "speicher.json", g["zeit"][0]
    alt = json.loads(datei.read_text(encoding="utf-8")) if datei.exists() else None
    schluessel = json.loads(json.dumps([VERSION, g["erstellt"], kwh, *schluessel]))
    if alt is not None and alt["schluessel"][0] < 3:      # davor war der Speicher am Anfang leer
        alt = None
    if alt is not None and alt["schluessel"] == schluessel:
        return alt["verbraucher"], alt["speicher"], alt["waermepumpe"]
    if alt is None:
        start_kwh = ladestand_heute(g, kwh, einstellungen["mit_pv"])
    else:
        if alt["zeit"][0] == start:             # gleiche Viertelstunde, andere Einstellung
            start_kwh = alt["start_kwh"]
        else:                                   # Ladestand, den der letzte Plan für jetzt vorsieht, sonst sein letzter Wert
            start_kwh = dict(zip(alt["zeit"], alt["speicher"]["stand"])).get(start, alt["speicher"]["stand"][-1])
    wp = waerme = None
    if band is not None:
        from . import heizung
        wp = heizung.auftrag(g, ordner, *band)
    verbraucher, erg, betrieb = plane(g, verbraucher, kwh=kwh, start_kwh=start_kwh, wp=wp, **einstellungen)
    if wp is not None:
        heizung.merke(g, ordner, wp, betrieb[0])
        waerme = heizung.ergebnis(g, wp, *betrieb)
    neu = datei.with_suffix(f".{os.getpid()}.tmp")
    neu.write_text(json.dumps({"schluessel": schluessel, "zeit": g["zeit"], "start_kwh": start_kwh,
                               "verbraucher": verbraucher, "speicher": erg, "waermepumpe": waerme}), encoding="utf-8")
    neu.replace(datei)
    return verbraucher, erg, waerme
