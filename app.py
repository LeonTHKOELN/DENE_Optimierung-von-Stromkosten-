"""Streamlit-App: Lastverschiebung von Haushaltsgeräten und E-Auto (DENE, Kohorte 1).

Start:  streamlit run app.py
Die Fachlogik liegt in ``dene_shift`` – diese Datei zeigt nur an.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import time

import numpy as np
import pandas as pd
import streamlit as st
from plotly.subplots import make_subplots

from dene_shift import auswertung as aw
from dene_shift.geraete import (EAUTO_AKKU_KWH, EAUTO_KM_PRO_TAG, EAUTO_PMIN_1P_KW, EAUTO_PMIN_3P_KW,
                                EAUTO_SOC_MIN, STANDARD_GERAETE, eauto, eauto_km_max, eauto_soc_ankunft)
from dene_shift.netz import HAUSANSCHLUSS_KW, dimm_profil, mindestleistung_ems
from dene_shift.preise import lade_mitgeliefert
from dene_shift.slp import jahresprofil
from dene_shift.tarif import STROMSTEUER_2027, Tarif, endkundenpreis

st.set_page_config(page_title="DENE – Lastverschiebung", layout="wide")

FARBEN = {"Waschmaschine": "#2a78d6", "Wäschetrockner": "#e07b39", "Waschtrockner": "#7b52ab",
          "Spülmaschine": "#1e9e6a", "E-Auto": "#d4a017"}
VERBRAUCH_KWH = 3500          # 3-Personen-Haushalt ohne E-Auto, Stromspiegel 2025 (AP3-Excel)
TAGTYPEN = {"Werktag": "WT", "Samstag": "SA", "Sonn-/Feiertag": "FT"}


@st.cache_data(show_spinner="Lade Börsenpreise …")
def preise(jahr: int) -> pd.Series:
    return lade_mitgeliefert(jahr)[0]


@st.cache_data
def h25_original(jahr: int) -> pd.Series:
    return jahresprofil(jahr, VERBRAUCH_KWH, "NW")["kw"]


@st.cache_data
def lastprofil(jahr: int, kwh: float) -> pd.DataFrame:
    return jahresprofil(jahr, kwh, "NW")


# ---------------------------------------------------------------- Einstellungen
st.title("Lastverschiebung mit dynamischem Stromtarif")
st.caption("Börsenpreis (Energy-Charts) + Preisbestandteile 2026 → Endkundenpreis je Viertelstunde. "
           "Vergleich: Geräte laufen wie geplant oder werden gemeinsam kostenoptimal geplant (MILP).")

with st.sidebar:
    st.header("Einstellungen")
    jahr = st.selectbox("Jahr der Börsenpreise", [2026, 2025])
    modul3 = st.toggle("§ 14a Modul 3 (zeitvariables Netzentgelt)", value=True,
                       help="Aus: fester Arbeitspreis 3,78 ct/kWh. An: NT 1,13 / ST 3,78 / HT 6,64 ct/kWh (RheinNetz 2026).")
    steuer27 = st.toggle("Stromsteuer 2027 (0,10 statt 2,05 ct/kWh)", value=False, key="steuer27",
                         help="Gesenkter Satz vom 01.01. bis 31.12.2027 (Haushaltsbegleitgesetz 2027). Alle übrigen "
                              "Preisbestandteile und der Festpreis-Tarif bleiben auf dem Stand 2026.")
    festpreis = st.number_input("Festpreis-Tarif zum Vergleich (ct/kWh brutto)", 10.0, 80.0, 37.0, 0.5,
                                help="Standard: BDEW-Strompreisanalyse 2026, Ø Haushaltsstrompreis 37,0 ct/kWh "
                                     "(enthält den Grundpreis anteilig – der dynamische Preis hier nicht).")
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
boerse = preise(jahr)
TARIF = Tarif(stromsteuer=STROMSTEUER_2027) if steuer27 else Tarif()
preis_df = endkundenpreis(boerse, TARIF, modul3)      # alle Preisbestandteile je Viertelstunde
preis = preis_df["brutto"]
# Restlast: H25 auf Haushaltsverbrauch minus Haushaltsgeräte skaliert (E-Auto ist nicht im H25)
geraete_kwh = sum(g.energie_kwh * g.zyklen_pro_woche * 365 / 7 for g in geraete if g.im_h25)
slp = lastprofil(jahr, VERBRAUCH_KWH - geraete_kwh)

# ---------------------------------------------------------------- Tagauswahl
c1, c2 = st.columns(2)
jz = c1.selectbox("Jahreszeit", ["Winter", "Frühling", "Sommer", "Herbst"], key="jz")
tt = c2.selectbox("Tagtyp", list(TAGTYPEN), key="tt")
voll = preis.notna().groupby(preis.index.date).all()           # nur Tage mit vollständigen Preisen
maske = ((slp["jahreszeit"] == jz) & (slp["tagtyp"] == TAGTYPEN[tt])).to_numpy() \
    & voll.reindex(preis.index.date).to_numpy()
tage = sorted(set(slp.index[maske].date))
if not tage:
    st.warning("Für diese Auswahl gibt es keine Tage mit vollständigen Börsenpreisen.")
    st.stop()
tag = st.select_slider("Datum", options=tage, value=tage[len(tage) // 2],
                       format_func=lambda d: d.strftime("%a %d.%m.%Y"))

deckel = None
if dimm_an:
    beginn = pd.Timestamp.combine(tag, dimm_start).tz_localize(preis.index.tz, nonexistent="shift_forward", ambiguous=True)
    i0 = preis.index.searchsorted(pd.Timestamp(tag, tz=preis.index.tz))
    i2 = preis.index.searchsorted(pd.Timestamp(tag, tz=preis.index.tz) + pd.DateOffset(days=2))
    deckel = dimm_profil(preis.index[i0:i2], beginn, dimm_h, mindestleistung_ems(1))
erg = aw.tag_konkret(preis, slp["kw"], geraete, pd.Timestamp(tag), grenze_kw=grenze_kw, eauto_flexibel=eauto_flex,
                     eauto_pmin_kw=pmin_ev, steuve_grenze_kw=deckel)
if erg.status == "Grenze unerfüllbar":
    st.error(f"Mit der Leistungsgrenze von {grenze_kw:.1f} kW gibt es keine zulässige Lösung "
             f"(Solver-Status: {erg.status}). Grenze erhöhen oder Zeitfenster verlängern. "
             "Angezeigt wird die Lösung ohne Grenze.")
x = erg.index.tz_localize(None)

# ---------------------------------------------------------------- Kennzahlen
kosten_ref, kosten_opt = erg.kosten_ct(False), erg.kosten_ct(True)
ref, opt = sum(kosten_ref.values()), sum(kosten_opt.values())
kwh_geraete = sum(g.energie_kwh for g in erg.geraete)
fest = kwh_geraete * festpreis
if geraete:
    st.markdown(f"**Kosten der ausgewählten Geräte** ({kwh_geraete:.2f} kWh)".replace(".", ","))
    k = st.columns(4)
    k[0].metric("Festpreis-Tarif", f"{fest / 100:.2f} €", help=f"{kwh_geraete:.2f} kWh × {festpreis:.1f} ct/kWh")
    k[1].metric("Dynamisch, wie geplant", f"{ref / 100:.2f} €", f"{(ref - fest) / 100:+.2f} € ggü. Festpreis",
                delta_color="inverse")
    k[2].metric("Dynamisch, optimiert", f"{opt / 100:.2f} €", f"{(opt - fest) / 100:+.2f} € ggü. Festpreis",
                delta_color="inverse")
    k[3].metric("Ersparnis durch Verschieben", f"{(ref - opt) / 100:.2f} €",
                f"{(ref - opt) / ref * 100:.0f} %" if ref > 0 else None)
else:
    st.info("Kein Gerät ausgewählt – angezeigt wird nur die Grundlast (H25 auf 3.500 kWh/a) mit dem Strompreis.")
rest_kwh = float(erg.grundlast_kw.sum() * 0.25)
rest_dyn = float((erg.grundlast_kw * erg.preis_ct).sum() * 0.25)
if geraete:
    haushalt_text = (f"dynamisch wie geplant {(rest_dyn + ref) / 100:.2f} € · "
                     f"dynamisch optimiert {(rest_dyn + opt) / 100:.2f} €")
else:
    haushalt_text = f"dynamisch {rest_dyn / 100:.2f} €"
st.caption(f"Ganzer Haushalt, Tag + Folgetag ({rest_kwh + kwh_geraete:.1f} kWh): Festpreis "
           f"{(rest_kwh + kwh_geraete) * festpreis / 100:.2f} € · {haushalt_text}. "
           "Der Festpreis enthält den Grundpreis anteilig, der dynamische Preis nicht.")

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
    ("Lieferantenaufschlag", f"{TARIF.lieferant_aufschlag:.2f} (Annahme, offen)", "–"),
    ("Umsatzsteuer", f"{TARIF.mwst:.0%} auf die Summe", "UStG"),
    ("= Endpreis brutto", f"Ø {tag_d['brutto'].mean():.2f} · min {tag_d['brutto'].min():.2f} · "
                          f"max {tag_d['brutto'].max():.2f} (an diesem Tag)", ""),
], columns=["Bestandteil", "Wert", "Quelle"]), hide_index=True, width="stretch")

# ---------------------------------------------------------------- Diagramm
last_ref, last_opt = erg.lastgang_kw(False), erg.lastgang_kw(True)
fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.07, row_heights=[0.36, 0.36, 0.28],
                    subplot_titles=("Strompreis je Viertelstunde: Bestandteile (Flächen) und Endpreis brutto (Linie)",
                                    "Last: Restlast + Geräte optimiert (Flächen), wie geplant (gestrichelt)"
                                    if geraete else "Grundlast: BDEW-Standardlastprofil H25 (3.500 kWh/a)",
                                    "Haushalt ohne E-Auto: H25 unverändert vs. Restlast + gemessene Geräte (geplant)"
                                    if geraete else "H25 unverändert"))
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
fig.add_scatter(x=x, y=erg.grundlast_kw, name="Restlast H25" if geraete else "Grundlast H25", stackgroup="l", fillcolor="#c9ced6",
                line=dict(width=0, shape="hv"), row=2, col=1)
for name, p in last_opt.items():
    fig.add_scatter(x=x, y=p, name=name, stackgroup="l", fillcolor=FARBEN[name],
                    line=dict(width=0, shape="hv"), row=2, col=1)
h25 = h25_original(jahr).loc[erg.index[0]:erg.index[-1]].to_numpy()
haushalt_geplant = erg.grundlast_kw + sum(p for n, p in last_ref.items() if n != "E-Auto")
fig.add_scatter(x=x, y=h25, name=f"H25 unverändert ({VERBRAUCH_KWH} kWh, Geräte als Mittelwert)",
                line=dict(color="#4a5a70", width=2, shape="hv"), row=3, col=1)
fig.add_scatter(x=x, y=haushalt_geplant, name="Restlast + gemessene Geräte (geplant)",
                line=dict(color="#7b52ab", width=1.2, shape="hv"), row=3, col=1)
fig.add_scatter(x=x, y=erg.grundlast_kw + sum(last_ref.values()), name="wie geplant",
                line=dict(color="#222", dash="dash", width=1.5, shape="hv"), row=2, col=1)
fig.add_vline(x=x[96], line=dict(color="#999", dash="dot"))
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
fig.update_layout(height=860, hovermode="x unified", legend=dict(orientation="h", y=-0.1),
                  margin=dict(t=40, l=10, r=10))
fig.update_traces(hovertemplate="%{y:.2f}")
fig.update_xaxes(tickformat="%H:%M\n%d.%m.")
fig.update_xaxes(title_text="Uhrzeit (Ortszeit, Tag und Folgetag)", row=3, col=1)
fig.update_yaxes(title_text="Preis in ct/kWh", row=1, col=1)
fig.update_yaxes(title_text="Leistung in kW", row=2, col=1)
fig.update_yaxes(title_text="Leistung in kW", row=3, col=1)
st.plotly_chart(fig, width="stretch")

# ---------------------------------------------------------------- Tabelle
def _zeitraum(p: "np.ndarray") -> str:
    an = np.flatnonzero(p > 1e-6)
    if len(an) == 0:
        return "–"
    von, bis = erg.index[an[0]], erg.index[an[-1]] + pd.Timedelta(minutes=15)
    luecke = len(an) < an[-1] - an[0] + 1
    return f"{von:%a %H:%M}–{bis:%H:%M}" + (" (mit Pausen)" if luecke else "")


if geraete:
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

with st.expander("So wird gerechnet"):
    st.markdown(f"""
