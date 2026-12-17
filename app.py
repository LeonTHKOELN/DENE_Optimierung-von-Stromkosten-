"""Streamlit-Oberfläche: Lastverschiebung von Haushaltsgeräten (DENE, Kohorte 1).

Start:  streamlit run app.py
Die Fachlogik liegt vollständig in ``dene_shift`` – diese Datei zeigt nur an.
"""
from __future__ import annotations

import io
from dataclasses import replace
from datetime import time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from dene_shift import auswertung as aw
from dene_shift.geraete import DT_H, PROFILSAETZE, Geraet
from dene_shift.preise import demo_preise, kombiniere, lade_energy_charts, lade_mitgeliefert, lies_preisdatei
from dene_shift.slp import TAGTYP_NAME, jahresprofil
from dene_shift.tarif import Tarif, endkundenpreis, tarif_aus_csv, tarif_aus_excel

st.set_page_config(page_title="DENE – Lastverschiebung", layout="wide")

FARBEN = {"Waschmaschine": "#2a78d6", "Wäschetrockner": "#e07b39", "Waschtrockner": "#7b52ab",
          "Spülmaschine": "#1e9e6a", "Grundlast": "#c9ced6", "Preis": "#d1495b"}
JAHRESZEITEN = ["Winter", "Frühling", "Sommer", "Herbst"]
TAGTYPEN = {"Werktag": "WT", "Samstag": "SA", "Sonn-/Feiertag": "FT"}


# ---------------------------------------------------------------- Daten (gecacht)
@st.cache_data(show_spinner="Lade Börsenpreise …")
def preise_laden(quelle: str, jahr: int, dateien: tuple[tuple[str, bytes], ...], einheit: str):
    """Gibt (Börsenpreis ct/kWh, Liste der verwendeten Quellen) zurück."""
    if quelle == "Mitgelieferte CSV (Ordner daten/)":
        return lade_mitgeliefert(jahr)
    if quelle == "Energy-Charts (online)":
        return lade_energy_charts(jahr), ["Energy-Charts API"]
    if quelle == "Datei hochladen":
        reihen = []
        for name, inhalt in dateien:
            f = io.BytesIO(inhalt)
            f.name = name
            reihen.append(lies_preisdatei(f, jahr, einheit))
        return kombiniere(reihen), [n for n, _ in dateien]
    return demo_preise(jahr), ["synthetisch"]


@st.cache_data
def slp_laden(jahr: int, verbrauch: float, land: str):
    return jahresprofil(jahr, verbrauch, land)


# ---------------------------------------------------------------- Seitenleiste
st.sidebar.title("⚡ DENE Lastverschiebung")
st.sidebar.header("1 · Börsenpreise")
quelle = st.sidebar.radio("Quelle", ["Mitgelieferte CSV (Ordner daten/)", "Datei hochladen",
                                     "Energy-Charts (online)", "Demo-Daten (synthetisch)"])
jahr = st.sidebar.selectbox("Jahr", [2026, 2025, 2024, 2023], index=0)
dateien, einheit = (), "EUR/MWh"
if quelle == "Datei hochladen":
    hoch = st.sidebar.file_uploader("CSV/Excel: Zeitstempel + Preis (mehrere Dateien möglich)",
                                    type=["csv", "xlsx", "xls"], accept_multiple_files=True)
    einheit = st.sidebar.radio("Einheit der Datei", ["EUR/MWh", "ct/kWh"], horizontal=True)
    if not hoch:
        st.info("Bitte eine Preisdatei hochladen oder eine andere Quelle wählen.")
        st.stop()
    dateien = tuple((f.name, f.getvalue()) for f in hoch)
try:
    boerse, quellen = preise_laden(quelle, jahr, dateien, einheit)
except Exception as e:                                   # noqa: BLE001 – Nutzerhinweis
    st.error(f"Börsenpreise konnten nicht geladen werden: {e}")
    st.stop()
