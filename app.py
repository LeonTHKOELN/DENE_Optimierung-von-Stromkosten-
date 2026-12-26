"""Streamlit-App: Lastverschiebung von Haushaltsgeräten und E-Auto (DENE, Kohorte 1).

Start:  streamlit run app.py
Die Fachlogik liegt in ``dene_shift`` – diese Datei zeigt nur an.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from dene_shift import auswertung as aw
from dene_shift.geraete import (EAUTO_AKKU_KWH, EAUTO_KM_PRO_TAG, EAUTO_PMIN_1P_KW, EAUTO_PMIN_3P_KW,
                                EAUTO_SOC_MIN, STANDARD_GERAETE, eauto, eauto_km_max, eauto_soc_ankunft)
from dene_shift.haushalt import JAHR, VERBRAUCH_KWH, geraete_kwh, lade_sfh28, restfaktor
from dene_shift.netz import HAUSANSCHLUSS_KW, dimm_profil, mindestleistung_ems
from dene_shift.preise import lade_mitgeliefert
from dene_shift.slp import jahresprofil
from dene_shift.tageskosten import (FIXKOSTEN, HAUSHALT, fixkosten_ct, kosten_dynamisch, kosten_festpreis,
                                    tagesenergie_kwh)
from dene_shift.tarif import STROMSTEUER_2027, Tarif, endkundenpreis

st.set_page_config(page_title="DENE – Dynamischer Stromtarif", layout="wide")

FARBEN = {"Waschmaschine": "#2a78d6", "Wäschetrockner": "#e07b39", "Waschtrockner": "#7b52ab",
          "Spülmaschine": "#1e9e6a", "E-Auto": "#d4a017"}
TAGTYPEN = {"WT": "Werktag", "SA": "Samstag", "FT": "Sonn-/Feiertag"}
WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
SFH28, H25 = "SFH28 (Messung 2019, angepasst auf 2026)", "Standardlastprofil H25"


@st.cache_data(show_spinner="Lade Börsenpreise …")
def preise() -> pd.Series:
    return lade_mitgeliefert(JAHR)[0]


@st.cache_data
def h25_profil() -> pd.DataFrame:
    return jahresprofil(JAHR, VERBRAUCH_KWH, "NW")


@st.cache_data
def sfh28_profil() -> pd.DataFrame:
    return lade_sfh28()


# ---------------------------------------------------------------- Einstellungen
st.title("Lohnt sich der dynamische Stromtarif?")
st.caption("Stromkosten des ganzen Haushalts an einem Tag: Festpreis im Vergleich zum dynamischen Tarif, "
           "mit Geräten wie geplant oder kostenoptimal verschoben.")


def euro(ct: float, vorzeichen: bool = False) -> str:
    return f"{ct / 100:{'+' if vorzeichen else ''}.2f} €".replace(".", ",")


with st.sidebar:
    st.header("Einstellungen")
    basis = st.radio("Haushaltslast für die Rechnung", [SFH28, H25], key="basis",
                     help="Grundlage für Lastdiagramm, Hausanschluss und Haushaltskosten. Beide Profile haben rund 3.100 kWh/a.")
    modul3 = st.toggle("§ 14a Modul 3 (zeitvariables Netzentgelt)", value=True, key="modul3",
                       help="Aus: fester Arbeitspreis 3,78 ct/kWh. An: NT 1,13 / ST 3,78 / HT 6,64 ct/kWh (RheinNetz 2026).")
    steuer27 = st.toggle("Stromsteuer 2027 (0,10 statt 2,05 ct/kWh)", value=False, key="steuer27",
                         help="Gesenkter Satz vom 01.01. bis 31.12.2027 (Haushaltsbegleitgesetz 2027). Alle übrigen "
                              "Preisbestandteile und der Festpreis-Tarif bleiben auf dem Stand 2026.")
    festpreis = st.number_input("Festpreis-Tarif zum Vergleich (ct/kWh brutto)", 10.0, 80.0, 37.3, 0.1,
                                help="Standard: BDEW-Strompreisanalyse 2026, Ø Haushaltsstrompreis 37,3 ct/kWh, "
                                     "Grundpreis anteilig enthalten.")
    aufschlag = st.number_input("Lieferantenaufschlag (ct/kWh netto)", 0.0, 20.0, 0.0, 0.1, key="aufschlag",
                                help="Marge und Vertrieb des Lieferanten. Im Datenlogbuch gibt es dazu keinen Wert, "
                                     "deshalb 0. Bitte aus einem echten Tarif eintragen.")
    st.subheader("Leistungsgrenze")
    grenze_an = st.checkbox("Hausanschluss begrenzen", value=True, key="grenze_an",
                            help="Haushalt + Geräte dürfen diese Leistung nicht überschreiten.")
    grenze_kw = st.number_input("Grenze (kW)", 2.0, 50.0, HAUSANSCHLUSS_KW, 0.5, key="grenze") if grenze_an else None
    dimm_an = st.checkbox("§ 14a-Dimmung simulieren", value=False, key="dimm_an",
                          help="Der Netzbetreiber begrenzt vorübergehend nur die steuerbaren Verbrauchseinrichtungen "
                               "(hier: Wallbox) auf 4,2 kW. Waschen und Spülen laufen normal weiter (BNetzA BK6-22-300).")
    if dimm_an:
        d1, d2 = st.columns(2)
        dimm_start = d1.time_input("Dimmung ab", time(18, 0), step=900, key="dimm_start")
        dimm_h = d2.number_input("Dauer (h)", 0.25, 6.0, 2.0, 0.25, key="dimm_h",
                                 help="Vorbeugend sind höchstens 2 h pro Tag erlaubt.")
    st.subheader("Geräte")
    eauto_flex, pmin_ev = False, 0.0
    geraete = []
    for name, g in STANDARD_GERAETE.items():
        if not st.checkbox(name, value=name in ("Waschtrockner", "Spülmaschine", "E-Auto"), key=f"a_{name}"):
            continue
        if name == "E-Auto":
            akku = st.number_input("Akku netto (kWh)", 20.0, 120.0, EAUTO_AKKU_KWH, 1.0, key="akku")
            soc_ab = st.slider("Ladestand bei Abfahrt (%)", 50, 100, 80, 5, key="soc_ab",
                               help="80 % wie in Stute et al. 2024") / 100
            km_max = eauto_km_max(soc_ab, akku)
            st.session_state["km"] = min(st.session_state.get("km", EAUTO_KM_PRO_TAG), km_max)
            km = st.slider("Gefahrene Strecke (km)", 5, km_max, key="km",
                           help=f"{EAUTO_KM_PRO_TAG} km = mittlere Tagesfahrleistung (KBA). Maximum: bei Ankunft noch "
                                f"{EAUTO_SOC_MIN:.0%} im Akku.")
            st.caption(f"Ladestand bei Ankunft: {eauto_soc_ankunft(km, soc_ab, akku):.0%}")
            g = eauto(km)
            eauto_flex = st.checkbox("Ladung aufteilen und drosseln (bis 11 kW)", value=True, key="evflex",
                                     help="An: die Ladung wird auf die günstigsten Viertelstunden bis zur Abfahrt "
                                          "verteilt (wie Stute et al. 2024). Aus: lädt am Stück mit 11 kW.")
            if eauto_flex:
                phasen = st.selectbox("Kleinste Ladeleistung", ["4,1 kW (dreiphasig)", "1,4 kW (mit Phasenumschaltung)"],
                                      key="pmin", help="Unter 6 A je Phase lädt ein E-Auto nicht (IEC 61851-1).")
                pmin_ev = EAUTO_PMIN_3P_KW if phasen.startswith("4") else EAUTO_PMIN_1P_KW
        h, m = (int(x) for x in g.standard_start.split(":"))
        c1, c2 = st.columns(2)
        start = c1.time_input("Ankunft" if name == "E-Auto" else "Start geplant", time(h, m), step=900, key=f"s_{name}")
        if name == "E-Auto":
            ab = c2.time_input("Abfahrt", time(7, 0), step=900, key="abfahrt")
            flex = ((ab.hour - start.hour) * 60 + ab.minute - start.minute) % 1440 / 60 or 24.0
        else:
            flex = c2.number_input("fertig in max. h", 0.0, 24.0, g.flex_stunden, 0.5, key=f"f_{name}")
        geraete.append(replace(g, standard_start=start.strftime("%H:%M"), flex_stunden=flex))
        st.caption(f"{g.energie_kwh:.2f} kWh, {g.dauer_h:.2f} h".replace(".", ","))

# ---------------------------------------------------------------- Daten
boerse = preise()
TARIF = Tarif(lieferant_aufschlag=aufschlag, **({"stromsteuer": STROMSTEUER_2027} if steuer27 else {}))
preis_df = endkundenpreis(boerse, TARIF, modul3)      # alle Preisbestandteile je Viertelstunde
preis = preis_df["brutto"]
h25, sfh28 = h25_profil(), sfh28_profil()
haushaltsgeraete = [g.name for g in geraete if g.im_h25]       # E-Auto ist in keinem Haushaltsprofil enthalten
abzug_kwh = geraete_kwh(haushaltsgeraete)
faktor = restfaktor(haushaltsgeraete)
haushalt_kw = sfh28["kw"] if basis == SFH28 else h25["kw"]
kurzname = "SFH28" if basis == SFH28 else "H25"

# ---------------------------------------------------------------- Tagauswahl
tag = st.date_input("Tag im Jahr 2026", value=date(JAHR, 2, 10), min_value=date(JAHR, 1, 1),
                    max_value=date(JAHR, 12, 31), format="DD.MM.YYYY", key="tag")
quelltag = sfh28.loc[str(tag), "quelltag_2019"].iloc[0]
st.caption(f"{WOCHENTAGE[tag.weekday()]} · Tagtyp: {TAGTYPEN[h25.loc[str(tag), 'tagtyp'].iloc[0]]} · "
           f"SFH28: {sfh28.loc[str(tag), 'kw'].sum() / 4:.1f} kWh".replace(".", ",")
           + f" (Lastprofil vom {quelltag:%d.%m.%Y}) · "
           + f"H25: {h25.loc[str(tag), 'kw'].sum() / 4:.1f} kWh".replace(".", ","))


def haushaltsdiagramm(name: str, last_kw: pd.Series, farbe: str, geplant: dict | None) -> go.Figure:
    """Lastgang je Viertelstunde für Tag und Folgetag: unverändert und mit den Geräten wie geplant."""
    anfang = pd.Timestamp(tag, tz=last_kw.index.tz)
    y = last_kw[(last_kw.index >= anfang) & (last_kw.index < anfang + pd.DateOffset(days=2))]
    x = y.index.tz_localize(None)
    f = go.Figure()
    f.add_scatter(x=x, y=y, name=f"{name} unverändert", line=dict(color=farbe, width=2, shape="hv"))
    haushalt = [p for n, p in (geplant or {}).items() if n != "E-Auto"]
    if haushalt:
        f.add_scatter(x=x, y=y * faktor + sum(haushalt), name="Restlast + gemessene Geräte (geplant)",
                      line=dict(color="#7b52ab", width=1.2, shape="hv"))
    f.add_vline(x=pd.Timestamp(tag) + pd.Timedelta(days=1), line=dict(color="#999", dash="dot"))
    f.update_layout(height=340, hovermode="x unified", legend=dict(orientation="h", y=-0.3),
                    margin=dict(t=10, l=10, r=10, b=10))
    f.update_traces(hovertemplate="%{y:.2f} kW")
    f.update_xaxes(tickformat="%H:%M\n%d.%m.", title_text="Uhrzeit (Ortszeit, Tag und Folgetag)")
    f.update_yaxes(title_text="Leistung in kW", rangemode="tozero")
    return f


def zeige_haushaltslast(geplant: dict | None = None) -> None:
    st.subheader("Haushaltslast SFH28 im Jahr 2026")
    st.caption("Annahme: 2019 gemessener Haushaltsstrom ohne Wärmepumpe und E-Auto, nach Wochentag und Feiertag "
               "auf 2026 übertragen.")
    st.plotly_chart(haushaltsdiagramm("SFH28", sfh28["kw"], "#1e7d8c", geplant), width="stretch", key="fig_sfh28")
    with st.expander("Standardlastprofil H25 (BDEW)", expanded=False):
        st.caption("Mittelwert vieler Haushalte, skaliert auf den Jahresverbrauch von SFH28 (3.099 kWh).")
        st.plotly_chart(haushaltsdiagramm("H25", h25["kw"], "#4a5a70", geplant), width="stretch", key="fig_h25")


mit_preis = preis.notna().groupby(preis.index.date).all()      # Tage mit vollständigen Börsenpreisen
letzter_preistag = max(mit_preis.index[mit_preis])
if not mit_preis[tag]:
    st.info(f"Für diesen Tag enthält das Datenlogbuch keine Börsenpreise (vorhanden bis {letzter_preistag:%d.%m.%Y}). "
            "Kosten und Optimierung sind deshalb nicht möglich, angezeigt wird nur die Haushaltslast.")
    zeige_haushaltslast()
    st.stop()

deckel = None
if dimm_an:
    beginn = pd.Timestamp.combine(tag, dimm_start).tz_localize(preis.index.tz, nonexistent="shift_forward", ambiguous=True)
    i0 = preis.index.searchsorted(pd.Timestamp(tag, tz=preis.index.tz))
    i2 = preis.index.searchsorted(pd.Timestamp(tag, tz=preis.index.tz) + pd.DateOffset(days=2))
    deckel = dimm_profil(preis.index[i0:i2], beginn, dimm_h, mindestleistung_ems(1))
erg = aw.tag_konkret(preis, haushalt_kw * faktor, geraete, pd.Timestamp(tag), grenze_kw=grenze_kw,
                     eauto_flexibel=eauto_flex, eauto_pmin_kw=pmin_ev, steuve_grenze_kw=deckel)
if erg.status == "Grenze unerfüllbar":
    st.error(f"Mit der Leistungsgrenze von {grenze_kw:.1f} kW gibt es keine zulässige Lösung "
             f"(Solver-Status: {erg.status}). Grenze erhöhen oder Zeitfenster verlängern. "
             "Angezeigt wird die Lösung ohne Grenze.")
x = erg.index.tz_localize(None)
bepreist = np.isfinite(erg.preis_ct)
if not bepreist.all():
    st.info("Für den Folgetag fehlen Börsenpreise im Datenlogbuch. Die Geräte werden nur in Stunden mit bekanntem Preis geplant.")
if any((p[~bepreist] > 1e-6).any() for o in (False, True) for p in erg.lastgang_kw(o).values()):
    st.warning("Ein Gerät läuft in Stunden ohne Börsenpreis. Die Kosten sind dadurch zu niedrig. Bitte früher starten.")

# ---------------------------------------------------------------- Tageskosten des ganzen Haushalts
kosten_ref, kosten_opt = erg.kosten_ct(False), erg.kosten_ct(True)
ref, opt = sum(kosten_ref.values()), sum(kosten_opt.values())
energie = tagesenergie_kwh(erg, tag)
kwh_tag = sum(energie.values())
fix_ct = fixkosten_ct(modul3)
vergleich = {"Festpreis": kosten_festpreis(erg, tag, festpreis)}
if geraete:
    vergleich["Dynamisch, wie geplant"] = kosten_dynamisch(erg, tag, False, fix_ct)
DYN = "Dynamisch, optimiert" if geraete else "Dynamisch"
vergleich[DYN] = kosten_dynamisch(erg, tag, True, fix_ct)
summe = {name: sum(k.values()) for name, k in vergleich.items()}
k_fest, k_opt = summe["Festpreis"], summe[DYN]

st.markdown(f"**Tageskosten des ganzen Haushalts** ({kwh_tag:.1f} kWh, davon {energie[HAUSHALT]:.1f} kWh "
            .replace(".", ",") + f"{'Restlast' if geraete else 'Haushaltslast'} {kurzname})")
k = st.columns(4 if geraete else 3)
k[0].metric("Festpreis", euro(k_fest), help=f"{kwh_tag:.1f} kWh × {festpreis:.1f} ct/kWh".replace(".", ","))
if geraete:
    k_ref = summe["Dynamisch, wie geplant"]
    k[1].metric("Dynamisch, wie geplant", euro(k_ref), f"{euro(k_ref - k_fest, True)} ggü. Festpreis", delta_color="inverse",
                delta_arrow="off")
k[-2].metric(DYN, euro(k_opt), f"{euro(k_opt - k_fest, True)} ggü. Festpreis",
             delta_color="inverse", delta_arrow="off")
k[-1].metric("Ø Preis dynamisch" + (", optimiert" if geraete else ""), f"{k_opt / kwh_tag:.1f} ct/kWh".replace(".", ","),
             f"Festpreis {festpreis:.1f} ct/kWh".replace(".", ","), delta_color="off", delta_arrow="off",
             help="Tageskosten geteilt durch Tagesverbrauch, inklusive Fixkosten")

# Ein Balken je Tarif, zusammengesetzt aus Haushaltslast, Geräten und Fixkosten
balken = go.Figure()
for teil in [HAUSHALT, *(g.name for g in geraete), FIXKOSTEN]:
    werte = [v.get(teil, 0) for v in vergleich.values()]
    balken.add_bar(y=list(vergleich), x=[w / 100 for w in werte], name=teil, orientation="h",
                   marker_color={HAUSHALT: "#9aa5b1", FIXKOSTEN: "#5b6470"}.get(teil) or FARBEN[teil],
                   text=[euro(w) if w else "" for w in werte], textposition="inside", insidetextanchor="middle",
                   textangle=0, hovertemplate="%{x:.2f} €")
for name, v in vergleich.items():
    balken.add_annotation(y=name, x=sum(max(w, 0) for w in v.values()) / 100, text=f"<b>{euro(summe[name])}</b>",
                          showarrow=False, xanchor="left", xshift=6)
balken.add_vline(x=k_fest / 100, line=dict(color="#d1495b", dash="dash", width=2))
balken.update_layout(barmode="relative", height=130 + 62 * len(vergleich), margin=dict(t=10, l=10, r=60, b=10),
                     legend=dict(orientation="h", y=-0.3, traceorder="normal"), hovermode="y unified",
                     uniformtext=dict(minsize=10, mode="hide"))
balken.update_yaxes(autorange="reversed")
balken.update_xaxes(title_text="Stromkosten des Tages in €, gestrichelt: Festpreis", rangemode="tozero")
with st.expander("Kosten je Verbraucher und Tarif", expanded=False):
    st.plotly_chart(balken, width="stretch", key="fig_tarife")

# ---------------------------------------------------------------- Preisbestandteile
tag_d = preis_df.loc[str(tag)]
b = tag_d["boerse"].astype(float)
if modul3:
    netz_text = (f"NT {TARIF.netz_m3_nt:.2f} (23:45–05:45) · ST {TARIF.netz_m3_st:.2f} · "
                 f"HT {TARIF.netz_m3_ht:.2f} (17:00–19:30)")
else:
    netz_text = f"{TARIF.netz_standard:.2f} fest"
with st.expander("Preisbestandteile (ct/kWh, netto)", expanded=False):
    st.dataframe(pd.DataFrame([
    ("Börsenpreis Day-Ahead", f"Ø {b.mean():.2f} · min {b.min():.2f} · max {b.max():.2f} (an diesem Tag)", "Energy-Charts"),
    ("Netzentgelt (Arbeitspreis)", netz_text, "RheinNetz 2026"),
    ("Aufschlag besondere Netznutzung (§ 19 StromNEV)", f"{TARIF.p19_aufschlag:.3f}", "netztransparenz.de 2026"),
    ("Offshore-Netzumlage", f"{TARIF.offshore_umlage:.3f}", "netztransparenz.de 2026"),
    ("KWKG-Umlage", f"{TARIF.kwkg_umlage:.3f}", "netztransparenz.de 2026"),
    ("Stromsteuer", f"{TARIF.stromsteuer:.3f}", "Haushaltsbegleitgesetz 2027" if steuer27 else "StromStG § 3"),
    ("Konzessionsabgabe (Ø)", f"{TARIF.konzessionsabgabe:.3f}", "BDEW 2026"),
    ("Lieferantenaufschlag", f"{TARIF.lieferant_aufschlag:.2f} (Eingabe in der Seitenleiste)", "–"),
    ("Umsatzsteuer", f"{TARIF.mwst:.0%} auf die Summe", "UStG"),
    ("= Endpreis brutto", f"Ø {tag_d['brutto'].mean():.2f} · min {tag_d['brutto'].min():.2f} · "
                          f"max {tag_d['brutto'].max():.2f} (an diesem Tag)", ""),
], columns=["Bestandteil", "Wert", "Quelle"]), hide_index=True, width="stretch")

# ---------------------------------------------------------------- Diagramm
last_ref, last_opt = erg.lastgang_kw(False), erg.lastgang_kw(True)
fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.09, row_heights=[0.5, 0.5],
                    subplot_titles=("Strompreis je Viertelstunde: Bestandteile (Flächen) und Endpreis brutto (Linie)",
                                    f"Last: Restlast {kurzname} + Geräte optimiert (Flächen), wie geplant (gestrichelt)"
                                    if geraete else f"Haushaltslast {kurzname}"))
tag_df = preis_df.loc[erg.index[0]:erg.index[-1]]
BESTANDTEILE = [("boerse", "Börsenpreis", "#4c78a8"), ("netz", "Netzentgelt", "#f58518"),
                ("umlagen", "Umlagen (§ 19, Offshore, KWKG)", "#54a24b"),
                ("steuern_abgaben", "Stromsteuer + Konzessionsabgabe", "#b279a2"), ("mwst", "MwSt 19 %", "#bab0ac")]
for spalte, label, farbe in BESTANDTEILE:
    fig.add_scatter(x=x, y=tag_df[spalte].to_numpy(dtype=float), name=label, stackgroup="p", fillcolor=farbe,
                    line=dict(width=0, shape="hv"), legendgroup="preis", row=1, col=1)
fig.add_scatter(x=x, y=erg.preis_ct, name="Endpreis brutto", line=dict(color="#111", shape="hv", width=2),
                legendgroup="preis", row=1, col=1)
fig.add_scatter(x=x, y=[festpreis] * len(x), name=f"Festpreis-Tarif ({festpreis:.1f} ct/kWh)",
                line=dict(color="#d1495b", dash="dash", width=2), legendgroup="preis", row=1, col=1)
fig.add_scatter(x=x, y=erg.grundlast_kw, name=f"Restlast {kurzname}" if geraete else f"Haushaltslast {kurzname}", stackgroup="l", fillcolor="#c9ced6",
                line=dict(width=0, shape="hv"), row=2, col=1)
for name, p in last_opt.items():
    fig.add_scatter(x=x, y=p, name=name, stackgroup="l", fillcolor=FARBEN[name],
                    line=dict(width=0, shape="hv"), row=2, col=1)
fig.add_scatter(x=x, y=erg.grundlast_kw + sum(last_ref.values()), name="wie geplant",
                line=dict(color="#222", dash="dash", width=1.5, shape="hv"), row=2, col=1)
fig.add_vline(x=pd.Timestamp(tag) + pd.Timedelta(days=1), line=dict(color="#999", dash="dot"))
if grenze_kw is not None and geraete:
    fig.add_hline(y=grenze_kw, line=dict(color="#d1495b", width=1.5, dash="dashdot"), row=2, col=1,
                  annotation_text=f"Leistungsgrenze {grenze_kw:.1f} kW", annotation_position="top left")
if dimm_an:
    dimm_x = beginn.tz_localize(None)
    fig.add_vrect(x0=dimm_x, x1=dimm_x + pd.Timedelta(hours=dimm_h), fillcolor="#d1495b", opacity=0.12, line_width=0,
                  row=2, col=1, annotation_text="§ 14a: Wallbox max. 4,2 kW", annotation_position="top left")
# Day-Ahead-Auktion (EPEX, Gebotsschluss 12:00): Preise für den Folgetag stehen gegen 13:00 Uhr fest.
bekannt = pd.Timestamp(tag) + pd.Timedelta(hours=13)
fig.add_vrect(x0=x[0], x1=bekannt, fillcolor="#2a78d6", opacity=0.06, line_width=0)
fig.add_vline(x=bekannt, line=dict(color="#2a78d6", width=2))
fig.add_annotation(x=bekannt, y=0.04, yref="y domain", yanchor="bottom", xanchor="left", showarrow=False,
                   text=" ab ca. 13:00 Preise für den Folgetag bekannt ", font=dict(color="#2a78d6", size=11),
                   bgcolor="rgba(255,255,255,0.85)")
fig.update_layout(height=760, hovermode="x unified", legend=dict(orientation="h", y=-0.16),
                  margin=dict(t=40, l=10, r=10))
fig.update_traces(hovertemplate="%{y:.2f}")
fig.update_xaxes(tickformat="%H:%M\n%d.%m.")
fig.update_xaxes(title_text="Uhrzeit (Ortszeit, Tag und Folgetag)", row=2, col=1)
fig.update_yaxes(title_text="Preis in ct/kWh", row=1, col=1)
fig.update_yaxes(title_text="Leistung in kW", row=2, col=1)
st.plotly_chart(fig, width="stretch", key="fig_haupt")

# ---------------------------------------------------------------- Tabelle
def _zeitraum(p: "np.ndarray") -> str:
    an = np.flatnonzero(p > 1e-6)
    if len(an) == 0:
        return "–"
    von, bis = erg.index[an[0]], erg.index[an[-1]] + pd.Timedelta(minutes=15)
    luecke = len(an) < an[-1] - an[0] + 1
    return f"{WOCHENTAGE[von.weekday()][:2]} {von:%H:%M}–{bis:%H:%M}" + (" (mit Pausen)" if luecke else "")


if geraete:
    st.subheader("Beitrag der einzelnen Geräte")
    st.markdown(f"Verschieben spart an diesem Tag **{euro(ref - opt)}**"
                + (f" ({(ref - opt) / ref * 100:.0f} % der Gerätekosten)." if ref > 0 else "."))
    last_ref_t, last_opt_t = erg.lastgang_kw(False), erg.lastgang_kw(True)
    gesamt_ref = erg.grundlast_kw + sum(last_ref_t.values())
    gesamt_opt = erg.grundlast_kw + sum(last_opt_t.values())
    st.caption("Optimierung: **MILP** (PuLP, Solver CBC)"
               + (f" · Leistungsgrenze {grenze_kw:.1f} kW" if grenze_kw else "")
               + f" · Höchstlast wie geplant {gesamt_ref.max():.1f} kW → optimiert {gesamt_opt.max():.1f} kW")
    st.dataframe(pd.DataFrame([{
        "Gerät": g.name,
        "Läuft geplant": _zeitraum(last_ref_t[g.name]),
        "Läuft optimal": _zeitraum(last_opt_t[g.name]),
        "kWh": round(g.energie_kwh, 2),
        "Kosten geplant (€)": f"{kosten_ref[g.name] / 100:.2f}",
        "Kosten optimal (€)": f"{kosten_opt[g.name] / 100:.2f}",
        "Ersparnis (€)": f"{(kosten_ref[g.name] - kosten_opt[g.name]) / 100:.2f}",
    } for g in erg.geraete]), hide_index=True, width="stretch")

zeige_haushaltslast(last_ref)

with st.expander("So wird gerechnet"):
    st.markdown(f"""
