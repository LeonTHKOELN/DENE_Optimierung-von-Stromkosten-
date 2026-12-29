"""Jahresansicht der App: Kosten und Ersparnisse je Tarif über alle Tage mit Börsenpreisen.

Gerechnet wird in ``dene_shift/jahr.py`` – diese Datei zeigt nur an.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dene_shift.jahr import NETZ, Jahr, jahreskosten, rechenbare_tage

MONATE = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
EFFEKT_FARBEN = {"anlage": "#c2410c", "tarif": "#4c78a8", "netz": "#f58518", "steuerung": "#1e9e6a", "kalt": "#64748b"}


def eur(ct: float, vorzeichen: bool = False) -> str:
    return f"{ct / 100:{'+' if vorzeichen else ''},.0f} €".replace(",", ".").replace("-0 €", "0 €").replace("+0 €", "0 €")


def _effekte(k: pd.DataFrame, modul3: bool, anlagen: str, pv: bool, steuerung: str, wp: bool) -> list[tuple[str, str, pd.Series]]:
    """Zerlegt die Ersparnis in Schritte (Schlüssel, Name, Ersparnis je Tag in ct). Die Summe ist die Gesamtersparnis."""
    netz = NETZ[modul3]
    schritte = [("anlage", anlagen, k["fest_ohne_anlage"] - k["fest_geplant"])] if pv else []
    schritte.append(("tarif", "Dynamischer Stromtarif", k["fest_geplant"] - k["netz_fest_geplant"]))
    if modul3:
        schritte.append(("netz", "Netzentgelt Modul 3", k["netz_fest_geplant"] - k["modul3_geplant"]))
    if wp:
        schritte.append(("kalt", "Kühlere Räume", k[f"{netz}_geplant"] - k[f"{netz}_kalt"]))
    schritte.append(("steuerung", steuerung, k[f"{netz}_{'kalt' if wp else 'geplant'}"] - k[f"{netz}_optimiert"]))
    return schritte


def _layout(f: go.Figure, hoehe: int, **mehr) -> None:
    f.update_layout(height=hoehe, margin=dict(t=30, l=10, r=10, b=10), legend=dict(orientation="h", y=-0.2), **mehr)


def zeige(schluessel: tuple, preise: dict[bool, pd.Series], last_kw: pd.Series, geraete: list, festpreis: float,
          optionen: dict, modul3: bool, farben: dict[str, str], dimm_an: bool) -> None:
    pv, speicher = optionen.get("pv_kw") is not None, optionen.get("speicher") is not None
    wp = optionen.get("waermepumpe")
    tage = rechenbare_tage(preise[False])
    if not geraete:
        st.info("Links ist kein steuerbares Gerät ausgewählt. Die Ersparnis durch Lastverschiebung ist deshalb 0"
                + (", es wirken nur Speicher und Wärmepumpe." if speicher and wp else ", es wirkt nur der Speicher." if speicher else
                   ", es wirkt nur die Wärmepumpe." if wp else "."))
    ablage = st.session_state.setdefault("jahr_ergebnisse", {})
    if schluessel not in ablage:
        st.write(f"Die Jahresrechnung optimiert alle {len(tage)} Tage mit Börsenpreisen, für festes Netzentgelt und Modul 3. "
                 + ("Jeder Tag beginnt mit dem Ladestand, mit dem der Speicher den Vortag beendet. " if speicher else "")
                 + ("Mit Wärmepumpe ist jeder Monat eine eigene Rechnung mit sieben Tagen Vorlauf. " if wp else "")
                 + "Sie nutzt alle Einstellungen links.")
        st.caption("Dauer: rund 20 Sekunden, mit Batteriespeicher rund 2 bis 3 Minuten"
                   + (", mit Wärmepumpe je nach Rechner und Auswahl rund 5 bis 20 Minuten" if wp else "") + ". Nach einer geänderten Einstellung ist eine neue "
                   "Rechnung nötig, nur Modul 3 lässt sich ohne neue Rechnung umschalten.")
        if not st.button("Jahr berechnen", type="primary", key="jahr_start"):
            return
        balken = st.progress(0.0, text="Rechne …")
        ablage[schluessel] = jahreskosten(preise, last_kw, geraete, festpreis, optionen, tage,
                                          lambda a: balken.progress(a, text=f"{a * len(tage):.0f} von {len(tage)} Tagen"))
        st.rerun()
    _ergebnis(ablage[schluessel], geraete, modul3, pv, speicher, wp, farben, dimm_an)


def _ergebnis(j: Jahr, geraete: list, modul3: bool, pv: bool, speicher: bool, wp, farben: dict[str, str], dimm_an: bool) -> None:
    k = j.kosten
    netz = NETZ[modul3]
    # Ohne PV hat der Speicher in „wie geplant“ nichts zu laden, sein Nutzen steckt dann ganz in der Steuerung
    anlagen = "PV-Anlage" + (" und Speicher" if speicher else "")
    steuerung = (("Verschieben + Speicher" if speicher else "Lastverschiebung") if geraete else
                 "Speichersteuerung" if speicher else "Abregelung bei negativem Preis" if pv else "Lastverschiebung")
    if wp:
        steuerung = " + ".join(["Verschieben"] + ["Speicher"] * speicher + ["Wärmepumpe"])
    effekte = _effekte(k, modul3, anlagen, pv, steuerung, wp is not None)
    start, ende = k["fest_ohne_anlage"].sum(), k[f"{netz}_optimiert"].sum()
    gesamt = start - ende
    name_start = "Festpreis" + (" ohne PV" if pv else "")
    von, bis = k.index[0], k.index[-1]
    st.markdown(f"**Ersparnis gegenüber dem {name_start}** ({von:%d.%m.}–{bis:%d.%m.%Y}, {j.tage} Tage, "
                + f"{k['kwh'].sum():,.0f} kWh)".replace(",", "."))
    spalten = st.columns(1 + len(effekte))
    spalten[0].metric("Gesamt", eur(gesamt), f"{gesamt / start:.0%} der Kosten", delta_color="off", delta_arrow="off")
    hilfe = {"anlage": "Festpreis mit Anlage gegenüber Festpreis ohne Anlage, Geräte wie geplant. Ohne Anschaffungskosten.",
             "tarif": "Dynamischer Tarif mit festem Netzentgelt gegenüber Festpreis, Geräte wie geplant.",
             "netz": "Modul 3 gegenüber festem Netzentgelt, Geräte wie geplant. Enthält die pauschale Reduzierung nach Modul 1 "
                     "(95,58 €/a netto), die es zu Modul 3 immer dazu gibt.",
             "kalt": "Thermostat auf der Untergrenze des Komfortbands statt auf 20,5 °C. Diese Ersparnis kommt nur daher, dass es "
                     "im Haus kühler ist, nicht vom Verschieben.",
             "steuerung": ("Optimiert gegenüber einem Thermostat auf der Untergrenze" if wp else "Optimiert gegenüber wie geplant")
                          + ", beide im dynamischen Tarif."
                          + (" Enthält die Abregelung der PV-Anlage bei negativem Endpreis." if pv else "")}
    for s, (key, name, werte) in zip(spalten[1:], effekte):
        s.metric(name, eur(werte.sum()), help=hilfe[key])
    fehlend = 365 - j.tage
    st.caption(f"Für {fehlend} Tage fehlen Börsenpreise. Hochgerechnet auf 365 Tage: rund {eur(gesamt * 365 / j.tage)}. "
               "Negative Werte bedeuten Mehrkosten.")
    if j.grenze_verletzt:
        st.warning(f"In {j.grenze_verletzt} Rechnungen war der Hausanschluss zu klein. Dort gilt die Lösung ohne Grenze.")
    if dimm_an:
        st.info("Die § 14a-Dimmung wird in der Jahresrechnung nicht berücksichtigt.")

    st.subheader("Vom Festpreis zum optimierten dynamischen Tarif")
    f = go.Figure()
    stand = start
    namen = [name_start, *(n for _, n, _ in effekte), "Dynamisch, optimiert"]
    f.add_bar(x=[namen[0]], y=[start / 100], marker_color="#5b6470", text=[eur(start)], textposition="outside")
    for key, name, werte in effekte:
        s = werte.sum()
        f.add_bar(x=[name], y=[-s / 100], base=[stand / 100], marker_color=EFFEKT_FARBEN[key], text=[eur(-s, True)],
                  textposition="outside" if s < 0 else "auto")
        stand -= s
    f.add_bar(x=[namen[-1]], y=[ende / 100], marker_color="#5b6470", text=[eur(ende)], textposition="outside")
    _layout(f, 380, showlegend=False)
    f.update_traces(hovertemplate="%{x}: %{text}<extra></extra>", cliponaxis=False)
    f.update_yaxes(title_text="Stromkosten in €")
    st.plotly_chart(f, width="stretch", key="fig_jahr_schritte")
    st.caption("Die Aufteilung hängt von der Reihenfolge der Schritte ab: zuerst der Tarif, dann das Netzentgelt, zuletzt das "
               "Verschieben. Die Summe ist davon unabhängig.")

    st.subheader("Kosten je Tarif")
    tarife = {"Festpreis": "fest", "Dynamisch, festes Netzentgelt": "netz_fest", "Dynamisch, § 14a Modul 3": "modul3"}
    f = go.Figure()
    for art, titel, farbe in (("geplant", "wie geplant", "#c9ced6"), ("optimiert", "optimiert", EFFEKT_FARBEN["steuerung"])):
        summen = [k[f"{t}_{art}"].sum() for t in tarife.values()]
        if art == "optimiert" and not pv and not wp:
            summen[0] = None                   # ohne PV ist beim Festpreis die Uhrzeit egal
        f.add_bar(x=list(tarife), y=[None if s is None else s / 100 for s in summen], name=titel, marker_color=farbe,
                  text=["" if s is None else eur(s) for s in summen], textposition="outside")
    _layout(f, 360, barmode="group")
    f.update_traces(hovertemplate="%{y:,.0f} €", cliponaxis=False)
    f.update_yaxes(title_text="Stromkosten in €")
    st.plotly_chart(f, width="stretch", key="fig_jahr_tarife")

    st.subheader("Ersparnis je Monat")
    f = go.Figure()
    monatlich = [(key, name, werte.groupby(werte.index.month).sum() / 100) for key, name, werte in effekte]
    x = [MONATE[m - 1] for m in monatlich[0][2].index]
    for key, name, werte in monatlich:
        f.add_bar(x=x, y=werte, name=name, marker_color=EFFEKT_FARBEN[key])
    f.add_scatter(x=x, y=sum(w for _, _, w in monatlich), name="Gesamt", mode="markers",
                  marker=dict(symbol="diamond", size=11, color="#111", line=dict(color="white", width=1.5)))
    _layout(f, 360, barmode="relative", hovermode="x unified")
    f.update_traces(hovertemplate="%{y:.1f} €")
    f.update_yaxes(title_text="Ersparnis in €", zeroline=True, zerolinecolor="#666")
    st.plotly_chart(f, width="stretch", key="fig_jahr_monate")
    if bis.day < bis.days_in_month:
        st.caption(f"{MONATE[bis.month - 1]}: nur bis {bis:%d.%m.}")

    if geraete:
        st.subheader("Lastverschiebung je Gerät")
        summen = (j.geraete[netz].sum() / 100).sort_values()
        f = go.Figure(go.Bar(y=summen.index, x=summen, orientation="h", marker_color=[farben[n] for n in summen.index],
                             text=[eur(w * 100) for w in summen], textposition="outside", cliponaxis=False,
                             hovertemplate="%{y}: %{x:.1f} €<extra></extra>"))
        _layout(f, 90 + 50 * len(summen))
        f.update_xaxes(title_text="Ersparnis im dynamischen Tarif in €")
        st.plotly_chart(f, width="stretch", key="fig_jahr_geraete")
        st.caption("Gerechnet mit 204 Waschgängen, 113 Trockengängen und 238 Spülgängen im Jahr (Datenlogbuch), gleichmäßig verteilt. "
                   "Das E-Auto lädt jeden Tag."
                   + (" PV-Strom ist nach Leistung auf die Geräte aufgeteilt, die Summe kann deshalb abweichen." if pv else "")
                   + (" Der Speicher ist hier nicht enthalten." if speicher else ""))
