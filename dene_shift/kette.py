"""Verkettung der Tage mit Batteriespeicher.

Am 01.01. steht der Speicher an der unteren Ladegrenze (ohne Angabe: leer). Geplant wird immer über Tag und Folgetag, übernommen wird nur der erste Tag. Sein
Ladestand um 24 Uhr ist der feste Startwert des nächsten Tages. Läuft ein Gerät erst nach Mitternacht, gehört seine Last
zum nächsten Tag. So kann der Speicher keinen Strom nutzen, der erst später geladen wird. Strom, der am Ende des Folgetags
noch im Speicher wäre, zählt bei der Planung mit dem mittleren Strompreis (``optimierung.py``).

Jeder Tarif hat eine eigene Kette, weil der Speicher je nach Preis anders arbeitet.

Mit Wärmepumpe werden genauso Raumtemperatur und Warmwasser weitergegeben. Ein Tag dauert dann einige Sekunden. Die Kette
beginnt deshalb nicht am 01.01., sondern mindestens sieben Tage vor dem gewählten Tag (``vorlauf_beginn``). Das Haus kühlt
in rund zwei Tagen aus, der Startwert spielt danach kaum noch eine Rolle.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from os import cpu_count
from queue import Empty, Queue

import pandas as pd

from .auswertung import TagesErgebnis, Uebertrag, tag_konkret
from .geraete import Geraet


VORLAUF_TAGE = 7


def vorlauf_beginn(tag: pd.Timestamp) -> pd.Timestamp:
    """Erster Tag der Kette mit Wärmepumpe: 7 bis 13 Tage vor ``tag``. Alle Tage einer Woche teilen sich eine Kette."""
    neujahr = pd.Timestamp(tag.year, 1, 1)
    woche = (tag - neujahr).days // VORLAUF_TAGE
    return neujahr + pd.Timedelta(days=max(woche - 1, 0) * VORLAUF_TAGE)


@dataclass
class Kette:
    """Rechnet die Tage ab dem 01.01. (oder ``beginn``) der Reihe nach und merkt sich den Startwert jedes Tages.

    ``geraete``: Funktion Tag -> Geräte, die an diesem Tag laufen. ``optionen``: weitere Argumente für ``tag_konkret``.
    """
    preis: pd.Series
    last_kw: pd.Series
    geraete: Callable[[pd.Timestamp], list[Geraet]]
    optionen: dict
    starts: list[Uebertrag] = field(default_factory=lambda: [Uebertrag()])     # Eintrag i: Startwert des Tages i (0 = erster Tag)
    beginn: pd.Timestamp | None = None

    def _nummer(self, tag: pd.Timestamp) -> int:
        return (tag - (self.beginn if self.beginn is not None else pd.Timestamp(tag.year, 1, 1))).days

    def rechne_tag(self, tag: pd.Timestamp) -> TagesErgebnis:
        """Plant ``tag``. Alle Vortage müssen gerechnet sein."""
        i = self._nummer(tag)
        erg = tag_konkret(self.preis, self.last_kw, self.geraete(tag), tag, vortag=self.starts[i], bewerten=False, **self.optionen)
        if i + 1 == len(self.starts):
            self.starts.append(erg.uebertrag(int((erg.index.date == tag.date()).sum())))
        return erg

    def start(self, tag: pd.Timestamp, fortschritt: Callable[[], None] | None = None) -> Uebertrag:
        """Startwert für ``tag``. Rechnet nur die Tage, die noch fehlen."""
        i = self._nummer(tag)
        while len(self.starts) <= i:
            self.rechne_tag(tag - pd.Timedelta(days=i - len(self.starts) + 1))
            if fortschritt:
                fortschritt()
        return self.starts[i]

    def fehlende_tage(self, tag: pd.Timestamp) -> int:
        return max(self._nummer(tag) + 1 - len(self.starts), 0)


def parallel(aufgaben: list[Callable[[Callable[[], None]], object]], schritte: int,
             fortschritt: Callable[[float], None] | None = None) -> list:
    """Führt ``aufgaben`` gleichzeitig aus. Jede bekommt eine Funktion, die sie nach jedem Schritt aufruft.

    ``fortschritt`` (Anteil 0 bis 1) läuft im aufrufenden Thread, weil Streamlit nur dort die Sitzung kennt.
    """
    zaehler: Queue[None] = Queue()
    with ThreadPoolExecutor(max_workers=cpu_count() or 2) as pool:
        laufend = [pool.submit(a, lambda: zaehler.put(None)) for a in aufgaben]
        erledigt = 0
        while erledigt < schritte and not all(a.done() for a in laufend):
            try:
                zaehler.get(timeout=0.5)
            except Empty:
                continue
            erledigt += 1
            if fortschritt:
                fortschritt(erledigt / schritte)
        return [a.result() for a in laufend]