- **Strompreis** = (Börse + Lieferant + Netzentgelt + Umlagen + Stromsteuer + Konzessionsabgabe) × 1,19,
  je Viertelstunde – Werte siehe Tabelle „Preisbestandteile“. Fixkosten kommen getrennt dazu.
- **Tageskosten** = Haushaltslast von 0 bis 24 Uhr + an diesem Tag geplante Geräteläufe + Fixkosten je Tag. Die Energiemenge
  ist in allen Tarifen gleich.
- **Fixkosten dynamisch:** Netz-Grundpreis 150 €/a netto (RheinNetz 2026). Mit Modul 3 abzüglich 95,58 €/a netto, weil es Modul 3
  nur zusammen mit der pauschalen Reduzierung nach Modul 1 gibt. Beides × 1,19 / 365. Grundpreis des Lieferanten und Smart Meter sind nicht enthalten.
  Modul 1 und 3 setzen eine steuerbare Verbrauchseinrichtung voraus, z. B. die Wallbox.
- **Daten:** Stand des Excel-Datenlogbuchs. Aktualisieren mit `python daten_aus_logbuch.py <Logbuch.xlsx>`.
- **Haushalt SFH28 (Annahme):** gemessene Viertelstundenwerte 2019 (WPuQ), übertragen auf 2026. Jeder Tag bekommt
  einen Tag aus 2019 mit gleichem Tagtyp, in der Regel mit gleichem Wochentag (Feiertage NRW).