st.sidebar.caption("Gelesen: " + ", ".join(quellen))
if quelle.startswith("Demo"):
    st.sidebar.warning("Demo-Preise sind synthetisch – nur zum Ausprobieren, nicht für Ergebnisse.")
vorhanden = boerse.notna()
if not vorhanden.all():
    erste, letzte = boerse.index[vorhanden][[0, -1]] if vorhanden.any() else (None, None)
    st.sidebar.warning(f"Preise nur für {vorhanden.mean():.0%} des Jahres vorhanden"
                       + (f" ({erste:%d.%m.} – {letzte:%d.%m.})" if erste is not None else "")
                       + ". Es werden nur Tage mit vollständigen Preisen angeboten.")

st.sidebar.header("2 · Netzentgelt")
modul3 = st.sidebar.toggle("§ 14a Modul 3 (zeitvariabel)", value=True,
                           help="Aus = fester Arbeitspreis (Standard). An = NT/ST/HT nach Uhrzeit.")

st.sidebar.header("3 · Tarifbestandteile")
tarif_datei = st.sidebar.file_uploader("Optional: Daten-Logbuch.xlsx oder tarif.csv", type=["xlsx", "csv"])
tarif = Tarif()
if tarif_datei is not None:
    try:
        tarif = tarif_aus_excel(tarif_datei) if tarif_datei.name.endswith("xlsx") else tarif_aus_csv(tarif_datei)
        st.sidebar.success("Tarif aus Datei übernommen.")
    except Exception as e:                               # noqa: BLE001
        st.sidebar.error(f"Tarif-Datei nicht lesbar: {e}")
with st.sidebar.expander("Werte anzeigen / ändern (ct/kWh netto)"):
    t = tarif
    tarif = t.mit(
        lieferant_aufschlag=st.number_input("Lieferantenaufschlag (ANNAHME)", 0.0, 30.0, t.lieferant_aufschlag, 0.1),
        netz_standard=st.number_input("Netzentgelt Standard", 0.0, 30.0, t.netz_standard, 0.01),
        netz_m3_nt=st.number_input("Modul 3 NT", 0.0, 30.0, t.netz_m3_nt, 0.01),
        netz_m3_st=st.number_input("Modul 3 ST", 0.0, 30.0, t.netz_m3_st, 0.01),
        netz_m3_ht=st.number_input("Modul 3 HT", 0.0, 30.0, t.netz_m3_ht, 0.01),
        ht_beginn=st.time_input("HT von", t.ht_beginn, step=900), ht_ende=st.time_input("HT bis", t.ht_ende, step=900),
        nt_beginn=st.time_input("NT von", t.nt_beginn, step=900), nt_ende=st.time_input("NT bis", t.nt_ende, step=900),
        stromsteuer=st.number_input("Stromsteuer", 0.0, 10.0, t.stromsteuer, 0.001, format="%.3f"),
        konzessionsabgabe=st.number_input("Konzessionsabgabe", 0.0, 10.0, t.konzessionsabgabe, 0.001, format="%.3f"),
        p19_aufschlag=st.number_input("Aufschlag bes. Netznutzung", 0.0, 10.0, t.p19_aufschlag, 0.001, format="%.3f"),
        offshore_umlage=st.number_input("Offshore-Netzumlage", 0.0, 10.0, t.offshore_umlage, 0.001, format="%.3f"),
        kwkg_umlage=st.number_input("KWKG-Umlage", 0.0, 10.0, t.kwkg_umlage, 0.001, format="%.3f"),
    )

st.sidebar.header("4 · Haushalt")
verbrauch = st.sidebar.number_input("Jahresverbrauch gesamt (kWh/a)", 1000, 15000, 3500, 100,
                                    help="3-Personen-Haushalt, Stromspiegel 2025 (AP3-Excel)")
land = st.sidebar.selectbox("Feiertage Bundesland", ["NW", "BY", "BW", "HE", "NI", "RP", "SN", "BE", "HH"], 0)
realistisch = st.sidebar.checkbox("Nur bekannte Day-Ahead-Preise nutzen", value=False,
                                  help="Vor 13 Uhr sind nur die Preise bis Mitternacht bekannt, "
                                       "danach bis Ende des Folgetags. Aus = perfekte Voraussicht.")

