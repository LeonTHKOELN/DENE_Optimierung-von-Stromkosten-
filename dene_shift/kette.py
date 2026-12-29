"""Verkettung der Tage mit Batteriespeicher.

Am 01.01. steht der Speicher an der unteren Ladegrenze (ohne Angabe: leer). Geplant wird immer über Tag und Folgetag, übernommen wird nur der erste Tag. Sein
Ladestand um 24 Uhr ist der feste Startwert des nächsten Tages. Läuft ein Gerät erst nach Mitternacht, gehört seine Last
zum nächsten Tag. So kann der Speicher keinen Strom nutzen, der erst später geladen wird. Strom, der am Ende des Folgetags
noch im Speicher wäre, zählt bei der Planung mit dem mittleren Strompreis (``optimierung.py``).

Jeder Tarif hat eine eigene Kette, weil der Speicher je nach Preis anders arbeitet.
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


@dataclass
class Kette:
    """Rechnet die Tage ab dem 01.01. der Reihe nach und merkt sich den Startwert jedes Tages.

    ``geraete``: Funktion Tag -> Geräte, die an diesem Tag laufen. ``optionen``: weitere Argumente für ``tag_konkret``.
    """
    preis: pd.Series
    last_kw: pd.Series
    geraete: Callable[[pd.Timestamp], list[Geraet]]
    optionen: dict
    starts: list[Uebertrag] = field(default_factory=lambda: [Uebertrag()])     # Eintrag i: Startwert des Tages i (0 = 01.01.)

    def rechne_tag(self, tag: pd.Timestamp) -> TagesErgebnis:
        """Plant ``tag``. Alle Vortage müssen gerechnet sein."""
        i = tag.day_of_year - 1
        erg = tag_konkret(self.preis, self.last_kw, self.geraete(tag), tag, vortag=self.starts[i], bewerten=False, **self.optionen)
        if i + 1 == len(self.starts):
            self.starts.append(erg.uebertrag(int((erg.index.date == tag.date()).sum())))
        return erg

    def start(self, tag: pd.Timestamp, fortschritt: Callable[[], None] | None = None) -> Uebertrag:
        """Startwert für ``tag``. Rechnet nur die Tage, die noch fehlen."""
        i = tag.day_of_year - 1
        while len(self.starts) <= i:
            self.rechne_tag(pd.Timestamp(tag.year, 1, 1) + pd.Timedelta(days=len(self.starts) - 1))
            if fortschritt:
                fortschritt()
        return self.starts[i]

    def fehlende_tage(self, tag: pd.Timestamp) -> int:
        return max(tag.day_of_year - len(self.starts), 0)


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
