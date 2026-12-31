"""Jetzt starten oder warten? Kosten je Verbraucher jetzt und zur besten Zeit im Zeitraum mit bekannten Preisen.

Für jeden möglichen Start s (jede Viertelstunde ab jetzt, fertig bis zur eingestellten Uhrzeit):

    Kosten(s) = Σ_t (Netzstrom[t] · Strompreis[t] + Solarstrom[t] · Einspeisevergütung[t]) · Δt

Solarstrom ist der Teil, den der PV-Überschuss deckt (PV-Leistung minus Haushaltslast). Er kostet die Vergütung, die
sonst für die Einspeisung käme. Verglichen werden alle Startzeiten.

PV-Regel wie in der Streamlit-App (``dene_shift.optimierung``): Reicht der PV-Überschuss in jeder Viertelstunde für das ganze
Programm, kommen nur diese Startzeiten in Frage, davon gilt die günstigste. Sonst gilt die günstigste von allen. Ausnahme:
Wäre der Start in der Sonne teurer als sofort, entscheidet der Preis.

Vereinfachungen
    - Jeder Verbraucher wird für sich betrachtet und läuft ohne Pause. Zwei Verbraucher können denselben PV-Überschuss einplanen.
    - Ohne Batteriespeicher (den rechnet ``speicher.py``) und ohne Wärmepumpe (nur in der Streamlit-App).
    - Haushaltslast: BDEW-Standardlastprofil H25 für Monat und Tagestyp, keine Vorhersage.
    - Tarif 2026, Netzentgelt variabel (§ 14a Modul 3) oder fest, ohne Grundpreis und Modul-1-Rabatt, ab 01.01.2027 mit gesenkter Stromsteuer. Netzentgelte und Umlagen 2027 fehlen noch.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from .live import VH, ZONE

DT_H = 0.25
TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def lokal(t: float) -> datetime:
    return datetime.fromtimestamp(t, ZONE)


def frist(jetzt: int, tage: int, uhrzeit: time) -> int:
    """Zeitpunkt „heute“ (``tage`` = 0) oder „morgen“ (1) um ``uhrzeit``."""
    return int(datetime.combine(lokal(jetzt).date() + timedelta(days=tage), uhrzeit, tzinfo=ZONE).timestamp())


def eauto_profil(km: float, kw: float, kwh_100km: float) -> list[float]:
    """Ladeleistung je Viertelstunde, wie ``dene_shift.geraete.eauto``: volle Leistung, die letzte Viertelstunde anteilig."""
    energie = round(km * kwh_100km / 100, 4)
    voll = int(energie // (kw * DT_H))
    rest = energie - voll * kw * DT_H
    return [kw] * voll + ([rest / DT_H] if rest > 1e-9 else [])


def lauf(s: int, profil: list[float], preis: list[float], verguetung: list[float], ueberschuss: list[float]) -> tuple[float, float]:
    """(Kosten in ct, Solarstrom in kWh) bei Start in Viertelstunde ``s``."""
    kosten = solar_kwh = 0.0
    for k, kw in enumerate(profil, start=s):
        solar = min(kw, ueberschuss[k])
        kosten += ((kw - solar) * preis[k] + solar * verguetung[k]) * DT_H
        solar_kwh += solar * DT_H
    return kosten, solar_kwh


def zeitraum(a: int, z: int) -> str:
    return f"{TAGE[lokal(a).weekday()]} {lokal(a):%H:%M}–{lokal(z):%H:%M}"


def restlast(g: dict, namen) -> list[float]:
    """Grundlast in kW: Standardlastprofil ohne den Anteil der einzeln geplanten Geräte ``namen``."""
    faktor = 1 - sum(g["anteil"].get(name, 0) for name in namen)
    return [x * faktor for x in g["last"][:len(g["zeit"])]]


def deckung(g: dict, namen, mit_pv: bool, entladen_kw: list[float] | None = None) -> dict:
    """Wer deckt die Grundlast? Solarstrom und Speicher gehen zuerst in die Grundlast, erst der Rest in die Geräte."""
    last, n = restlast(g, namen), len(g["zeit"])
    pv = g["pv"] if mit_pv and g["pv"] is not None else [0.0] * n
    solar = [min(p, x) for p, x in zip(pv, last)]
    speicher = [min(e, x - s) for e, x, s in zip(entladen_kw or [0.0] * n, last, solar)]
    netz = [x - s - b for x, s, b in zip(last, solar, speicher)]
    heute = lokal(g["zeit"][0]).date()
    tage = {"heute": [i for i, t in enumerate(g["zeit"]) if lokal(t).date() == heute]}
    tage["morgen"] = [i for i in range(n) if i not in set(tage["heute"])]

    def summe(reihe: list[float], tag: str) -> float:
        return round(sum(reihe[i] for i in tage[tag]) * DT_H, 1)
    reihen = {"solar": solar, "speicher": speicher, "netz": netz}
    return {**{k: [round(x, 3) for x in r] for k, r in reihen.items()}, "pv": [round(x, 2) for x in pv],
            "kwh": {tag: {"last": summe(last, tag), **{k: summe(r, tag) for k, r in reihen.items()}} for tag in tage if tage[tag]}}


def lastgaenge(g: dict, verbraucher: list[dict], km: float) -> dict[str, list[float]]:
    """Leistung in kW je Verbraucher, wenn jeder zu seiner besten Zeit läuft."""
    reihen = {}
    for v in verbraucher:
        if "start" in v:
            profil, s = eauto_profil(km, **g["eauto"]) if v["name"] == "E-Auto" else g["profile"][v["name"]], g["zeit"].index(v["start"])
            reihen[v["name"]] = [0.0] * s + [round(x, 2) for x in profil] + [0.0] * (len(g["zeit"]) - s - len(profil))
    return reihen


def vergleiche(g: dict, km: float, fertig: dict[str, tuple[int, time]], modul3: bool = True, mit_pv: bool = True) -> dict:
    """Vergleich mit den vorbereiteten Daten ``g`` aus ``modell.grundlage``.

    ``fertig``: je Verbraucher (0 = heute oder 1 = morgen, Uhrzeit).
    """
    ts, preis = g["zeit"], g["preis"]["on" if modul3 else "off"]
    pv_an = mit_pv and g["pv"] is not None
    ueberschuss = [max(p - x, 0.0) for p, x in zip(g["pv"], restlast(g, fertig))] if pv_an else [0.0] * len(ts)
    ende_bekannt, liste = ts[-1] + VH, []
    for name, (tage, uhrzeit) in fertig.items():
        profil = eauto_profil(km, **g["eauto"]) if name == "E-Auto" else g["profile"][name]
        dauer = len(profil) * VH
        eintrag = {"name": name, "kwh": round(sum(profil) * DT_H, 1)}
        liste.append(eintrag)
        soll = frist(ts[0], tage, uhrzeit)
        if soll < ts[0] + dauer:
            eintrag["hinweis"] = f"Bis {['heute', 'morgen'][tage]} {uhrzeit:%H:%M} Uhr nicht mehr zu schaffen. Bitte später wählen."
            continue
        if ts[0] + dauer > ende_bekannt:
            eintrag["hinweis"] = "Dafür sind noch nicht genug Preise bekannt."
            continue
        starts = (min(soll, ende_bekannt) - ts[0] - dauer) // VH + 1
        k = [round(lauf(s, profil, preis, g["verguetung"], ueberschuss)[0], 6) for s in range(starts)]
        s = k.index(min(k))                     # bei Gleichstand der früheste Start
        sonnig = [x for x in range(starts) if all(ueberschuss[x + i] >= kw - 1e-9 for i, kw in enumerate(profil))]
        if sonnig and min(k[x] for x in sonnig) <= k[0]:
            s = min(sonnig, key=k.__getitem__)
        if pv_an:
            eintrag |= {"pv_reicht": bool(sonnig), "pv_max_kw": round(max(ueberschuss[:starts + len(profil) - 1]), 1),
                        "bedarf_kw": round(max(profil), 1)}
        jetzt_eur, beste_eur = round(k[0] / 100, 2), round(k[s] / 100, 2)
        if jetzt_eur == beste_eur:              # weniger als 1 Cent Unterschied: nicht warten
            s = 0
        eintrag |= {"jetzt_eur": jetzt_eur, "beste_eur": beste_eur, "ersparnis_eur": round(jetzt_eur - beste_eur, 2),
                    "solar_kwh": round(lauf(s, profil, preis, g["verguetung"], ueberschuss)[1], 1),
                    "jetzt": s == 0, "zeit": zeitraum(ts[s], ts[s] + dauer), "start": ts[s], "ende": ts[s] + dauer,
                    "spaetestens": min(soll, ende_bekannt),
                    "fertig_bis": f"{TAGE[lokal(soll).weekday()]} {lokal(soll):%H:%M}",
                    "hinweis": "Bis dahin sind noch nicht alle Preise bekannt." if soll > ende_bekannt else ""}
    return {"bekannt_bis": f"{TAGE[lokal(ts[-1]).weekday()]} 24:00" if lokal(ende_bekannt).hour == 0 else zeitraum(ts[-1], ende_bekannt)[:-6],
            "preis_jetzt": round(preis[0], 1), "verbraucher": liste, "zeit": ts, "preis": [round(p, 2) for p in preis]}