# ---------------------------------------------------------------- Geräte
st.title("Lastverschiebung mit dynamischem Stromtarif")
st.caption("BDEW-Standardlastprofil H25 + Day-Ahead-Börsenpreis + Preisbestandteile → Endkundenpreis je Viertelstunde. "
           "Verschoben wird der Startzeitpunkt ganzer Programme (Startzeitvorwahl).")

with st.expander("🧺 Geräte: Startzeit, Flexibilität, Verbrauch", expanded=True):
    satz_name = st.radio("Geräteprofile", list(PROFILSAETZE), horizontal=True, key="profilsatz")
    satz = PROFILSAETZE[satz_name]
    k = "m" if satz_name.startswith("Gemessen") else "d"          # eigene Widget-Werte je Profilsatz
    geraete: list[Geraet] = []
    kopf = st.columns([1.4, 1, 1, 1, 1])
    for c, txt in zip(kopf, ["Gerät", "Startzeit (Referenz)", "Spätestens fertig nach (h)",
                             "kWh je Zyklus", "Dauer (h)"]):
        c.markdown(f"**{txt}**")
    for name, g0 in satz.items():
        c = st.columns([1.4, 1, 1, 1, 1])
        aktiv = c[0].checkbox(name, value=name in ("Waschtrockner", "Spülmaschine"), key=f"a_{k}_{name}")
        h0, m0 = (int(x) for x in g0.standard_start.split(":"))
        start = c[1].time_input("Start", time(h0, m0), step=900, key=f"s_{k}_{name}", label_visibility="collapsed")
        flex = c[2].slider("Flex", 0.0, 24.0, g0.flex_stunden, 0.25, key=f"f_{k}_{name}", label_visibility="collapsed")
        kwh = c[3].number_input("kWh", 0.1, 10.0, round(g0.energie_kwh, 2), 0.05, key=f"e_{k}_{name}",
                                label_visibility="collapsed")
        dauer = c[4].number_input("h", 0.25, 12.0, g0.dauer_h, 0.25, key=f"d_{k}_{name}", label_visibility="collapsed")
        if aktiv:
            g = g0.angepasst(dauer_h=dauer).angepasst(energie_kwh=kwh)
            geraete.append(replace(g, standard_start=start.strftime("%H:%M"), flex_stunden=flex))
    st.caption("Gemessen = Mittel typischer Zyklen aus DEDDIAG Haus 12 (Wenninger et al. 2021). Datenblatt angepasst = "
               "gemessene Form, gestreckt/skaliert auf Bosch-Datenblatt (AP3-Excel). Die Geräte sind im H25 enthalten; verschoben wird ihr Lastanteil von der geplanten "
               "zur optimalen Startzeit. Waschtrockner und Waschmaschine + Trockner nicht gleichzeitig aktivieren.")

if not geraete:
    st.warning("Mindestens ein Gerät aktivieren.")
    st.stop()

# H25 = ganzer Haushalt; die Geräte sind darin bereits enthalten (keine Addition).
slp = slp_laden(jahr, verbrauch, land)
preis_df = endkundenpreis(boerse, tarif, modul3)
preis = preis_df["brutto"]

tab_tag, tab_preis, tab_info = st.tabs(["📅 Tag & Verschiebung", "💶 Preisbestandteile", "📚 Annahmen & Quellen"])

