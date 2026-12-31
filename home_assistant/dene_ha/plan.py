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
    - Haushaltslast: gemessenes Profil SFH28 eines passenden Tages oder Standardlastprofil H25, keine Vorhersage.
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


def vergleiche(g: dict, km: float, fertig: dict[str, tuple[int, time]], modul3: bool = True, mit_pv: bool = True,
              haushalt: str = "SFH28") -> dict:
    """Vergleich mit den vorbereiteten Daten ``g`` aus ``modell.grundlage``.

    ``fertig``: je Verbraucher (0 = heute oder 1 = morgen, Uhrzeit).
    """
    ts, preis = g["zeit"], g["preis"]["on" if modul3 else "off"]
    pv_an = mit_pv and g["pv"] is not None
    faktor = 1 - sum(g["anteil"].get(name, 0) for name in fertig)       # Haushalt ohne die einzeln gerechneten Geräte
    ueberschuss = [max(p - x * faktor, 0.0) for p, x in zip(g["pv"], g["last"][haushalt])] if pv_an else [0.0] * len(ts)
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
