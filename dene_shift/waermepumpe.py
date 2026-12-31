"""Wärmepumpe mit Heizstab: Das Haus und der Warmwasserspeicher dienen als Wärmespeicher.

Datengrundlage: Daten-Logbuch, Blätter ``Waermepumpe_SFH28`` (Gerät, Gebäude, Formeln) und ``Wetter_Hameln_2026``
(Außentemperatur, Strahlung), exportiert nach ``daten/waermepumpe_parameter.csv`` und ``daten/temperatur_2026.csv``.

    T[t+1] = T[t] + Δt / C · (Q_WP + Q_Stab + innere Gewinne + Sonne - UA · (T[t] - T_außen))
    S[t+1] = S[t] + Δt · (Q_WW - Zapfung - Speicherverlust)
    Strom  = Q_WP / COP + Q_WW / COP_WW + Q_Stab

Festlegungen
    - „Wie geplant“ ist ein Thermostat mit festem Sollwert (Logbuch: Raumtemperatur zu Beginn, 20,5 °C). Es achtet nicht auf
      den Strompreis. „Optimiert“ darf die Raumtemperatur im Komfortband frei wählen.
    - Je Viertelstunde entweder Heizen oder Warmwasser. Mindestlaufzeit und Mindeststillstand 30 min.
    - Der Heizstab hilft nur beim Heizen und nur, wenn die Wärmepumpe läuft.
    - Über der Obergrenze ist nur das Heizen gesperrt, denn im Sommer wird das Haus auch ohne Heizung wärmer.
    - Die Wettervorhersage reicht 24 Stunden. Für den Folgetag gilt die Außentemperatur des laufenden Tages zur selben
      Uhrzeit und für die Sonne wie bei der PV-Anlage der Durchschnitt der letzten sieben Tage.
    - Warmwasser: Tagesbedarf aus dem Logbuch, Uhrzeiten nach Zapfprofil M der Verordnung (EU) Nr. 814/2013, Anhang III.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .geraete import DT_H
from .pv import erwartung_folgetag
from .slp import jahresindex

NAME = "Wärmepumpe"
DATEN_DIR = Path(__file__).resolve().parents[1] / "daten"
P = pd.read_csv(DATEN_DIR / "waermepumpe_parameter.csv", sep=";").set_index("parameter")["wert"].astype(float)
STUETZ_C = (-7.0, 2.0, 7.0)                 # Außentemperaturen der Messpunkte
ANSCHLUSS_KW = P["leistung_max_kw"] + P["heizstab_kw"]      # für § 14a zählt der Heizstab mit
# Zapfprofil M, VO (EU) 814/2013: kWh je Entnahme, zusammen 5,845 kWh. Hier auf den Tagesbedarf skaliert.
ZAPFPROFIL_M = {"07:00": 1.505, "07:30": 0.105, "08:00": 0.105, "08:15": 0.105, "08:30": 0.105, "08:45": 0.105,
                "09:00": 0.105, "09:30": 0.105, "10:30": 0.105, "11:30": 0.105, "11:45": 0.105, "12:45": 0.315,
                "14:30": 0.105, "15:30": 0.105, "16:30": 0.105, "18:00": 0.105, "18:15": 0.105, "18:30": 0.105,
                "19:00": 0.105, "20:30": 0.735, "21:15": 0.105, "21:30": 1.4}


@dataclass(frozen=True)
class Waermepumpe:
    """Einstellungen des Nutzers. Alles Übrige steht in ``waermepumpe_parameter.csv``."""
    t_min: float = P["raum_min_c"]
    t_max: float = P["raum_max_c"]

    def __post_init__(self) -> None:
        if self.t_min >= self.t_max:
            raise ValueError("Wärmepumpe: Untergrenze muss unter der Obergrenze liegen")

    @property
    def soll(self) -> float:
        """Sollwert des Thermostats, innerhalb des Komfortbands."""
        return min(max(P["raum_soll_c"], self.t_min), self.t_max)


@dataclass(frozen=True)
class Zustand:
    """Was ein Tag dem nächsten übergibt. ``None``: Sollwert bzw. halb voller Speicher."""
    raum_c: float | None = None
    wasser_kwh: float | None = None
    lief: tuple[int, int] = (0, 0)          # Betrieb in der vorletzten und letzten Viertelstunde


@dataclass
class Betrieb:
    """Fahrplan. Leistungen in kW je Viertelstunde, Temperatur und Speicher am Anfang jeder Viertelstunde (ein Wert mehr)."""
    strom_kw: np.ndarray                    # Wärmepumpe und Heizstab zusammen
    stab_kw: np.ndarray
    ww_kw: np.ndarray                       # davon Strom für Warmwasser
    raum_c: np.ndarray
    wasser_kwh: np.ndarray
    an: np.ndarray

    def zustand(self, n: int) -> Zustand:
        return Zustand(float(self.raum_c[n]), float(self.wasser_kwh[n]), (int(round(self.an[n - 2])), int(round(self.an[n - 1]))))


@dataclass
class Umgebung:
    """Wetterabhängige Größen je Viertelstunde."""
    aussen_c: np.ndarray
    gewinne_kw: np.ndarray                  # Personen, Geräte und Sonne
    zapfung_kw: np.ndarray                  # Warmwasser einschließlich Speicherverlust
    cop: np.ndarray
    cop_ww: np.ndarray
    q_min: np.ndarray
    q_max: np.ndarray
    q_max_ww: np.ndarray


def _stuetz(namen: list[str], aussen: np.ndarray, weiter: bool) -> np.ndarray:
    """Linear zwischen den Messpunkten, über 7 °C konstant, unter -7 °C mit derselben Steigung (``weiter``) oder konstant."""
    y = [P[n] for n in namen]
    werte = np.interp(aussen, STUETZ_C, y)
    if weiter:
        werte = np.where(aussen < STUETZ_C[0], y[0] + (aussen - STUETZ_C[0]) * (y[1] - y[0]) / (STUETZ_C[1] - STUETZ_C[0]), werte)
    return werte


def umgebung(index: pd.DatetimeIndex, aussen_c: np.ndarray, strahlung_w_m2: np.ndarray) -> Umgebung:
    cop = _stuetz(["cop_m7", "cop_2", "cop_7"], aussen_c, True)
    cop_ww = _stuetz(["cop_ww_m7", "cop_ww_2", "cop_ww_7"], aussen_c, True)
    q_max = _stuetz(["heizleistung_max_m7", "heizleistung_max_2", "heizleistung_max_7"], aussen_c, False)
    q_min = np.interp(aussen_c, STUETZ_C[1:], [P["heizleistung_min_2"], P["heizleistung_min_7"]])
    bedarf = P["personen"] * P["warmwasser_kwh_person"] / sum(ZAPFPROFIL_M.values()) / DT_H
    zapf = np.array([ZAPFPROFIL_M.get(t, 0.0) for t in index.strftime("%H:%M")]) * bedarf
    return Umgebung(aussen_c, P["innere_gewinne_kw"] + P["sonnenflaeche_m2"] * strahlung_w_m2 / 1000,
                    zapf + P["speicherverlust_kwh_tag"] / 24, cop, cop_ww, q_min,
                    np.minimum(q_max, P["leistung_max_kw"] * cop), np.minimum(q_max, P["leistung_max_kw"] * cop_ww))


def wetter() -> pd.DataFrame:
    """Außentemperatur (°C) und Strahlung auf die Modulfläche (W/m²) 2026. ``NaN``, wo das Logbuch keine Werte hat (ab 24.12.)."""
    t = pd.read_csv(DATEN_DIR / "temperatur_2026.csv", sep=";")["temperatur_c"].to_numpy(dtype=float)
    g = pd.read_csv(DATEN_DIR / "pv_strahlung_2026.csv", sep=";")["strahlung_w_m2"].to_numpy(dtype=float)
    return pd.DataFrame({"aussen_c": t, "strahlung": g}, index=jahresindex(2026))


WETTER = wetter()


def vorhersage(tag: pd.Timestamp, index: pd.DatetimeIndex) -> Umgebung:
    """Umgebung für ``tag`` (bekannt) und den Folgetag (Erwartung, siehe Moduldocstring)."""
    heute = index[index.date == pd.Timestamp(tag).date()]
    morgen = index[len(heute):]
    w = WETTER.loc[heute]
    je_uhrzeit = w["aussen_c"].groupby(heute.time).mean()
    # Uhrzeiten, die es heute nicht gibt (Zeitumstellung), bekommen den Wert davor
    aussen = np.concatenate([w["aussen_c"], je_uhrzeit.reindex(sorted({*je_uhrzeit.index, *morgen.time})).ffill().reindex(morgen.time)])
    sonne = np.concatenate([w["strahlung"], erwartung_folgetag(WETTER["strahlung"], tag)[:len(morgen)]])
    return umgebung(index, aussen, sonne)


def raum_danach(raum_c: float, waerme_kw: float, u: Umgebung, t: int) -> float:
    return raum_c + DT_H / P["speicherfaehigkeit_kwh_k"] * (waerme_kw + u.gewinne_kw[t] - P["ua_kw_k"] * (raum_c - u.aussen_c[t]))


def thermostat(u: Umgebung, soll_c: float, start: Zustand = Zustand(), grenze_kw: np.ndarray | None = None) -> Betrieb:
    """Referenz „wie geplant“: hält ``soll_c``, lädt Warmwasser nach, sobald der Speicher halb leer ist."""
    n, voll = len(u.aussen_c), P["wasserspeicher_kwh"]
    strom, stab, ww, an = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
    raum, wasser = np.zeros(n + 1), np.zeros(n + 1)
    raum[0] = soll_c if start.raum_c is None else start.raum_c
    wasser[0] = voll / 2 if start.wasser_kwh is None else start.wasser_kwh
    grenze = np.full(n, np.inf) if grenze_kw is None else grenze_kw
    vor, zuletzt = start.lief
    laedt = False
    for t in range(n):
        muss_an, muss_aus = zuletzt > vor, zuletzt < vor           # 30 min Mindestlaufzeit und Mindeststillstand
        laedt = laedt or wasser[t] < voll / 2
        frei = (voll - wasser[t]) / DT_H + u.zapfung_kw[t]
        fehlt = (soll_c - raum_danach(raum[t], 0, u, t)) * P["speicherfaehigkeit_kwh_k"] / DT_H
        q = q_ww = 0.0
        if not muss_aus and laedt and frei >= u.q_min[t]:
            q_ww = min(u.q_max_ww[t], frei, grenze[t] * u.cop_ww[t])
            if not zuletzt:         # auf zwei Viertelstunden verteilen, sonst müsste sie danach 15 min heizen (Mindestlaufzeit)
                q_ww = min(q_ww, max(frei / 2, u.q_min[t]))
            strom[t] = ww[t] = q_ww / u.cop_ww[t]
        elif not muss_aus and (fehlt > 0 or muss_an):
            q = min(max(fehlt, u.q_min[t]), u.q_max[t], grenze[t] * u.cop[t])
            stab[t] = min(max(fehlt - q, 0), P["heizstab_kw"], max(grenze[t] - q / u.cop[t], 0))
            strom[t] = q / u.cop[t] + stab[t]
        an[t] = q > 0 or q_ww > 0
        raum[t + 1] = raum_danach(raum[t], q + stab[t], u, t)
        wasser[t + 1] = max(wasser[t] + DT_H * (q_ww - u.zapfung_kw[t]), 0.0)
        laedt = laedt and wasser[t + 1] < voll - u.q_min[t] * DT_H
        vor, zuletzt = zuletzt, int(an[t])
    return Betrieb(strom, stab, ww, raum, wasser, an)


def waermewert_ct(u: Umgebung, soll_c: float, preis_ct: np.ndarray, morgen: np.ndarray) -> tuple[float, float]:
    """Wert je °C Raumtemperatur und je kWh Warmwasser um 24 Uhr: so viel Strom kostet es, sie am Folgetag zu erzeugen.

    Braucht das Haus am Folgetag keine Heizung, ist zusätzliche Raumwärme nichts wert.
    """
    preis = preis_ct[morgen] if np.isfinite(preis_ct[morgen]).any() else preis_ct[~morgen]
    preis = max(float(np.nanmean(preis)), 0.0)
    heizt = np.mean(P["ua_kw_k"] * (soll_c - u.aussen_c[morgen]) - u.gewinne_kw[morgen]) > 0
    return (P["speicherfaehigkeit_kwh_k"] * preis / float(u.cop[morgen].mean()) if heizt else 0.0,
            preis / float(u.cop_ww[morgen].mean()))


@dataclass
class Auftrag:
    """Alles, was die Optimierung über die Wärmepumpe wissen muss."""
    wp: Waermepumpe
    u: Umgebung
    start: Zustand
    n_plan: int                             # So weit wird geplant: bis zum Folgetag oder, ohne Preise dafür, bis 24 Uhr
    n_heute: int                            # Danach gelten vereinfachte Regeln: Der Folgetag wird ohnehin neu geplant


STRAFE_CT = 500.0       # je °C oder kWh Unterschreitung und Viertelstunde: Komfort geht vor Kosten


def variablen(m, a: Auftrag) -> tuple[list, object, Callable]:
    """Ergänzt das MILP. Liefert Strom je Viertelstunde, Strafkosten und eine Funktion, die den Fahrplan ausliest."""
    import pulp
    u, n, voll = a.u, a.n_plan, float(P["wasserspeicher_kwh"])
    raum: list = [a.wp.soll if a.start.raum_c is None else a.start.raum_c]
    wasser: list = [voll / 2 if a.start.wasser_kwh is None else min(a.start.wasser_kwh, voll)]
    strom, stab, ww, an, strafe = [], [], [], [], []
    k, ua = DT_H / float(P["speicherfaehigkeit_kwh_k"]), float(P["ua_kw_k"])
    ohne_heizung = raum[0]
    for t in range(n):
        art = pulp.LpBinary if t < a.n_heute else pulp.LpContinuous
        h, w = pulp.LpVariable(f"wp_h_{t}", 0, 1, art), pulp.LpVariable(f"wp_w_{t}", 0, 1, art)
        ohne_heizung = raum_danach(ohne_heizung, 0, u, t)
        if ohne_heizung > a.wp.t_max and t >= 2:    # auch ganz ohne Heizung zu warm: Heizen von vornherein ausschließen
            h.upBound = 0
        q, qw = pulp.LpVariable(f"wp_q_{t}", 0), pulp.LpVariable(f"wp_qw_{t}", 0)
        r = pulp.LpVariable(f"wp_r_{t}", 0)
        zu_kalt, zu_warm, zu_leer = (pulp.LpVariable(f"wp_{s}_{t}", 0) for s in ("kalt", "warm", "leer"))
        m += h + w <= 1, f"WP_eine_Aufgabe_{t}"
        m += q >= float(u.q_min[t]) * h, f"WP_Qmin_{t}"
        m += q <= float(u.q_max[t]) * h, f"WP_Qmax_{t}"
        m += qw >= float(u.q_min[t]) * w, f"WP_QWmin_{t}"
        m += qw <= float(u.q_max_ww[t]) * w, f"WP_QWmax_{t}"
        m += r <= float(P["heizstab_kw"]) * h, f"WP_Heizstab_{t}"
        t_neu, s_neu = pulp.LpVariable(f"wp_raum_{t + 1}"), pulp.LpVariable(f"wp_wasser_{t + 1}", 0, voll)
        m += t_neu == (1 - k * ua) * raum[-1] + k * (q + r) + k * float(u.gewinne_kw[t] + ua * u.aussen_c[t]), f"WP_Raum_{t}"
        m += s_neu == wasser[-1] + DT_H * (qw - float(u.zapfung_kw[t])) + zu_leer, f"WP_Wasser_{t}"
        m += t_neu >= a.wp.t_min - zu_kalt, f"WP_kalt_{t}"
        m += t_neu <= a.wp.t_max + 30 * (1 - h) + zu_warm, f"WP_warm_{t}"
        raum.append(t_neu)
        wasser.append(s_neu)
        ww.append(qw * float(1 / u.cop_ww[t]))
        strom.append(q * float(1 / u.cop[t]) + ww[-1] + r)
        stab.append(r)
        an.append(h + w)
        strafe += [zu_kalt, zu_warm, zu_leer]
    frueher = [*a.start.lief, *an[:a.n_heute + 1]]
    for t in range(2, len(frueher)):                                    # 30 min Laufzeit und Stillstand
        if t == 2:
            if frueher[1] != frueher[0]:
                m += frueher[2] == frueher[1], "WP_Mindestdauer_Vortag"
            continue
        m += frueher[t - 1] - frueher[t - 2] <= frueher[t], f"WP_Mindestlauf_{t}"
        m += frueher[t - 2] - frueher[t - 1] <= 1 - frueher[t], f"WP_Mindestpause_{t}"
    ende_raum, ende_wasser = pulp.LpVariable("wp_ende_raum", 0), pulp.LpVariable("wp_ende_wasser", 0)
    m += raum[-1] >= a.wp.soll - ende_raum, "WP_Ende_Raum"              # sonst kühlt das Haus zum Schluss aus
    m += wasser[-1] >= voll / 2 - ende_wasser, "WP_Ende_Wasser"
    strafe += [ende_raum, ende_wasser]

    def lies() -> Betrieb:
        def w(x) -> np.ndarray:
            werte = [v if isinstance(v, (int, float)) else float(pulp.value(v) or 0) for v in x]
            return np.array(werte + (len(u.aussen_c) + (len(werte) == n + 1) - len(werte)) * [werte[-1] if len(werte) == n + 1 else 0.0])
        return Betrieb(np.maximum(w(strom), 0), np.maximum(w(stab), 0), np.maximum(w(ww), 0), w(raum), np.maximum(w(wasser), 0), w(an))
    ruhe = len(u.aussen_c) - n              # Viertelstunden ohne Plan
    strom += ruhe * [0]
    return strom, STRAFE_CT * pulp.lpSum(strafe), lies
