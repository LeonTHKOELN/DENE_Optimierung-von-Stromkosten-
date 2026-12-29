"""Gesamte Stromkosten eines Tages für den ganzen Haushalt, je Tarif.

Abgrenzung: Haushaltslast von 0 bis 24 Uhr plus alle Geräteläufe, die an diesem Tag geplant sind.
Läuft ein Gerät optimiert erst nach Mitternacht, zählt es trotzdem zu diesem Tag. So ist die
Energiemenge in allen Tarifen gleich.

Mit PV-Anlage werden Haushalt und Geräte zuerst voll zum Strompreis gerechnet. Davon gehen der selbst
verbrauchte PV-Strom (vermiedener Netzbezug) und der Einspeiseerlös als eigene Posten ab. Nutzt ein Gerät
nach Mitternacht PV-Strom des Folgetags, zählen der vermiedene Bezug und der entgangene Erlös zum Tag des Geräts.

Mit Batteriespeicher kommt ein Posten dazu: Netzstrom zum Laden minus vermiedener Netzbezug beim Entladen. Lädt der
Speicher PV-Überschuss, sinkt dafür der Einspeiseerlös. Der Speicher plant über zwei Tage, gezählt wird nur der gewählte
Tag. Strom, der um 24 Uhr im Speicher liegt, wird gutgeschrieben, der Ladestand um 0 Uhr belastet. Beide Werte je kWh
sind Schattenpreise der Optimierung (``optimierung.py``) und gelten auch für „wie geplant“. Geräte, die nach Mitternacht
laufen, zahlen dort ebenfalls den Schattenpreis: Kommt der Strom aus dem Speicher, ist er billiger als Netzstrom.
Geräte vom Vortag, die nach Mitternacht noch laufen, sind schon dem Vortag berechnet. Ihr Strom wird zum selben
Preis wieder abgezogen (Posten Speicher).

Die Wärmepumpe zahlt ihren Strom von 0 bis 24 Uhr. Ist das Haus oder der Warmwasserspeicher um 24 Uhr wärmer als um 0 Uhr,
wird das gutgeschrieben, sonst belastet: mit dem Strom, den die gleiche Wärme am Folgetag zum mittleren Preis kostet.

Für das ganze Jahr zählt dagegen nur, was am Zähler ankommt (``netzkosten_ct``), ohne Bewertung des Ladestands.

Konvention: Kosten in ct brutto.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .auswertung import TagesErgebnis
from .geraete import DT_H
from .waermepumpe import NAME as WAERMEPUMPE
from .waermepumpe import P as WP_PARAMETER

# RheinNetz 2026, Daten-Logbuch Blatt "Dyn.Netzentgelte (RheinNETZ)", netto
NETZ_GRUNDPREIS_EUR_A = 150.0
MODUL1_EUR_A = 95.58               # pauschale Reduzierung; Modul 3 gibt es nur zusammen mit Modul 1
MWST = 0.19
HAUSHALT, FIXKOSTEN = "Haushaltslast", "Fixkosten"
PV_EIGEN, PV_ERLOES, SPEICHER = "PV-Eigenverbrauch", "PV-Einspeisung", "Speicher"


def fixkosten_ct(modul3: bool) -> float:
    """Netz-Grundpreis je Tag. Grundpreis des Lieferanten und Messstellenbetrieb fehlen (nicht im Logbuch)."""
    return (NETZ_GRUNDPREIS_EUR_A - (MODUL1_EUR_A if modul3 else 0)) * (1 + MWST) / 365 * 100


def _ist_tag(erg: TagesErgebnis, tag: pd.Timestamp) -> np.ndarray:
    return np.asarray(erg.index.date == pd.Timestamp(tag).date())


def tagesenergie_kwh(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool = False) -> dict[str, float]:
    """Nur die Wärmepumpe braucht optimiert eine andere Energiemenge als geplant."""
    energie = {HAUSHALT: float(erg.grundlast_kw[_ist_tag(erg, tag)].sum() * DT_H)}
    energie |= {g.name: g.energie_kwh for g in erg.geraete}
    if (wp := erg.wp(optimiert)) is not None:
        energie[WAERMEPUMPE] = float(wp.strom_kw[_ist_tag(erg, tag)].sum() * DT_H)
    return energie


def waermeaenderung_ct(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool) -> float:
    """Wert der Wärme, die um 24 Uhr mehr im Haus und im Warmwasserspeicher ist als um 0 Uhr."""
    wp, n = erg.wp(optimiert), int(_ist_tag(erg, tag).sum())
    raum = np.minimum(wp.raum_c[[0, n]], WP_PARAMETER["raum_max_c"])        # Überwärmung im Sommer ist nichts wert
    return float(erg.waermewert_ct[0] * (raum[1] - raum[0]) + erg.waermewert_ct[1] * (wp.wasser_kwh[n] - wp.wasser_kwh[0]))


def _wp_posten(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, preis_ct: np.ndarray | float) -> dict[str, float]:
    if erg.wp(optimiert) is None:
        return {}
    kosten = np.nansum((preis_ct * erg.wp(optimiert).strom_kw)[_ist_tag(erg, tag)]) * DT_H
    return {WAERMEPUMPE: float(kosten) - waermeaenderung_ct(erg, tag, optimiert)}


def speicher_aus_pv_kw(erg: TagesErgebnis, optimiert: bool) -> np.ndarray:
    """Anteil des Ladens, den der PV-Überschuss deckt. Der Rest kommt aus dem Netz."""
    plan = erg.speicher(optimiert)
    if plan is None or erg.pv_kw is None:
        return np.zeros(len(erg.grundlast_kw))
    ueberschuss = np.maximum(erg.pv(optimiert) - erg.basis_kw(optimiert) - sum(erg.lastgang_kw(optimiert).values()), 0)
    return np.minimum(plan.laden_kw, ueberschuss)


def restwert_ct(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool) -> float:
    """Wert des Ladestands um 24 Uhr minus Wert des Ladestands um 0 Uhr."""
    plan, (wert_0, wert_24) = erg.speicher(optimiert), erg.speicherwert_ct
    return float(wert_24 * plan.ladestand_kwh[int(_ist_tag(erg, tag).sum())] - wert_0 * plan.ladestand_kwh[0])


def _speicher_posten(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, preis_ct: np.ndarray | float) -> dict[str, float]:
    plan = erg.speicher(optimiert)
    if plan is None:
        return {}
    netzladen = plan.laden_kw - speicher_aus_pv_kw(erg, optimiert)
    kosten = np.nansum((preis_ct * (netzladen - plan.entladen_kw))[_ist_tag(erg, tag)]) * DT_H
    return {SPEICHER: float(kosten) - restwert_ct(erg, tag, optimiert) + _nach_mitternacht_ct(erg, tag, optimiert, preis_ct)
            + _vom_vortag_ct(erg, tag, optimiert, preis_ct)}


def _nach_mitternacht_ct(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, preis_ct: np.ndarray | float) -> float:
    """Korrektur für Geräte nach Mitternacht: Schattenpreis statt Netzpreis (abzüglich PV-Anteil)."""
    if erg.lastwert_ct is None:
        return 0.0
    geraete = np.where(_ist_tag(erg, tag), 0.0, sum(erg.lastgang_kw(optimiert).values()))
    bisher = preis_ct * geraete
    if erg.pv_kw is not None:
        pv, basis = erg.pv(optimiert), erg.basis_kw(optimiert)
        eigen = np.minimum(basis + geraete, pv) - np.minimum(basis, pv)
        bisher = bisher - (preis_ct - erg.verguetung_ct) * eigen
    return float(np.nansum(erg.lastwert_ct * geraete - bisher) * DT_H)      # nan: Folgetag ohne Preise


def _vom_vortag_ct(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, preis_ct: np.ndarray | float) -> float:
    """Geräte vom Vortag: Netzpreis minus Schattenpreis, damit ihr Strom diesen Tag weder belastet noch entlastet."""
    if erg.vortag_kw is None or erg.lastwert_ct is None:
        return 0.0
    return float(np.nansum((((preis_ct - erg.lastwert_ct) * erg.vortag_kw[optimiert])[_ist_tag(erg, tag)])) * DT_H)


def netzkosten_ct(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool) -> float:
    """Was der Zähler am Kalendertag misst: Netzbezug x Preis minus Einspeisevergütung, ohne Fixkosten."""
    bezug, einspeisung = erg.netz_kw(optimiert)
    kosten = erg.preis_ct * bezug - (erg.verguetung_ct * einspeisung if erg.verguetung_ct is not None else 0)
    return float(np.nansum(kosten[_ist_tag(erg, tag)]) * DT_H)


def pv_bilanz_kw(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool) -> tuple[np.ndarray, np.ndarray]:
    """Direkter Eigenverbrauch und Einspeisung in kW, die zum Tag zählen. PV-Strom deckt zuerst den Verbrauch im
    Haus, dann lädt er den Speicher.

    Am Folgetag zählt nur die Änderung durch Geräteläufe: mehr Eigenverbrauch, weniger Einspeisung.
    """
    pv = erg.pv(optimiert)
    basis = erg.basis_kw(optimiert)
    last = basis + sum(erg.lastgang_kw(optimiert).values())
    eigen, eigen_ohne = np.minimum(last, pv), np.minimum(basis, pv)
    heute = _ist_tag(erg, tag)
    return np.where(heute, eigen, eigen - eigen_ohne), np.where(heute, pv - eigen - speicher_aus_pv_kw(erg, optimiert), eigen_ohne - eigen)


def _pv_posten(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, preis_ct: np.ndarray | float) -> dict[str, float]:
    if erg.pv_kw is None:
        return {}
    eigen, einspeisung = pv_bilanz_kw(erg, tag, optimiert)
    return {PV_EIGEN: -float(np.nansum(preis_ct * eigen) * DT_H),
            PV_ERLOES: -float(np.sum(erg.verguetung_ct * einspeisung) * DT_H)}


def kosten_festpreis(erg: TagesErgebnis, tag: pd.Timestamp, festpreis_ct: float, optimiert: bool = False) -> dict[str, float]:
    """Im Festpreis ist der Grundpreis anteilig enthalten, deshalb keine eigenen Fixkosten."""
    return ({name: kwh * festpreis_ct for name, kwh in tagesenergie_kwh(erg, tag, optimiert).items()}
            | _wp_posten(erg, tag, optimiert, festpreis_ct)
            | _pv_posten(erg, tag, optimiert, festpreis_ct) | _speicher_posten(erg, tag, optimiert, festpreis_ct))


def kosten_dynamisch(erg: TagesErgebnis, tag: pd.Timestamp, optimiert: bool, fix_ct: float) -> dict[str, float]:
    heute = _ist_tag(erg, tag)
    haushalt = float((erg.grundlast_kw * erg.preis_ct)[heute].sum() * DT_H)
    return ({HAUSHALT: haushalt} | erg.kosten_ct(optimiert) | _wp_posten(erg, tag, optimiert, erg.preis_ct) | _pv_posten(erg, tag, optimiert, erg.preis_ct)
            | _speicher_posten(erg, tag, optimiert, erg.preis_ct)
            | {FIXKOSTEN: fix_ct})


def geraete_mit_pv(erg: TagesErgebnis, optimiert: bool) -> dict[str, tuple[float, float]]:
    """Je Gerät (Kosten in ct, PV-Anteil in kWh). PV-Strom wird in jeder Viertelstunde nach Leistung aufgeteilt.

    Kosten = Netzanteil x Strompreis + PV-Anteil x entgangene Einspeisevergütung.
    """
    geraete = erg.lastgang_kw(optimiert)
    last = erg.basis_kw(optimiert) + sum(geraete.values())
    anteil = np.divide(np.minimum(last, erg.pv(optimiert)), last, out=np.zeros_like(last), where=last > 0)
    return {name: (float(np.nansum(p * ((1 - anteil) * erg.preis_ct + anteil * erg.verguetung_ct)) * DT_H),
                   float(np.sum(p * anteil) * DT_H)) for name, p in geraete.items()}