- **Haushalt H25:** BDEW-Standardlastprofil, skaliert auf den Verbrauch von SFH28 ({VERBRAUCH_KWH:.0f} kWh/a).
- **Restlast:** Ausgewählte Haushaltsgeräte sind in beiden Profilen schon enthalten. Ihr Jahresverbrauch wird mit einem
  Faktor aus jeder Viertelstunde herausgerechnet: 1 − {abzug_kwh:.0f} / {VERBRAUCH_KWH:.0f} = {faktor:.4f}. Waschen und Trocknen
  zählen dabei nur einmal, auch wenn Waschmaschine und Waschtrockner gewählt sind.
- **Festpreis-Tarif:** einheitlicher Preis je kWh zu jeder Uhrzeit (rote gestrichelte Linie). Standard 37,3 ct/kWh
  = Ø Haushaltsstrompreis 2026 laut BDEW-Strompreisanalyse, Grundpreis anteilig enthalten. Das ist ein bundesweiter
  Durchschnitt mit 9,24 ct/kWh Netzentgelt. Der dynamische Tarif rechnet mit RheinNetz (3,78 ct/kWh plus Grundpreis). Ein Teil
  des Unterschieds kommt deshalb vom Netzgebiet und nicht vom dynamischen Tarif.
- **Geräte:** gemessene Mittelprofile, DEDDIAG Haus 12 (Wenninger et al. 2021). **E-Auto:** VW ID.7 Pro,
  18,1 kWh/100 km inkl. Ladeverluste (ADAC), Akku 77 kWh netto, 11-kW-Wallbox; Ladeenergie = km × 0,181 kWh.
