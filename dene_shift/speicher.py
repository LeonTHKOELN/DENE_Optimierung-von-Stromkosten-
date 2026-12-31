"""Batteriespeicher: Parameter, Ladestand und Betrieb ohne Preissteuerung.

    E[t+1] = E[t] + (eta · Laden[t] - Entladen[t] / eta) · Δt        untere <= E <= obere Ladegrenze

``eta`` ist die Wurzel des Gesamtwirkungsgrads (Verluste je zur Hälfte beim Laden und Entladen). Leistungen
gelten auf der Wechselstromseite, also so, wie sie der Zähler sieht.

Festlegungen
    - Der Speicher lädt nur PV-Überschuss (wie Stute et al. 2024, S. 7). Laden aus dem Netz ist eine Option (``netzladen``).
    - Solange PV-Überschuss da ist, lädt er immer so viel wie möglich, bis er voll ist (``optimierung.py``).
    - Der Speicher speist nie ins Netz ein, er versorgt nur das Haus (wie Stute et al. 2024, Fußnote 6).
    - Der Ladestand bleibt zwischen unterer und oberer Ladegrenze (``min_kwh``, ``max_kwh``), ohne Angabe zwischen 0 und
      der nutzbaren Kapazität. Die Leistung hängt weiter von der Kapazität ab.
    - Die Tage sind verkettet (``kette.py``): Am 01.01. steht er an der unteren Ladegrenze, danach beginnt jeder Tag mit dem Ladestand,
      mit dem der Vortag endet. Er plant über Tag und Folgetag, übernommen wird nur der erste Tag.
      Ohne Verkettung (Aufruf ohne Startwert) gilt: am Ende so voll wie am Anfang, Höhe frei.
      Fehlen Börsenpreise für den Folgetag, plant er nur den gewählten Tag.
    - Strom, der um 24 Uhr mehr oder weniger im Speicher ist als um 0 Uhr, wird dem gewählten Tag gutgeschrieben
      oder belastet (``tageskosten.py``).
    - Selbstentladung, Standby-Verbrauch, Alterung und Anschaffungskosten sind nicht enthalten.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .geraete import DT_H

_P = pd.read_csv(Path(__file__).resolve().parents[1] / "daten" / "speicher_parameter.csv", sep=";").set_index("parameter")["wert"]
KAPAZITAET_KWH, C_RATE, WIRKUNGSGRAD_GESAMT = float(_P["kapazitaet_kwh"]), float(_P["c_rate"]), float(_P["wirkungsgrad"])


@dataclass(frozen=True)
class Speicher:
    kapazitaet_kwh: float = KAPAZITAET_KWH      # nutzbar
    leistung_kw: float = KAPAZITAET_KWH * C_RATE
    wirkungsgrad: float = WIRKUNGSGRAD_GESAMT   # Laden und Entladen zusammen
    netzladen: bool = False                     # darf die Optimierung auch mit Netzstrom laden?
    min_kwh: float = 0.0                        # untere Ladegrenze: so viel bleibt immer im Speicher
    max_kwh: float | None = None                # obere Ladegrenze, None = nutzbare Kapazität

    def __post_init__(self) -> None:
        if self.kapazitaet_kwh < 0 or self.leistung_kw < 0 or not 0 < self.wirkungsgrad <= 1:
            raise ValueError("Speicher: Kapazität und Leistung >= 0, Wirkungsgrad zwischen 0 und 1")
        if not 0 <= self.min_kwh <= self.obergrenze_kwh <= self.kapazitaet_kwh:
            raise ValueError("Speicher: 0 <= untere Ladegrenze <= obere Ladegrenze <= Kapazität")

    @property
    def obergrenze_kwh(self) -> float:
        return self.kapazitaet_kwh if self.max_kwh is None else self.max_kwh

    def begrenze(self, stand_kwh: float) -> float:
        """Ladestand innerhalb der Ladegrenzen. Greift nur am 01.01., weil die Kette dort mit 0 kWh beginnt."""
        return min(max(stand_kwh, self.min_kwh), self.obergrenze_kwh)

    @property
    def eta(self) -> float:
        return self.wirkungsgrad ** 0.5


@dataclass
class Fahrplan:
    """Betrieb des Speichers. Leistungen in kW je Viertelstunde, Ladestand in kWh am Anfang jeder Viertelstunde."""
    laden_kw: np.ndarray
    entladen_kw: np.ndarray
    ladestand_kwh: np.ndarray       # ein Wert mehr als Viertelstunden (Ende)


def eigenverbrauch(speicher: Speicher, last_kw: np.ndarray, pv_kw: np.ndarray, n: int,
                   start_kwh: float | None = None) -> Fahrplan:
    """Referenz „wie geplant“: Überschuss laden, bei Bedarf entladen, ohne Blick auf den Strompreis.

    Der Zeitraum (``n`` Viertelstunden) wird so lange wiederholt, bis der Ladestand am Ende gleich dem am Anfang ist.
    Mit ``start_kwh`` (Ladestand vom Vortag) wird er einmal durchlaufen.
    """
    eta, start = speicher.eta, speicher.begrenze(start_kwh or 0.0)
    differenz = np.asarray(pv_kw, float) - np.asarray(last_kw, float)
    for _ in range(100):
        laden, entladen = np.zeros(len(differenz)), np.zeros(len(differenz))
        stand = np.full(len(differenz) + 1, start)
        for t in range(n):
            if differenz[t] > 0:
                laden[t] = min(differenz[t], speicher.leistung_kw, (speicher.obergrenze_kwh - stand[t]) / (eta * DT_H))
            else:
                entladen[t] = min(-differenz[t], speicher.leistung_kw, (stand[t] - speicher.min_kwh) * eta / DT_H)
            stand[t + 1] = stand[t] + (eta * laden[t] - entladen[t] / eta) * DT_H
        stand[n:] = stand[n]
        if start_kwh is not None or abs(stand[n] - start) < 1e-9:
            break
        start = float(stand[n])
    return Fahrplan(laden, entladen, stand)