# ---------------------------------------------------------------- Tab Tag
with tab_tag:
    c1, c2, c3 = st.columns([1, 1, 2])
    jz = c1.selectbox("Jahreszeit", JAHRESZEITEN, key="jz")
    tt_name = c2.selectbox("Tagtyp", list(TAGTYPEN))
    modus = c3.radio("Ansicht", ["Konkreter Tag", "Typischer Tag (Mittelwert aller passenden Tage)"], horizontal=True,
                     key="ansicht")
    maske = (slp["jahreszeit"] == jz).to_numpy() & (slp["tagtyp"] == TAGTYPEN[tt_name]).to_numpy()
    tag_voll = preis.notna().groupby(preis.index.date).all()
    maske &= tag_voll.reindex(preis.index.date).to_numpy()
    passende = sorted(set(slp.index[maske].date))
    if not passende:
        st.warning("Für diese Jahreszeit/diesen Tagtyp gibt es keine Tage mit vollständigen Börsenpreisen.")
        st.stop()
    try:
        if modus == "Konkreter Tag":
            tag = st.select_slider("Datum", options=passende, value=passende[len(passende) // 2],
                                   format_func=lambda d: d.strftime("%a %d.%m.%Y"))
            erg = aw.tag_konkret(preis, slp["kw"], geraete, pd.Timestamp(tag), realistisch)
            x = erg.index.tz_localize(None)
        else:
            erg = aw.tag_typisch(preis, slp["kw"], geraete, maske, realistisch)
            x = pd.date_range("2000-01-01", periods=len(erg.preis_ct), freq="15min")
            st.caption(f"Mittel über {len(passende)} Tage ({jz}, {tt_name}). Folgetag = gleicher typischer Tag.")
    except ValueError as e:
        st.error(f"Für diesen Tag fehlen Preise: {e}")
        st.stop()

    ref_ct = sum(v.kosten_ref_ct for v in erg.verschiebungen)
    opt_ct = sum(v.kosten_opt_ct for v in erg.verschiebungen)
    haus_ref_ct = float(np.sum(erg.preis_ct * erg.grundlast_kw) * DT_H)       # H25 inkl. Geräte
    haus_opt_ct = haus_ref_ct - (ref_ct - opt_ct)
    m = st.columns(4)
    m[0].metric("Kosten Geräte – wie geplant", f"{ref_ct / 100:.2f} €")
    m[1].metric("Kosten Geräte – optimiert", f"{opt_ct / 100:.2f} €",
                f"-{(ref_ct - opt_ct):.1f} ct ({(ref_ct - opt_ct) / ref_ct * 100:.0f} %)" if ref_ct else None,
                delta_color="inverse")
    m[2].metric("Haushalt H25, Tag + Folgetag", f"{haus_opt_ct / 100:.2f} €",
                f"-{(ref_ct - opt_ct) / haus_ref_ct * 100:.1f} % ggü. {haus_ref_ct / 100:.2f} €", delta_color="inverse")
    m[3].metric("Netzentgelt", "Modul 3" if modul3 else "Standard (fest)")

    last_ref, last_opt = erg.lastgang_kw(False), erg.lastgang_kw(True)
    nachher = erg.grundlast_kw - sum(last_ref.values()) + sum(last_opt.values())
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.05, row_heights=[0.32, 0.4, 0.28],
                        subplot_titles=("Endkundenpreis brutto (ct/kWh)",
                                        "Haushaltslast H25 (Geräte enthalten) vor und nach Verschiebung (kW)",
                                        "Verschobene Leistung je Gerät (kW): unten weggenommen, oben hinzugefügt"))
    fig.add_trace(go.Scatter(x=x, y=erg.preis_ct, line=dict(color=FARBEN["Preis"], shape="hv", width=2),
                             name="Endkundenpreis", hovertemplate="%{y:.2f} ct/kWh"), 1, 1)
    fig.add_trace(go.Scatter(x=x, y=erg.grundlast_kw, fill="tozeroy", line=dict(width=0, shape="hv"),
                             fillcolor=FARBEN["Grundlast"], name="H25 (Standardlastprofil)",
                             hovertemplate="%{y:.2f} kW"), 2, 1)
    fig.add_trace(go.Scatter(x=x, y=nachher, line=dict(color="#222", width=1.8, shape="hv"),
                             name="nach Verschiebung", hovertemplate="%{y:.2f} kW"), 2, 1)
    for name in last_ref:
        delta = last_opt[name] - last_ref[name]
        fig.add_trace(go.Bar(x=x, y=np.where(delta > 0, delta, 0), marker_color=FARBEN[name], name=f"{name} hin",
                             hovertemplate="+%{y:.2f} kW"), 3, 1)
        fig.add_trace(go.Bar(x=x, y=np.where(delta < 0, delta, 0), marker_color=FARBEN[name], opacity=0.4,
                             name=f"{name} weg", hovertemplate="%{y:.2f} kW"), 3, 1)
    for zeile in (1, 2, 3):
        fig.add_vline(x=x[96], line=dict(color="#888", dash="dot"), row=zeile, col=1)
    fig.update_layout(height=760, hovermode="x unified", barmode="relative", bargap=0,
                      legend=dict(orientation="h", y=-0.08), margin=dict(t=40, l=10, r=10))
    fig.update_xaxes(tickformat="%H:%M\n%d.%m." if modus == "Konkreter Tag" else "%H:%M")
    st.plotly_chart(fig, width="stretch")
    if nachher.min() < 0:
        st.warning("Zur geplanten Startzeit braucht ein Gerät mehr Leistung, als das H25 dort enthält – die Last nach "
                   "Verschiebung wird rechnerisch negativ. Grund: Das H25 ist ein Mittelwert vieler Haushalte, in dem "
                   "einzelne Gerätespitzen geglättet sind.")

    zeilen = []
    for g, v in zip(erg.geraete, erg.verschiebungen):
        def fmt(i):
            return (erg.index[i].strftime("%a %H:%M") if erg.index is not None
                    else f"{'Folgetag ' if i >= 96 else ''}{(i % 96) // 4:02d}:{(i % 4) * 15:02d}")
        zeilen.append({"Gerät": g.name, "Start geplant": fmt(v.start_ref), "Start optimal": fmt(v.start_opt),
                       "Verschiebung (h)": (v.start_opt - v.start_ref) * DT_H, "kWh": g.energie_kwh,
                       "Kosten geplant (ct)": v.kosten_ref_ct, "Kosten optimal (ct)": v.kosten_opt_ct,
                       "Ersparnis (ct)": v.ersparnis_ct,
                       "Ø Preis geplant (ct/kWh)": v.kosten_ref_ct / g.energie_kwh,
                       "Ø Preis optimal (ct/kWh)": v.kosten_opt_ct / g.energie_kwh})
    st.dataframe(pd.DataFrame(zeilen).style.format(precision=2), hide_index=True, width="stretch")
    if modus == "Konkreter Tag":
        andere = aw.tag_konkret(endkundenpreis(boerse, tarif, not modul3)["brutto"], slp["kw"], geraete,
                                pd.Timestamp(tag), realistisch)
        e_andere = sum(v.ersparnis_ct for v in andere.verschiebungen)
        st.caption(f"Zum Vergleich mit {'Standard-Netzentgelt' if modul3 else 'Modul 3'}: Ersparnis "
                   f"{e_andere:.1f} ct statt {ref_ct - opt_ct:.1f} ct an diesem Tag.")

