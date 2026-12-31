"""Gemeinsame Optimierung aller Geräte als MILP (PuLP 2.x mit mitgeliefertem CBC-Solver).

Zeitdiskret, Δt = 15 min, Horizont = übergebene Preise (in der App: Tag + Folgetag = 192 Schritte).

Entscheidungsvariablen
    y[g, s] ∈ {0, 1}   Gerät g (fester Lastblock, nicht unterbrechbar) startet in Viertelstunde s
    p[t]    ∈ {0} ∪ [P_min, P]   Ladeleistung E-Auto in Viertelstunde t (nur bei ``eauto_flexibel``)
    z[t]    ∈ {0, 1}   E-Auto lädt die ganze Viertelstunde t (nur wenn P_min > 0)
    r[t]    ∈ {0, 1}   Rest-Viertelstunde: Ladung endet mittendrin, Mittelwert darf unter P_min liegen

Zielfunktion
    min Σ_t preis[t] · (Last aller Geräte)[t] · Δt                      [ct]

Nebenbedingungen
    Σ_s y[g, s] = 1                         jedes Blockgerät startet genau einmal im Fenster
    Σ_t p[t] · Δt = E_Auto                  E-Auto bekommt die nötige Energie im Fenster
    P_min · z[t] ≤ p[t] ≤ P · (z[t] + r[t])   Mindestladeleistung (6 A je Phase)
    Σ_t r[t] ≤ 1                            höchstens eine Rest-Viertelstunde
    Grundlast[t] + Σ Geräte[t] ≤ Grenze     optionale Leistungsgrenze (Hausanschluss)
    Σ SteuVE[t] ≤ Deckel[t]                 optionale Dimmung nach § 14a EnWG (nur SteuVE)

Mit PV-Anlage (``pv_kw``) zählt der Austausch mit dem Netz statt der Last:

    Grundlast[t] + Σ Geräte[t] - PV[t] = b[t] - e[t]      Energiebilanz (b Netzbezug, e Einspeisung, >= 0)
    min Σ_t (preis[t] · b[t] - verguetung[t] · e[t]) · Δt
    b[t] ≤ Grenze                                          Hausanschluss
    b[t] ≤ M · u[t],  e[t] ≤ PV[t] · (1 - u[t])            nur wo preis[t] ≤ verguetung[t]

PV-Strom deckt also immer zuerst den Verbrauch im Haus, nur der Überschuss wird eingespeist. Bei negativem
Endpreis ist die Anlage abgeregelt (``pv.abregeln``, vorab in ``auswertung.py``). Die
Binärvariable u verhindert gleichzeitigen Bezug und Einspeisung. Nötig ist sie nur, wo Netzstrom nicht
teurer ist als die Vergütung; sonst wäre beides zugleich ohnehin unwirtschaftlich.

Mit Batteriespeicher (``speicher.py``) steht in derselben Bilanz links zusätzlich + l[t] - d[t] (Laden, Entladen):

    E[t+1] = E[t] + (eta · l[t] - d[t] / eta) · Δt,   untere ≤ E[t] ≤ obere Ladegrenze,   E[Ende] = E[Anfang]
    l[t] ≤ P · (1 - x[t]),  d[t] ≤ P · x[t],  e[t] ≤ PV[t] · (1 - x[t])       x[t] ∈ {0, 1}: entlädt

Wer entlädt, speist nicht ein: Speicherstrom bleibt im Haus. Ohne ``netzladen`` gilt zusätzlich b[t] ≤ M · x[t]: Solange
der Speicher lädt, gibt es keinen Netzbezug, er bekommt also nur PV-Überschuss. Mit ``netzladen`` darf er auch Netzstrom
laden, außer während einer § 14a-Dimmung: Dort gilt b[t] ≤ M · x[t] ebenfalls, damit Wallbox und Speicher denselben
PV-Überschuss nicht doppelt nutzen. Bei negativem Endpreis wählt das Modell mit Speicher selbst, wie viel PV-Leistung es
nutzt (0 bis PV[t]), statt die Anlage immer ganz abzuregeln.

Der Wert des Stroms, der um Mitternacht im Speicher ist, ist der Schattenpreis der Ladestandsgleichung: So viele ct spart
eine zusätzliche kWh am Folgetag. Dazu werden alle Ja/Nein-Entscheidungen festgehalten und das Problem noch einmal als
lineares Programm gelöst.

Regel „erst selbst verbrauchen, dann speichern“ (nur mit PV und Speicher): In jeder Viertelstunde deckt PV-Strom zuerst
Haushalt und Geräte, nur der Überschuss lädt den Speicher (b[t] ≤ M · x[t]). Außerdem darf ein Haushaltsgerät nur starten,
wenn der PV-Überschuss für sein ganzes Programm reicht. Gibt es im Zeitfenster keine solche Startzeit, sind alle erlaubt.

Regel „immer vollladen“: Solange PV-Überschuss da ist, lädt der Speicher so viel wie möglich. Eingespeist oder abgeregelt wird
nur, was er nicht aufnehmen kann. Sonst würde das Modell nur so viel laden, wie es für den genau bekannten Verbrauch der
nächsten Stunden braucht, und den Rest verkaufen. In Wirklichkeit ist dieser Verbrauch nicht bekannt.

    e[t] ≤ PV[t] · (a[t] + c[t]),  l[t] ≥ P · a[t],  E[t+1] ≥ obere Ladegrenze · c[t]
    a[t] ∈ {0, 1}: lädt mit voller Leistung,  c[t] ∈ {0, 1}: am Ende der Viertelstunde voll

Verkettung (``start_kwh``): Statt E[Ende] = E[Anfang] ist E[Anfang] fest vorgegeben, nämlich der Ladestand vom Vortag.
E[Ende] ist frei. Jede übrige kWh zählt in der Zielfunktion mit dem mittleren Strompreis beider Tage mal eta, also so viel,
wie sie später im Mittel an Netzbezug spart. Siehe ``kette.py``.

Mit Wärmepumpe (``waermepumpe.py``) kommen Raumtemperatur und Warmwasserspeicher als Zustände dazu. Ihr Strom ist eine
weitere Last in derselben Bilanz. PV und Speicher können ihn also decken, und die § 14a-Dimmung gilt für sie mit.
Ganzzahlig ist ihr Betrieb nur am gewählten Tag. Der Folgetag wird vereinfacht geplant, weil er am nächsten Tag neu geplant wird.

Der § 14a-Deckel begrenzt den NETZBEZUG der SteuVE. Der selbst gedeckte Anteil (PV-Überschuss nach der
Haushaltslast) wird in ``auswertung.py`` auf den Deckel aufgeschlagen.

Ohne Leistungsgrenze und mit E-Auto als Block liefert das Modell dieselben Kosten wie die
Enumeration in ``geraete.bester_start`` (Validierungstest).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pulp

from .geraete import DT_H, Geraet
from .speicher import Fahrplan, Speicher
from .waermepumpe import ANSCHLUSS_KW, Auftrag, Betrieb, variablen
from .waermepumpe import NAME as WAERMEPUMPE

VOLL_TOLERANZ_KWH = 0.001      # genau „voll“ hält der Solver vereinzelt für unlösbar (02.07.2026 beim Festpreis)
STEUVE = {"E-Auto", WAERMEPUMPE}     # § 14a gilt für Wallbox, Wärmepumpe, Klima, Speicher (> 4,2 kW), nicht für Haushaltsgeräte


@dataclass
class Fenster:
    """Zulässiger Zeitraum je Gerät (Indizes im Preis-Array, Ende exklusiv)."""
    start: int
    ende: int


@dataclass
class OptErgebnis:
    status: str                       # "Optimal", "Infeasible", …
    last_kw: dict[str, np.ndarray]    # optimierter Lastgang je Gerät
    kosten_ct: dict[str, float]       # Kosten je Gerät
    speicher: Fahrplan | None = None  # nur mit Batteriespeicher
    speicherwert_ct: tuple[float, float] = (0.0, 0.0)   # Wert je kWh im Speicher um 0 Uhr und um 24 Uhr
    lastwert_ct: np.ndarray | None = None               # Kosten einer zusätzlichen kWh Last je Viertelstunde
    pv_kw: np.ndarray | None = None                     # genutzte PV-Leistung, nur mit Speicher
    waermepumpe: Betrieb | None = None


def _netzbilanz(m: pulp.LpProblem, preis: np.ndarray, last_ausdruck: dict[str, list], geraete: list[Geraet],
                grundlast_kw: np.ndarray, pv_kw: np.ndarray, verguetung_ct: np.ndarray,
                grenze_kw: float | None, laden: dict[int, tuple],
                speicher: list[tuple] | None = None, speicher_kw: float = 0.0,
                netzladen: np.ndarray | None = None, stand: list | None = None,
                batterie: Speicher | None = None) -> dict[int, pulp.LpVariable]:
    """Zielfunktion und Energiebilanz am Hausanschluss mit PV-Anlage. Siehe Moduldocstring."""
    kosten, pv_wahl = [], {}
    sicher_kwh, laufen, vorher = 0.0, set(), None       # nur für „immer vollladen“
    leistung, energie = ({g.name: w(g) for g in geraete} for w in (lambda g: g.hoechstleistung_kw, lambda g: g.energie_kwh))
    pmax_geraete = sum(g.hoechstleistung_kw for g in geraete) + (ANSCHLUSS_KW if WAERMEPUMPE in last_ausdruck else 0)
    for t in range(len(preis)):
        l_sp, d_sp, x_sp = speicher[t] if speicher else (0, 0, None)
        bezug = pulp.LpVariable(f"b_{t}", 0, grenze_kw)
        einspeisung = pulp.LpVariable(f"e_{t}", 0, float(pv_kw[t]))
        last = pulp.lpSum(l[t] for l in last_ausdruck.values())
        pv = float(pv_kw[t])
        if speicher and pv > 0 and preis[t] < 0:
            pv = pv_wahl[t] = pulp.LpVariable(f"pv_{t}", 0, pv)
        m += last + l_sp - d_sp + float(grundlast_kw[t]) - pv == bezug - einspeisung, f"Bilanz_{t}"
        if x_sp is not None and pv_kw[t] > 0:
            m += einspeisung <= float(pv_kw[t]) * (1 - x_sp), f"Kein_Speicherstrom_ins_Netz_{t}"
        if x_sp is not None and pv_kw[t] > grundlast_kw[t]:         # Regel „immer vollladen“, siehe Moduldocstring
            voll, volle_leistung = pulp.LpVariable(f"c_{t}", cat="Binary"), 0
            if pv_kw[t] - grundlast_kw[t] >= speicher_kw:           # sonst reicht der Überschuss nie für volle Leistung
                volle_leistung = pulp.LpVariable(f"a_{t}", cat="Binary")
                m += l_sp >= speicher_kw * volle_leistung, f"Volle_Ladeleistung_{t}"
            m += stand[t + 1] >= (batterie.obergrenze_kwh - VOLL_TOLERANZ_KWH) * voll, f"Speicher_voll_{t}"
            # Verschärfungen: ändern keine zulässige Lösung, verkürzen aber die Rechenzeit deutlich. Reicht der Überschuss auch
            # für alle Geräte, die jetzt laufen könnten, kann der Speicher nicht entladen: Einmal voll, bleibt er voll.
            ueber = float(pv_kw[t] - grundlast_kw[t])
            moeglich = {name for name, l in last_ausdruck.items() if not isinstance(l[t], int)}
            if ueber >= sum(leistung.get(name, ANSCHLUSS_KW) for name in moeglich):
                if vorher is not None:
                    m += voll >= vorher, f"Bleibt_voll_{t}"
                # Mindestens geladen seit Beginn dieses Zeitraums, wenn alle Geräte ihren ganzen Strom gerade jetzt brauchen
                sicher_kwh, laufen, vorher = sicher_kwh + DT_H * min(ueber, speicher_kw), laufen | moeglich, voll
                rest = sicher_kwh - sum(energie.get(name, np.inf) for name in laufen)
                if rest * batterie.eta > batterie.obergrenze_kwh - batterie.min_kwh + 0.05:
                    voll.lowBound = 1
            else:
                sicher_kwh, laufen, vorher = 0.0, set(), None
            nicht_genutzt = einspeisung + (float(pv_kw[t]) - pv if t in pv_wahl else 0)
            m += nicht_genutzt <= float(pv_kw[t]) * (volle_leistung + voll), f"Erst_vollladen_{t}"
        else:
            sicher_kwh, laufen, vorher = 0.0, set(), None
        if x_sp is not None and not netzladen[t]:
            m += bezug <= float(grundlast_kw[t] + pmax_geraete) * x_sp, f"Kein_Netzladen_{t}"
        if pv_kw[t] > 0 and preis[t] <= verguetung_ct[t] + 1e-9:
            u = pulp.LpVariable(f"u_{t}", cat="Binary")
            m += bezug <= float(grundlast_kw[t] + pmax_geraete + speicher_kw) * u, f"Nur_Bezug_{t}"
            m += einspeisung <= float(pv_kw[t]) * (1 - u), f"Nur_Einspeisung_{t}"
        ueberschuss = float(max(pv_kw[t] - grundlast_kw[t], 0))
        if t in laden and ueberschuss > 0:
            # Verschärfung: ändert keine zulässige Lösung, verkürzt aber die Rechenzeit deutlich. Den PV-Überschuss
            # kann das E-Auto nur nutzen, soweit es in dieser Viertelstunde auch wirklich lädt.
            p, laedt = laden[t]
            m += bezug >= p - ueberschuss * laedt - d_sp, f"PV_Laden_{t}"
        kosten.append(DT_H * (float(preis[t]) * bezug - float(verguetung_ct[t]) * einspeisung))
    m.setObjective(pulp.lpSum(kosten))
    return pv_wahl


def _loese(m: pulp.LpProblem, optionen: dict) -> bool:
    """Zuerst mit Vorverarbeitung (schneller), ohne sie nur, wenn der Fahrplan fehlt oder ungültig ist."""
    for mehr in (dict(options=[]), dict(options=["preprocess off"])):
        m.solve(pulp.PULP_CBC_CMD(msg=False, **(optionen | mehr)))
        if pulp.LpStatus[m.status] == "Optimal" and m.valid(1e-4):
            return True
    return False


def _in_zwei_schritten(m: pulp.LpProblem, optionen: dict) -> float | None:
    """Plant erst Geräte, E-Auto und Wärmepumpe und danach den Speicher.

    Schritt 1 lässt die Regel „immer vollladen“ weg und legt fest, wann alles läuft. Mit diesen Laufzeiten wird in Schritt 2 der
    Speicher mit der Regel geplant. Das Ergebnis hält alle Regeln ein, muss aber nicht das günstigste sein. Zurück kommt der Abstand
    zu Schritt 1 in ct: So viel könnte ein besserer Fahrplan höchstens noch sparen. ``None``: kein Fahrplan gefunden.
    """
    regeln = {name: m.constraints.pop(name) for name in list(m.constraints) if name.startswith("Erst_vollladen")}
    fest = [v for v in m.variables() if v.name.startswith("c_") and v.lowBound == 1]
    for var in fest:
        var.lowBound = 0
    gefunden = _loese(m, optionen)
    m.constraints.update(regeln)
    for var in fest:
        var.lowBound = 1
    if not gefunden:
        return None
    schranke = pulp.value(m.objective)
    laufzeiten = [(v, v.lowBound, v.upBound) for v in m.variables()
                  if v.cat == pulp.LpInteger and v.name[:2] not in ("x_", "u_", "c_", "a_")]
    for var, _, _ in laufzeiten:
        var.lowBound = var.upBound = round(var.value())
    gefunden = _loese(m, optionen)
    for var, unten, oben in laufzeiten:
        var.lowBound, var.upBound = unten, oben
    return pulp.value(m.objective) - schranke if gefunden else None


def _loese_mit_waermepumpe(m: pulp.LpProblem, optionen: dict) -> None:
    """Speicher und Wärmepumpe: Das ganze Problem ist in 5 s oft nicht gut lösbar, deshalb zuerst in zwei Schritten.

    Bleiben danach mehr als 5 ct offen, wird zusätzlich das ganze Problem gelöst und der bessere Fahrplan genommen.
    """
    abstand = _in_zwei_schritten(m, optionen)
    if abstand is not None and abstand <= optionen["gapAbs"]:
        return
    werte, kosten = {v: v.varValue for v in m.variables()}, pulp.value(m.objective)
    if not _loese(m, optionen) or (abstand is not None and pulp.value(m.objective) > kosten):
        if abstand is not None:
            for var, wert in werte.items():
                var.varValue = wert
            m.assignStatus(pulp.LpStatusOptimal)


def _starts_mit_pv(starts: list[int], profil_kw: np.ndarray, ueberschuss_kw: np.ndarray) -> list[int]:
    """Startzeiten, bei denen der PV-Überschuss in jeder Viertelstunde das Gerät ganz versorgt."""
    d = len(profil_kw)
    return [s for s in starts if (ueberschuss_kw[s:s + d] >= profil_kw - 1e-9).all()]


def _speicher_variablen(m: pulp.LpProblem, sp: Speicher, preis: np.ndarray, n_plan: int, start_kwh: float | None = None) -> tuple[list[tuple], list]:
    """Laden, Entladen und Ladestand mit allen Grenzen. Nach ``n_plan`` Schritten ruht der Speicher."""
    stand = [pulp.LpVariable(f"soc_{t}", sp.min_kwh, sp.obergrenze_kwh) for t in range(n_plan + 1)]
    schritte = []
    for t in range(len(preis)):
        if t >= n_plan:
            schritte.append((0, 0, None))
            continue
        laden = pulp.LpVariable(f"l_{t}", 0, sp.leistung_kw)
        entladen = pulp.LpVariable(f"d_{t}", 0, sp.leistung_kw)
        x = pulp.LpVariable(f"x_{t}", cat="Binary")
        m += laden <= sp.leistung_kw * (1 - x), f"Laden_{t}"
        m += entladen <= sp.leistung_kw * x, f"Entladen_{t}"
        m += stand[t + 1] == stand[t] + DT_H * (sp.eta * laden - entladen * (1 / sp.eta)), f"Ladestand_{t}"
        schritte.append((laden, entladen, x))
    if start_kwh is None:
        m += stand[n_plan] == stand[0], "Ladestand_Ende_gleich_Anfang"
    else:
        m += stand[0] == sp.begrenze(start_kwh), "Ladestand_Anfang"
    return schritte, stand


def _speicherwert(m: pulp.LpProblem, n: int, mitternacht: int, zeitlimit_s: float,
                  restwert_ct: float) -> tuple[tuple[float, float], np.ndarray]:
    """Schattenpreise in ct je kWh: Ladestand um 0 Uhr und um 24 Uhr, Last je Viertelstunde. Verändert das Problem, deshalb zuletzt aufrufen."""
    for var in m.variables():
        if var.cat == pulp.LpInteger:
            var.lowBound = var.upBound = round(var.value())
            var.cat = pulp.LpContinuous
    m.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=zeitlimit_s))
    if pulp.LpStatus[m.status] != "Optimal":
        raise RuntimeError("Wert des Ladestands nicht bestimmbar")
    regeln = m.constraints
    um_0 = -(regeln["Ladestand_Anfang"].pi or 0) if "Ladestand_Anfang" in regeln else regeln["Ladestand_Ende_gleich_Anfang"].pi or 0
    # Fehlen Preise für den Folgetag, endet die Planung um 24 Uhr: Dann gilt der Wert aus der Zielfunktion
    um_24 = -(regeln[f"Ladestand_{mitternacht}"].pi or 0) if f"Ladestand_{mitternacht}" in regeln else restwert_ct
    stand = float(um_0), float(um_24)
    return stand, np.array([-float(regeln[f"Bilanz_{t}"].pi or 0) / DT_H for t in range(n)])


def optimiere(preis_ct: np.ndarray, geraete: list[Geraet], fenster: list[Fenster],
              grundlast_kw: np.ndarray | None = None, grenze_kw: float | None = None,
              eauto_flexibel: bool = False, zeitlimit_s: float = 20,
              eauto_pmin_kw: float = 0.0, steuve_grenze_kw: np.ndarray | None = None,
              pv_kw: np.ndarray | None = None, verguetung_ct: np.ndarray | None = None,
              speicher: Speicher | None = None, n_plan: int = 96,
              mitternacht: int | None = None, start_kwh: float | None = None,
              waermepumpe: Auftrag | None = None) -> OptErgebnis:
    """Löst das MILP für alle Geräte und den Speicher gemeinsam. Siehe Moduldocstring."""
    if speicher is not None and pv_kw is None:                          # Speicher ohne PV: gleiche Bilanz mit PV = 0
        pv_kw, verguetung_ct = np.zeros(len(preis_ct)), np.zeros(len(preis_ct))
    n, restwert = len(preis_ct), 0.0
    preis = np.nan_to_num(np.asarray(preis_ct, dtype=float), nan=1e4)   # fehlende Preise meiden
    m = pulp.LpProblem("lastverschiebung", pulp.LpMinimize)
    last_ausdruck: dict[str, list] = {}
    laden: dict[int, tuple] = {}                 # E-Auto je Viertelstunde: (Leistung, lädt ja/nein)

    for g, f in zip(geraete, fenster):
        ende = min(f.ende, n)
        if g.name == "E-Auto" and eauto_flexibel:
            pmax = g.hoechstleistung_kw
            p = [pulp.LpVariable(f"p_{t}", 0, pmax) if f.start <= t < ende else 0 for t in range(n)]
            if eauto_pmin_kw > 0:
                reste = []
                for t in range(f.start, ende):
                    z = pulp.LpVariable(f"z_{t}", cat="Binary")
                    r = pulp.LpVariable(f"r_{t}", cat="Binary")
                    m += p[t] >= eauto_pmin_kw * z, f"Pmin_{t}"
                    m += p[t] <= pmax * (z + r), f"Pmax_{t}"
                    if steuve_grenze_kw is not None and steuve_grenze_kw[t] < eauto_pmin_kw:
                        m += r == 0, f"Pause_{t}"            # Deckel unter P_min: Laden unmöglich
                    reste.append(r)
                    laden[t] = (p[t], z + r)
                m += pulp.lpSum(reste) <= 1, "Eine_Restviertelstunde"
            m += pulp.lpSum(p[t] * DT_H for t in range(f.start, ende)) == g.energie_kwh, "E_Auto_Energie"
            last_ausdruck[g.name] = p
            continue
        d = g.dauer_slots
        starts = list(range(f.start, max(f.start, ende - d) + 1))
        starts = [s for s in starts if s + d <= n]
        if speicher is not None:
            starts = _starts_mit_pv(starts, np.asarray(g.profil_kw), pv_kw - grundlast_kw) or starts
        y = {s: pulp.LpVariable(f"y_{g.name}_{s}".replace(" ", "_").replace("-", "_"), cat="Binary")
             for s in starts}
        m += pulp.lpSum(y.values()) == 1, f"Start_{g.name}".replace(" ", "_").replace("-", "_")
        profil = np.asarray(g.profil_kw)
        last = [[] for _ in range(n)]
        for s, var in y.items():
            for k, pk in enumerate(profil):
                if pk:
                    last[s + k].append(pk * var)
        last_ausdruck[g.name] = [pulp.lpSum(x) if x else 0 for x in last]

    if waermepumpe is not None:
        last_ausdruck[WAERMEPUMPE], strafe, wp_lesen = variablen(m, waermepumpe)

    if pv_kw is not None:
        preis_pv = np.where(np.isfinite(preis_ct), preis, 1e3)
        if speicher is not None:
            sp_schritte, sp_stand = _speicher_variablen(m, speicher, preis_pv, n_plan, start_kwh)
            netzladen = np.full(n, speicher.netzladen)
            if steuve_grenze_kw is not None:            # während der Dimmung lädt der Speicher keinen Netzstrom
                netzladen &= ~np.isfinite(steuve_grenze_kw)
        pv_wahl = _netzbilanz(m, preis_pv, last_ausdruck, geraete, grundlast_kw, pv_kw, verguetung_ct, grenze_kw, laden,
                    sp_schritte if speicher is not None else None, speicher.leistung_kw if speicher else 0.0,
                              netzladen if speicher is not None else None, sp_stand if speicher is not None else None,
                              speicher)
        if speicher is not None and start_kwh is not None:
            bekannt = np.asarray(preis_ct, dtype=float)[:n_plan]
            restwert = max(float(np.nanmean(bekannt)), 0.0) * speicher.eta
            m.setObjective(m.objective - restwert * sp_stand[n_plan])
    else:
        m += pulp.lpSum(preis[t] * DT_H * pulp.lpSum(l[t] for l in last_ausdruck.values())
                        for t in range(n))
    if waermepumpe is not None:
        m.setObjective(m.objective + strafe)

    if grenze_kw is not None and pv_kw is None:
        basis = np.zeros(n) if grundlast_kw is None else np.asarray(grundlast_kw, dtype=float)
        for t in range(n):
            summe = pulp.lpSum(l[t] for l in last_ausdruck.values())
            if isinstance(summe, (int, float)) and summe == 0:
                continue
            m += summe + float(basis[t]) <= grenze_kw, f"Grenze_{t}"

    if steuve_grenze_kw is not None:
        for t in np.flatnonzero(np.isfinite(steuve_grenze_kw)):
            summe = pulp.lpSum(l[t] for name, l in last_ausdruck.items() if name in STEUVE)
            if len(summe):
                m += summe <= float(steuve_grenze_kw[t]), f"Dimmung_{t}"

    # Mit PV gibt es viele gleich gute Lösungen: 0,01 ct Abstand zum Optimum genügt, mit Speicher 0,1 ct. An wenigen Tagen im Jahr
    # endet die Suche nach 5 s mit der besten gefundenen Lösung.
    optionen = dict(timeLimit=zeitlimit_s) if pv_kw is None else dict(timeLimit=min(zeitlimit_s, 5), gapAbs=0.01 if speicher is None else 0.1)
    if speicher is not None:            # Vorverarbeitung von CBC liefert mit Speicher vereinzelt ungültige Fahrpläne (26.05.2026)
        optionen["options"] = ["preprocess off"]
    if waermepumpe is not None:         # 5 ct Abstand zum Optimum genügen, sonst dauert ein Tag bis zu einer Minute
        optionen |= dict(timeLimit=min(zeitlimit_s, 5), gapAbs=5)
        optionen.pop("options", None)
        if speicher is not None:
            _loese_mit_waermepumpe(m, optionen)
        else:
            _loese(m, optionen)
    else:
        m.solve(pulp.PULP_CBC_CMD(msg=False, **optionen))
        if speicher is not None and pulp.LpStatus[m.status] != "Optimal":
            # Nach 5 s noch kein Fahrplan oder vom Solver zu Unrecht für unlösbar gehalten (vereinzelt, z. B. 28.08.2026)
            _in_zwei_schritten(m, optionen | dict(timeLimit=min(zeitlimit_s, 5)))
    status = pulp.LpStatus[m.status]
    last_kw, kosten = {}, {}
    betrieb = wp_lesen() if waermepumpe is not None and status == "Optimal" else None
    last_ausdruck.pop(WAERMEPUMPE, None)                # eigener Fahrplan statt Gerät
    for name, ausdruck in last_ausdruck.items():
        werte = np.array([pulp.value(a) if not isinstance(a, (int, float)) else a for a in ausdruck],
                         dtype=float)
        werte = np.nan_to_num(werte)
        werte[np.abs(werte) < 1e-9] = 0.0
        last_kw[name] = werte
        kosten[name] = float(np.sum(np.nan_to_num(preis_ct) * werte) * DT_H)
    plan = pv_genutzt = None
    if speicher is not None:
        def wert(a) -> float:
            return 0.0 if isinstance(a, (int, float)) else max(float(pulp.value(a) or 0), 0.0)
        stand = np.array([wert(e) for e in sp_stand])
        pv_genutzt = np.array([wert(pv_wahl[t]) if t in pv_wahl else pv_kw[t] for t in range(n)], dtype=float)
        plan = Fahrplan(np.array([wert(l) for l, _, _ in sp_schritte]), np.array([wert(d) for _, d, _ in sp_schritte]),
                        np.concatenate([stand, np.full(n - n_plan, stand[-1])]))
    wert_ct, lastwert = (0.0, 0.0), None
    if speicher is not None and status == "Optimal" and mitternacht is not None and (mitternacht < n_plan or start_kwh is not None):
        wert_ct, lastwert = _speicherwert(m, n, mitternacht, zeitlimit_s, restwert)
    return OptErgebnis(status, last_kw, kosten, plan, wert_ct, lastwert, pv_genutzt, betrieb)