- **Strompreis** = (Börse + Lieferant + Netzentgelt + Umlagen + Stromsteuer + Konzessionsabgabe) × 1,19,
  je Viertelstunde – Werte siehe Tabelle „Preisbestandteile“. Grundpreis und Messstellenbetrieb sind Fixkosten und fehlen.
- **Haushalt:** BDEW-Standardlastprofil H25. Waschen und Spülen sind im H25 eigentlich enthalten, deshalb wird ihr
  Jahresverbrauch herausgerechnet: {VERBRAUCH_KWH} − {geraete_kwh:.0f} = {VERBRAUCH_KWH - geraete_kwh:.0f} kWh/a.
- **Festpreis-Tarif:** einheitlicher Preis je kWh zu jeder Uhrzeit (rote gestrichelte Linie). Standard 37,0 ct/kWh
  = Ø Haushaltsstrompreis 2026 laut BDEW-Strompreisanalyse; darin ist der Grundpreis anteilig enthalten, im
  dynamischen Preis hier nicht (Grundpreis, Messstellenbetrieb fehlen) – der Vergleich bevorzugt den dynamischen Tarif leicht.
- **Unteres Diagramm:** das H25 unverändert auf {VERBRAUCH_KWH} kWh skaliert – so wie es der BDEW veröffentlicht,
  mit den Geräten als glattem Mittelwert vieler Haushalte. Zum Vergleich mit Restlast + echten Geräteprofilen.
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