# ---------------------------------------------------------------- Tab Preis
with tab_preis:
    if modus == "Konkreter Tag":
        tag_p = tag
        st.caption(f"Gleicher Tag wie im ersten Reiter: {tag_p:%A, %d.%m.%Y}")
    else:
        tag_p = passende[len(passende) // 2]
        st.caption(f"Typischer Tag gewählt – gezeigt wird als Beispiel der {tag_p:%d.%m.%Y}.")
    d = preis_df.loc[str(tag_p)]
    fig4 = go.Figure()
    for spalte, label, farbe in [("boerse", "Börse", "#4c78a8"), ("lieferant", "Lieferant", "#9ecae9"),
                                 ("netz", "Netzentgelt", "#f58518"), ("umlagen", "Umlagen", "#54a24b"),
                                 ("steuern_abgaben", "Stromsteuer + KA", "#b279a2"), ("mwst", "MwSt", "#bab0ac")]:
        fig4.add_scatter(x=d.index.tz_localize(None), y=d[spalte], stackgroup="p", name=label,
                         line=dict(width=0, shape="hv"), fillcolor=farbe)
    fig4.add_scatter(x=d.index.tz_localize(None), y=d["brutto"], name="Brutto", line=dict(color="black", shape="hv"))
    fig4.update_layout(yaxis_title="ct/kWh", hovermode="x unified", height=420, margin=dict(t=10, l=10, r=10),
                       legend=dict(orientation="h", y=1.1))
    st.plotly_chart(fig4, width="stretch")
    st.caption("Bei negativen Börsenpreisen liegt der Börsenanteil unter null; die Fläche stapelt dann nach unten.")


# ---------------------------------------------------------------- Tab Info
with tab_info:
    st.markdown(f"""
**Rechenweg**
- Endkundenpreis brutto = (Börse + Lieferant + Netzentgelt + Stromsteuer + Konzessionsabgabe + Aufschlag besondere Netznutzung + Offshore-Netzumlage + KWKG-Umlage) × (1 + MwSt).
- Lastprofil: BDEW H25 (Monat × Werktag/Samstag/Sonn- und Feiertag, dynamisiert), skaliert auf {verbrauch:.0f} kWh/a. Die Geräte sind im H25 **bereits enthalten** und werden nicht addiert.
- Annahme: Jedes Gerät läuft zur geplanten Startzeit. Verschieben heißt: Geräteleistung zur geplanten Zeit vom H25 abziehen und zur optimalen Zeit hinzufügen. Die Jahresenergie bleibt gleich.
- Ersparnis = Preis × (Gerätelast geplant − Gerätelast optimiert); das übrige H25 kürzt sich heraus.
- Optimierung: alle zulässigen Startzeitpunkte im Viertelstundenraster werden bewertet (vollständige Enumeration, global optimal für einen nicht unterbrechbaren Programmlauf).
- Jahreszeiten meteorologisch (Winter = Dez–Feb usw.). 24.12. und 31.12. gelten wie Samstage.

**Annahmen, die ihr prüfen solltet**
- Lieferantenaufschlag steht auf {tarif.lieferant_aufschlag:.2f} ct/kWh. Ein konstanter Aufschlag ändert die **Ersparnis** nicht, nur die absoluten Kosten.
- Geräteprofile: gemessene Form (DEDDIAG Haus 12, Wenninger et al. 2021, CC BY 4.0), gestreckt und skaliert auf Datenblatt-Laufzeit und -Energie (Bosch WNG24442, SMS6ECW00E) – wie in eurer AP3-Excel.
- Waschmaschine, Trockner und Spülmaschine sind **keine** steuerbaren Verbrauchseinrichtungen nach § 14a EnWG. Modul 3 gilt für sie nur, wenn im Haushalt eine SteuVE (z. B. Wallbox, Wärmepumpe) über denselben Zähler abgerechnet wird.
- Ohne „Nur bekannte Day-Ahead-Preise“ wird perfekte Preisvoraussicht angenommen (Obergrenze der Ersparnis).

**Quellen (Standardwerte 2026)**
- BDEW-Standardlastprofil H25 (2025); Datei aus demandlib (DLR, MIT-Lizenz).
- Day-Ahead-Preise DE-LU: Energy-Charts API, Fraunhofer ISE (api.energy-charts.info).
- Umlagen 2026: netztransparenz.de (Offshore 0,941; Aufschlag bes. Netznutzung 1,559; KWKG 0,446 ct/kWh).
- Stromsteuer 2,05 ct/kWh (StromStG § 3); Konzessionsabgabe Ø 1,666 ct/kWh (BDEW-Strompreisanalyse 2026).
- Netzentgelte und HT/NT-Fenster: RheinNetz GmbH, Preisblätter Strom 2026 (Werte aus eurem Daten-Logbuch).
""")
