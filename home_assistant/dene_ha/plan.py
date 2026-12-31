"""Jetzt starten oder warten? Kosten je Verbraucher jetzt und zur besten Zeit im Zeitraum mit bekannten Preisen.

Für jeden möglichen Start s (jede Viertelstunde ab jetzt, fertig bis zur eingestellten Uhrzeit):

    Kosten(s) = Σ_t (Netzstrom[t] · Strompreis[t] + Solarstrom[t] · Einspeisevergütung[t]) · Δt

Solarstrom ist der Teil, den der PV-Überschuss deckt (PV-Leistung minus Haushaltslast). Er kostet die Vergütung, die
sonst für die Einspeisung käme. Verglichen werden alle Startzeiten, das Ergebnis ist also sicher das günstigste.

Vereinfachungen
    - Jeder Verbraucher wird für sich betrachtet und läuft ohne Pause. Zwei Verbraucher können denselben PV-Überschuss einplanen.
    - Ohne Batteriespeicher und Wärmepumpe. Beides rechnet die Streamlit-App.
    - Haushaltslast: gemessenes Profil SFH28 eines passenden Tages, keine Vorhersage.
    - Tarif 2026, Netzentgelt variabel (§ 14a Modul 3) oder fest, ohne Grundpreis und Modul-1-Rabatt, ab 01.01.2027 mit gesenkter Stromsteuer. Netzentgelte und Umlagen 2027 fehlen noch.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from dene_shift import geraete, haushalt, pv, slp
from dene_shift.geraete import DT_H
from dene_shift.tarif import STROMSTEUER_2027, Tarif, endkundenpreis

from .live import VH, ZONE

TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def lokal(t: float) -> datetime:
    return datetime.fromtimestamp(t, ZONE)


def vergleichstag(tag: date, jahr: int = haushalt.JAHR) -> date:
    """Nächstgelegener Tag im Jahr des Lastprofils mit gleichem Wochentag bzw. gleichem Feiertagstyp."""
    if tag.year == jahr:
        return tag
    ft, typ = slp.feiertage(jahr), slp.tagtyp(tag, slp.feiertage(tag.year))
    besonders = typ != slp.tagtyp(tag, set()) or (tag.month == 12 and tag.day in (24, 31))
    alle = [d.date() for d in pd.date_range(f"{jahr}-01-01", f"{jahr}-12-31")]
    passend = [d for d in alle if slp.tagtyp(d, ft) == typ and (besonders or d.weekday() == tag.weekday())]
    nr = tag.timetuple().tm_yday

    def abstand(d: date) -> int:
        a = abs(d.timetuple().tm_yday - nr)
        return min(a, len(alle) - a)
    return min(passend, key=abstand)


def haushaltslast(ts: list[int]) -> np.ndarray:
    """Haushaltslast SFH28 in kW je Viertelstunde."""
    tabelle = {(z.date(), z.hour, z.minute): kw for z, kw in haushalt.lade_sfh28()["kw"].items()}
    tage = {d: vergleichstag(d) for d in {lokal(t).date() for t in ts}}
    zeiten = [(tage[z.date()], z.hour, z.minute) for z in map(lokal, ts)]
    # Am Tag der Zeitumstellung im März fehlt 2 bis 3 Uhr im Profil: Wert der Stunde danach
    return np.array([tabelle.get(z, tabelle.get((z[0], z[1] + 1, z[2]))) for z in zeiten], dtype=float)


def strompreis(ts: list[int], boerse_ct: list[float], modul3: bool = True) -> np.ndarray:
    """Endpreis in ct/kWh brutto, mit variablem Netzentgelt (§ 14a Modul 3) oder festem. Ab 2027 gilt die gesenkte Stromsteuer."""
    boerse = pd.Series(boerse_ct, index=pd.to_datetime(ts, unit="s", utc=True).tz_convert(str(ZONE)), dtype=float)
    alt = endkundenpreis(boerse, Tarif(), modul3)["brutto"].to_numpy()
    neu = endkundenpreis(boerse, Tarif(stromsteuer=STROMSTEUER_2027), modul3)["brutto"].to_numpy()
    return np.where(boerse.index.year == 2027, neu, alt)


def pv_leistung(gti: list[float]) -> np.ndarray:
    """PV-Leistung in kW aus der Einstrahlung auf die Modulfläche (W/m²), wie in ``dene_shift.pv``."""
    return np.minimum(pv.ANLAGE_KWP * np.asarray(gti, float) / 1000 * pv.WIRKUNGSGRAD, pv.WECHSELRICHTER_KW)


def ueberschuss(ts: list[int], gti: list[float]) -> np.ndarray:
    """PV-Leistung minus Haushaltslast in kW, mindestens 0."""
    return np.maximum(pv_leistung(gti) - haushaltslast(ts), 0)


def sonne(gti: dict[int, float], jetzt: int) -> dict:
    """Vorhersage ab jetzt bis morgen 24 Uhr und Tagesertrag für heute und morgen."""
    heute = lokal(jetzt).date()
    tage = {"heute": heute, "morgen": heute + timedelta(days=1)}
    zeit = [t for t in sorted(gti) if t >= jetzt and lokal(t).date() <= tage["morgen"]]
    ertrag = {name: round(float(pv_leistung([g for t, g in gti.items() if lokal(t).date() == tag]).sum()) * DT_H, 1)
              for name, tag in tage.items()}
    return {"zeit": zeit, "w_m2": [round(gti[t]) for t in zeit],
            "kw": [round(float(p), 2) for p in pv_leistung([gti[t] for t in zeit])], "ertrag_kwh": ertrag}


def frist(jetzt: int, tage: int, uhrzeit: time) -> int:
    """Zeitpunkt „heute“ (``tage`` = 0) oder „morgen“ (1) um ``uhrzeit``."""
    return int(datetime.combine(lokal(jetzt).date() + timedelta(days=tage), uhrzeit, tzinfo=ZONE).timestamp())


def kosten_je_start(preis: np.ndarray, verguetung: np.ndarray, sonne: np.ndarray, profil: np.ndarray, starts: int) -> np.ndarray:
    """Kosten in ct für die Startzeiten 0 bis ``starts`` - 1."""
    d = len(profil)
    werte = np.empty(starts)
    for s in range(starts):
        solar = np.minimum(profil, sonne[s:s + d])
        werte[s] = ((profil - solar) * preis[s:s + d] + solar * verguetung[s:s + d]).sum() * DT_H
    return werte


def zeitraum(a: int, z: int) -> str:
    return f"{TAGE[lokal(a).weekday()]} {lokal(a):%H:%M}–{lokal(z):%H:%M}"


def vergleiche(ts: list[int], boerse_ct: list[float], gti: list[float] | None, km: float, fertig: dict[str, tuple[int, time]],
              modul3: bool = True) -> dict:
    """Vergleich für die lückenlosen Viertelstunden ``ts``. ``gti=None`` rechnet ohne PV-Anlage.

    ``fertig``: je Verbraucher (0 = heute oder 1 = morgen, Uhrzeit).
    """
    if len(ts) != len(boerse_ct) or any(b - a != VH for a, b in zip(ts, ts[1:])):
        raise ValueError("Die Börsenpreise haben Lücken")
    preis = strompreis(ts, boerse_ct, modul3)
    verguetung = pv.einspeiseverguetung(pd.Series(boerse_ct, dtype=float)).to_numpy()
    sonne = np.zeros(len(ts)) if gti is None else ueberschuss(ts, gti)
    ende_bekannt, liste = ts[-1] + VH, []
    for name, (tage, uhrzeit) in fertig.items():
        g = geraete.eauto(km) if name == "E-Auto" else geraete.STANDARD_GERAETE[name]
        dauer = g.dauer_slots * VH
        eintrag = {"name": name, "kwh": round(g.energie_kwh, 1)}
        liste.append(eintrag)
        soll = frist(ts[0], tage, uhrzeit)
        if soll < ts[0] + dauer:
            eintrag["hinweis"] = f"Bis {['heute', 'morgen'][tage]} {uhrzeit:%H:%M} Uhr nicht mehr zu schaffen. Bitte später wählen."
            continue
        if ts[0] + dauer > ende_bekannt:
            eintrag["hinweis"] = "Dafür sind noch nicht genug Preise bekannt."
            continue
        k = kosten_je_start(preis, verguetung, sonne, np.asarray(g.profil_kw), (min(soll, ende_bekannt) - ts[0] - dauer) // VH + 1)
        s = int(np.argmin(np.round(k, 6)))      # bei Gleichstand der früheste Start
        jetzt_eur, beste_eur = round(k[0] / 100, 2), round(k[s] / 100, 2)
        if jetzt_eur == beste_eur:              # weniger als 1 Cent Unterschied: nicht warten
            s = 0
        eintrag |= {"jetzt_eur": jetzt_eur, "beste_eur": beste_eur, "ersparnis_eur": round(jetzt_eur - beste_eur, 2),
                    "jetzt": s == 0, "zeit": zeitraum(ts[s], ts[s] + dauer), "start": ts[s], "ende": ts[s] + dauer,
                    "fertig_bis": f"{TAGE[lokal(soll).weekday()]} {lokal(soll):%H:%M}",
                    "hinweis": "Bis dahin sind noch nicht alle Preise bekannt." if soll > ende_bekannt else ""}
    return {"bekannt_bis": f"{TAGE[lokal(ts[-1]).weekday()]} 24:00" if lokal(ende_bekannt).hour == 0 else zeitraum(ts[-1], ende_bekannt)[:-6],
            "preis_jetzt": round(float(preis[0]), 1), "verbraucher": liste,
            "zeit": ts, "preis": [round(float(p), 2) for p in preis]}
