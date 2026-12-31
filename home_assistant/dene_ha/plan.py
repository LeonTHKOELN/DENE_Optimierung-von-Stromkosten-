"""Betriebsplan ab jetzt bis morgen 24 Uhr: „wie geplant“ und „optimiert“ (MILP aus ``dene_shift.optimierung``).

Modellgrenzen
    - Alle Geräte sind virtuell. Angenommen wird, dass sie im Zeitraum noch nicht gelaufen sind.
    - Der Ladevorgang morgen Abend reicht über den Zeitraum hinaus und wird erst mit dem nächsten Plan geplant.
    - Haushaltslast: gemessenes Profil (SFH28) eines passenden Tages oder Standardlastprofil H25, keine Vorhersage.
    - Tarif 2026, ab 01.01.2027 mit gesenkter Stromsteuer. Netzentgelte und Umlagen 2027 sind noch nicht eingetragen.
    - Fixkosten (Grundpreis) sind nicht enthalten, sie ändern sich durch die Optimierung nicht.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pulp

from dene_shift import geraete, haushalt, optimierung, pv, slp, speicher
from dene_shift.geraete import DT_H
from dene_shift.tarif import STROMSTEUER_2027, Tarif, endkundenpreis

from .live import VH, ZONE

# Der mitgelieferte Löser CBC läuft in Home Assistant nicht (anderes Linux). HiGHS löst dieselbe Aufgabe.
optimierung.pulp.PULP_CBC_CMD = lambda msg=False, timeLimit=None, gapAbs=None, **_: pulp.HiGHS(
    msg=False, timeLimit=60, gapAbs=gapAbs or 0.01)

TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


@dataclass(frozen=True)
class Einstellungen:
    szenario: int = 3               # 1 = PV + Speicher, 2 = zusätzlich verschiebbare Geräte, 3 = zusätzlich E-Auto
    haushalt: str = "SFH28"         # oder "H25"
    modul3: bool = True             # zeitvariables Netzentgelt nach § 14a EnWG
    km: float = geraete.EAUTO_KM_PRO_TAG
    speicher_kwh: float = 10.0
    netzladen: bool = False         # darf der Speicher auch Netzstrom laden?

    def __post_init__(self) -> None:
        if self.szenario not in (1, 2, 3) or self.haushalt not in ("SFH28", "H25"):
            raise ValueError("szenario: 1, 2 oder 3; haushalt: SFH28 oder H25")
        if not 0 < self.km <= geraete.eauto_km_max() or self.speicher_kwh <= 0:
            raise ValueError("Strecke oder Speichergröße außerhalb des erlaubten Bereichs")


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


def haushaltslast(ts: list[int], art: str) -> np.ndarray:
    """Haushaltslast in kW je Viertelstunde, ohne Abzug einzelner Geräte."""
    if art == "H25":
        jahre = [slp.jahresprofil(j, haushalt.VERBRAUCH_KWH)["kw"] for j in sorted({lokal(t).year for t in ts})]
        return pd.concat(jahre).reindex(pd.to_datetime(ts, unit="s", utc=True).tz_convert(str(ZONE))).to_numpy()
    tabelle = {(z.date(), z.hour, z.minute): kw for z, kw in haushalt.lade_sfh28()["kw"].items()}
    tage = {d: vergleichstag(d) for d in {lokal(t).date() for t in ts}}
    zeiten = [(tage[z.date()], z.hour, z.minute) for z in map(lokal, ts)]
    # Am Tag der Zeitumstellung im März fehlt 2 bis 3 Uhr im Profil: Wert der Stunde danach
    return np.array([tabelle.get(z, tabelle.get((z[0], z[1] + 1, z[2]))) for z in zeiten], dtype=float)


def strompreis(ts: list[int], boerse_ct: list[float], modul3: bool) -> np.ndarray:
    """Endpreis in ct/kWh brutto. Ab 2027 gilt die gesenkte Stromsteuer."""
    boerse = pd.Series(boerse_ct, index=pd.to_datetime(ts, unit="s", utc=True).tz_convert(str(ZONE)), dtype=float)
    alt = endkundenpreis(boerse, Tarif(), modul3)["brutto"].to_numpy()
    neu = endkundenpreis(boerse, Tarif(stromsteuer=STROMSTEUER_2027), modul3)["brutto"].to_numpy()
    return np.where(boerse.index.year == 2027, neu, alt)


def zeitfenster(g: geraete.Geraet, ts: list[int]) -> tuple[int, int] | None:
    """(geplanter Start, spätestes Ende) als Index. ``None``, wenn das Gerät nicht mehr in den Zeitraum passt."""
    stunde, minute = map(int, g.standard_start.split(":")[:2])
    auto = g.name == "E-Auto"
    for versatz in (-1, 0, 1):
        d = lokal(ts[0]).date() + timedelta(days=versatz)
        start = int(datetime(d.year, d.month, d.day, stunde, minute, tzinfo=ZONE).timestamp())
        ende = start + int(g.flex_stunden * 3600)
        if (not auto and start < ts[0]) or (auto and ende > ts[-1] + VH):
            continue                            # Gerät: nächster geplanter Start; Auto: nur ganz bekannte Ladenächte
        a, z = max(0, (start - ts[0]) // VH), min(len(ts), (ende - ts[0]) // VH)
        if z - a >= g.dauer_slots:
            return a, z
    return None


def laufzeiten(kw: np.ndarray, ts: list[int]) -> str:
    """Zusammenhängende Laufzeiten als Text, z. B. „Fr 02:15–03:00“."""
    an = np.flatnonzero(kw > 1e-3)
    if not len(an):
        return "–"
    teile = []
    for block in np.split(an, np.flatnonzero(np.diff(an) > 1) + 1):
        a, z = lokal(ts[block[0]]), lokal(ts[block[-1]] + VH)
        teile.append(f"{TAGE[a.weekday()]} {a:%H:%M}–{z:%H:%M}")
    return ", ".join(teile)


def plane(ts: list[int], boerse_ct: list[float], gti: list[float], e: Einstellungen, start_kwh: float = 0.0) -> dict:
    """Plan für die lückenlosen Viertelstunden ``ts`` (Unix-Zeit) mit Börsenpreis (ct/kWh) und Einstrahlung (W/m²)."""
    n = len(ts)
    if not n == len(boerse_ct) == len(gti) or any(b - a != VH for a, b in zip(ts, ts[1:])):
        raise ValueError("Preise und Wetter passen nicht lückenlos zum Zeitraum")
    preis = strompreis(ts, boerse_ct, e.modul3)
    pv_kw = np.minimum(pv.ANLAGE_KWP * np.asarray(gti, float) / 1000 * pv.WIRKUNGSGRAD, pv.WECHSELRICHTER_KW)
    verguetung = pv.einspeiseverguetung(pd.Series(boerse_ct, dtype=float)).to_numpy()
    if not np.isfinite([preis, pv_kw]).all():
        raise ValueError("Preise oder Wetterdaten fehlen")

    namen = ["Waschtrockner", "Spülmaschine"] if e.szenario >= 2 else []
    auswahl = [geraete.STANDARD_GERAETE[x] for x in namen] + ([geraete.eauto(e.km)] if e.szenario == 3 else [])
    paare = [(g, f) for g in auswahl if (f := zeitfenster(g, ts)) is not None]
    grund = haushaltslast(ts, e.haushalt) * haushalt.restfaktor(namen)
    sp = speicher.Speicher(e.speicher_kwh, e.speicher_kwh * speicher.C_RATE, netzladen=e.netzladen)
    start_kwh = sp.begrenze(start_kwh)

    geplant = {g.name: geraete.laden_sofort(g.energie_kwh, a, np.full(n, g.hoechstleistung_kw), geraete.EAUTO_PMIN_3P_KW)
               if g.name == "E-Auto" else geraete.lastgang(n, g, a) for g, (a, _) in paare}
    sp_geplant = speicher.eigenverbrauch(sp, grund + sum(geplant.values(), np.zeros(n)), pv_kw, n, start_kwh)
    erg = optimierung.optimiere(preis, [g for g, _ in paare], [optimierung.Fenster(a, z) for _, (a, z) in paare], grund,
                                eauto_flexibel=True, eauto_pmin_kw=geraete.EAUTO_PMIN_3P_KW, pv_kw=pv_kw,
                                verguetung_ct=verguetung, speicher=sp, n_plan=n, start_kwh=start_kwh)
    if erg.status != "Optimal":
        raise RuntimeError(f"Kein optimaler Plan gefunden ({erg.status})")

    wert_ct = max(float(preis.mean()), 0.0) * sp.eta        # Wert je kWh im Speicher, wie in der Zielfunktion des Modells

    def abrechnung(last: dict, plan: speicher.Fahrplan, erzeugung: np.ndarray) -> dict:
        saldo = grund + sum(last.values(), np.zeros(n)) + plan.laden_kw - plan.entladen_kw - erzeugung
        bezug, einspeisung = np.maximum(saldo, 0), np.maximum(-saldo, 0)
        strom = float((bezug * preis - einspeisung * verguetung).sum()) * DT_H / 100
        rest = float(plan.ladestand_kwh[n] - plan.ladestand_kwh[0]) * wert_ct / 100
        return {"strom": strom, "rest": rest, "kosten": strom - rest, "bezug": bezug}
    a, b = abrechnung(geplant, sp_geplant, pv_kw), abrechnung(erg.last_kw, erg.speicher, erg.pv_kw)

    p = erg.speicher
    bilanz = p.ladestand_kwh[0] + np.cumsum((sp.eta * p.laden_kw - p.entladen_kw / sp.eta) * DT_H)
    pruefung = {
        "Ladestand passt zu Laden und Entladen": bool(np.allclose(p.ladestand_kwh[1:], bilanz, atol=1e-3)),
        "Speichergrenzen eingehalten": bool(p.ladestand_kwh.min() >= -1e-4 and p.ladestand_kwh.max() <= e.speicher_kwh + 1e-4),
        "Geräte bekommen ihre Energie": all(abs(erg.last_kw[g.name].sum() * DT_H - g.energie_kwh) < 1e-3 for g, _ in paare),
        "Zeitfenster eingehalten": all(erg.last_kw[g.name][:x].sum() + erg.last_kw[g.name][z:].sum() < 1e-6 for g, (x, z) in paare),
    }

    def rund(x) -> list[float]:
        return [round(float(v), 3) for v in x]
    return {
        "von": f"{TAGE[lokal(ts[0]).weekday()]} {lokal(ts[0]):%d.%m. %H:%M}",
        "bis": f"{TAGE[lokal(ts[-1]).weekday()]} {lokal(ts[-1]):%d.%m.} 24:00", "ende_unix": ts[-1] + VH,
        "kosten": {"geplant": round(a["kosten"], 2), "optimiert": round(b["kosten"], 2),
                   "ersparnis": round(round(a["kosten"], 2) - round(b["kosten"], 2), 2),
                   "strom_geplant": round(a["strom"], 2), "strom_optimiert": round(b["strom"], 2),
                   "speicherwert_geplant": round(a["rest"], 2), "speicherwert_optimiert": round(b["rest"], 2)},
        "pv_kwh": round(float(pv_kw.sum()) * DT_H, 1),
        "geraete": [{"name": g.name, "geplant": laufzeiten(geplant[g.name], ts), "optimiert": laufzeiten(erg.last_kw[g.name], ts),
                     "kwh": round(g.energie_kwh, 2)} for g, _ in paare],
        "pruefung": pruefung,
        "reihen": {"zeit": ts, "preis": rund(preis), "pv": rund(pv_kw), "haushalt": rund(grund),
                   "geplant": {k: rund(v) for k, v in geplant.items()}, "optimiert": {k: rund(v) for k, v in erg.last_kw.items()},
                   "speicher_geplant": rund(sp_geplant.ladestand_kwh[:n]), "speicher_optimiert": rund(p.ladestand_kwh[:n]),
                   "bezug_geplant": rund(a["bezug"]), "bezug_optimiert": rund(b["bezug"])},
    }