- **Optimal (MILP):** Alle Geräte werden gemeinsam kostenminimal geplant (PuLP, Solver CBC), über Tag und Folgetag
  in Viertelstunden. Waschtrockner, Waschmaschine, Trockner und Spülmaschine sind feste, nicht unterbrechbare Blöcke
  (Binärvariable je möglicher Startzeit zwischen geplantem Start und „fertig in max. h“). Das E-Auto lädt je
  Viertelstunde gar nicht oder mit mindestens 6 A je Phase bis 11 kW zwischen Ankunft und Abfahrt, bis der
  gewählte Ladestand erreicht ist. Vergleich „wie geplant“: laden ab Ankunft mit der höchsten erlaubten Leistung.
  Der Hausanschluss begrenzt Haushalt + Geräte. Die § 14a-Dimmung begrenzt nur die Wallbox.
- **Validierung:** Ohne Grenze und mit E-Auto am Stück liefert das MILP dieselben Kosten wie das vollständige
  Durchrechnen aller Startzeiten je Gerät (automatischer Test).
- Die Preise im Fenster gelten als bekannt. Tatsächlich stehen die Preise des Folgetags erst nach der Day-Ahead-Auktion
  gegen 13:00 Uhr fest (blaue Linie). Wer vorher plant, kennt nur die Preise bis Mitternacht (blau hinterlegt). Die Wallbox ist eine steuerbare Verbrauchseinrichtung nach § 14a;
  Waschmaschine, Trockner und Spülmaschine sind es nicht (Modul 3 gilt für sie nur bei gemeinsamem Zähler).
""")
