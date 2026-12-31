"""Streamlit-App: Lastverschiebung von Haushaltsgeräten und E-Auto (DENE, Kohorte 1).

Start:  streamlit run app.py
Die Fachlogik liegt in ``dene_shift`` – diese Datei zeigt nur an.
"""
from __future__ import annotations

import base64
from dataclasses import replace
from datetime import date, time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import ansicht_jahr
from dene_shift import auswertung as aw
from dene_shift.geraete import (EAUTO_AKKU_KWH, EAUTO_KM_PRO_TAG, EAUTO_PMIN_3P_KW,
                                EAUTO_SOC_MIN, STANDARD_GERAETE, Geraet, eauto, eauto_km_max, eauto_soc_ankunft)
from dene_shift.haushalt import JAHR, VERBRAUCH_KWH, geraete_kwh, lade_sfh28, restfaktor
from dene_shift.netz import HAUSANSCHLUSS_KW, dimm_profil, mindestleistung_ems
from dene_shift.preise import lade_mitgeliefert
from dene_shift.pv import ANLAGE_KWP, VERGUETUNG_CT, WECHSELRICHTER_KW, WIRKUNGSGRAD, einspeiseverguetung, pv_leistung
from dene_shift.kette import Kette, parallel, vorlauf_beginn
from dene_shift.slp import jahresprofil
from dene_shift.speicher import C_RATE, KAPAZITAET_KWH, WIRKUNGSGRAD_GESAMT, Speicher
from dene_shift.tageskosten import (FIXKOSTEN, HAUSHALT, PV_EIGEN, PV_ERLOES, SPEICHER, fixkosten_ct, geraete_mit_pv,
                                    kosten_dynamisch, kosten_festpreis, restwert_ct,
                                    speicher_aus_pv_kw, tagesenergie_kwh, waermeaenderung_ct)
from dene_shift.tarif import STROMSTEUER_2027, Tarif, endkundenpreis
from dene_shift.waermepumpe import ANSCHLUSS_KW, WETTER, Waermepumpe
from dene_shift.waermepumpe import NAME as WAERMEPUMPE
from dene_shift.waermepumpe import P as WP_PARAMETER

st.set_page_config(page_title="DENE – Stromkostenoptimierung", layout="wide")

FARBEN = {"Waschmaschine": "#2a78d6", "Trockner": "#e07b39", "Waschtrockner": "#7b52ab",
          "Spülmaschine": "#1e9e6a", "E-Auto": "#d4a017", WAERMEPUMPE: "#b83280"}
TAGTYPEN = {"WT": "Werktag", "SA": "Samstag", "FT": "Sonn-/Feiertag"}
WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
PV_FARBE = "#c2410c"
SPEICHER_FARBE = "#0891b2"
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


@st.cache_data
def pv_profil() -> pd.Series:
    return pv_leistung()


# ---------------------------------------------------------------- Einstellungen
st.title("Stromkostenoptimierung im Privathaushalt")
st.caption("Stromkosten mit Festpreis und dynamischem Tarif, "
           "auf Wunsch mit steuerbaren Geräten, PV-Anlage, Batteriespeicher und Wärmepumpe.")
ansicht = st.radio("Ansicht", ["Einzelner Tag", "Ganzes Jahr"], horizontal=True, key="ansicht")


def euro(ct: float, vorzeichen: bool = False) -> str:
    return f"{ct / 100:{'+' if vorzeichen else ''}.2f} €".replace(".", ",")


GERAET_INFO = {"Trockner": "Nur Trocknen, gemessenes Mittelprofil (DEDDIAG Haus 12).",
               "Waschmaschine": "Nur Waschen, gemessenes Mittelprofil (DEDDIAG Haus 12).",
               "Waschtrockner": "Kombigerät: erst Waschen, dann direkt Trocknen (DEDDIAG Haus 12). Nicht zusammen mit "
                                "Trockner oder Waschmaschine wählen, sonst zählt die Wäsche doppelt.",
               "Spülmaschine": "Gemessenes Mittelprofil (DEDDIAG Haus 12).",
               "E-Auto": "Laden am Stück mit 11 kW für die gewählte Strecke (berechnet, nicht gemessen)."}


def profil_hilfe(g: Geraet) -> str:
    """Hilfetext zum Gerät mit dem Lastprofil als kleinem Balkendiagramm (SVG im Markdown)."""
    def komma(x: float) -> str:
        return f"{x:g}".replace(".", ",")

    links, oben, breite, hoehe, n = 34, 22, 216, 100, g.dauer_slots
    ymax = next(y for y in (0.5, 1, 1.5, 2, 2.5, 3, 4, 6, 8, 12, 16, 24) if y >= max(g.profil_kw))
    b = breite / n
    teile = []
    for anteil in (0, 0.5, 1):
        y = oben + hoehe * (1 - anteil)
        teile.append(f'<line x1="{links}" x2="{links + breite}" y1="{y}" y2="{y}" stroke="#ddd"/>'
                     f'<text x="{links - 5}" y="{y + 4}" text-anchor="end">{komma(ymax * anteil)}</text>')
    for i, kw in enumerate(g.profil_kw):
        h = hoehe * kw / ymax
        teile.append(f'<rect x="{links + i * b:.1f}" y="{oben + hoehe - h:.1f}" width="{max(b - 1, 0.5):.1f}" '
                     f'height="{h:.1f}" fill="{FARBEN[g.name]}"/>')
    schritt = next(s for s in (0.5, 1, 2, 4) if g.dauer_h / s <= 6)
    for k in range(int(g.dauer_h / schritt) + 1):
        teile.append(f'<text x="{links + k * schritt * 4 * b:.1f}" y="{oben + hoehe + 15}" text-anchor="middle">'
                     f'{komma(k * schritt)}</text>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="264" height="160" viewBox="0 0 264 160" '
           f'font-family="sans-serif" font-size="11" fill="#333"><rect width="264" height="160" fill="#fff"/>'
           f'<text x="4" y="13">Leistung in kW</text>{"".join(teile)}'
           f'<text x="{links + breite / 2}" y="{oben + hoehe + 31}" text-anchor="middle">Stunden ab Start</text></svg>')
    bild = base64.b64encode(svg.encode()).decode()
    werte = f"{g.energie_kwh:.2f} kWh in {g.dauer_h:g} h, höchstens {max(g.profil_kw):.2f} kW".replace(".", ",")
    return f"**Lastprofil {g.name}:** {werte}\n\n![Lastprofil {g.name}](data:image/svg+xml;base64,{bild})\n\n{GERAET_INFO[g.name]}"


with st.sidebar:
    st.header("Einstellungen")
    with st.expander("Preise anpassen"):
        festpreis = st.number_input("Festpreis-Tarif zum Vergleich (ct/kWh brutto)", 10.0, 80.0, 37.3, 0.1,
                                    help="Standard: BDEW-Strompreisanalyse 2026, Ø Haushaltsstrompreis 37,3 ct/kWh, "
                                         "Grundpreis anteilig enthalten.")
        aufschlag = st.number_input("Lieferantenaufschlag (ct/kWh netto)", 0.0, 20.0, Tarif().lieferant_aufschlag, 0.1,
                                    key="aufschlag", help="Marge und Vertrieb des Lieferanten. Annahme: 2 ct/kWh netto "
                                                          "(2,38 brutto). Für einen echten Tarif hier anpassen.")
        verguetung = st.number_input("Einspeisevergütung PV (ct/kWh)", 0.0, 60.0, VERGUETUNG_CT, 0.1, key="verguetung",
                                     help=f"Standard: {VERGUETUNG_CT:.1f} ct/kWh (Daten-Logbuch). ".replace(".", ",", 1)
                                          + "Bei negativem Börsenpreis immer 0. Wirkt nur mit PV-Anlage.")
        steuer27 = st.toggle("Stromsteuer 2027 (0,10 statt 2,05 ct/kWh)", value=False, key="steuer27",
                             help="Gesenkter Satz vom 01.01. bis 31.12.2027 (Haushaltsbegleitgesetz 2027). Alle übrigen "
                                  "Preisbestandteile und der Festpreis-Tarif bleiben auf dem Stand 2026.")
    with st.expander("Haushalt und Netzanschluss"):
        basis = st.radio("Haushaltslast für die Rechnung", [SFH28, H25], key="basis",
                         help="Grundlage für Lastdiagramm, Hausanschluss und Haushaltskosten. Beide Profile haben rund 3.100 kWh/a.")
        grenze_an = st.checkbox("Hausanschluss begrenzen", value=True, key="grenze_an",
                                help="Haushalt + Geräte dürfen diese Leistung nicht überschreiten.")
        grenze_kw = st.number_input("Grenze (kW)", 2.0, 50.0, HAUSANSCHLUSS_KW, 0.5, key="grenze") if grenze_an else None
        dimm_an = st.checkbox("§ 14a-Dimmung simulieren", value=False, key="dimm_an",
                              help="Der Netzbetreiber begrenzt vorübergehend nur die steuerbaren Verbrauchseinrichtungen "
                                   "(hier: Wallbox auf 4,2 kW, Wärmepumpe auf 4,8 kW, beide zusammen auf 8,2 kW). Waschen und Spülen laufen normal weiter (BNetzA BK6-22-300).")
        if dimm_an:
            d1, d2 = st.columns(2)
            dimm_start = d1.time_input("Dimmung ab", time(18, 0), step=900, key="dimm_start")
            dimm_h = d2.number_input("Dauer (h)", 0.25, 6.0, 2.0, 0.25, key="dimm_h",
                                     help="Vorbeugend sind höchstens 2 h pro Tag erlaubt.")
    st.subheader("Tarif")
    modul3 = st.toggle("§ 14a Modul 3 (zeitvariables Netzentgelt)", value=True, key="modul3",
                       help="Aus: fester Arbeitspreis 3,78 ct/kWh. An: NT 1,13 / ST 3,78 / HT 6,64 ct/kWh (RheinNetz 2026).")
    st.subheader("Anlagen")
    pv_an = st.toggle(f"PV-Anlage ({ANLAGE_KWP:.1f} kWp, Süd, 35°)".replace(".", ","), value=False, key="pv_an",
                      help="Solarstrom deckt zuerst den Verbrauch im Haus, der Überschuss wird eingespeist. Vergütung "
                           f"{verguetung:.1f} ct/kWh".replace(".", ",") + " (oben bei „Preise anpassen“), bei negativem Börsenpreis 0. Anschaffungskosten sind nicht "
                           "enthalten.")
    speicher = None
    if st.toggle(f"Batteriespeicher ({KAPAZITAET_KWH:g} kWh)", value=False, key="speicher_an",
                 help="Speichert PV-Überschuss für später. Der Speicher versorgt nur das Haus und speist nichts ins Netz ein. "
                      "Anschaffungskosten sind nicht enthalten."):
        kapazitaet = st.number_input("Kapazität (kWh)", 1.0, 30.0, KAPAZITAET_KWH, 1.0, key="speicher_kwh",
                                     help="Lade- und Entladeleistung wachsen mit: 0,5 kW je kWh (Daten-Logbuch, SFH28).")
        # Kapazität im Schlüssel: Eine neue Kapazität setzt die Grenzen auf den vollen Bereich zurück
        unten, oben = st.slider("Ladegrenzen (kWh)", 0.0, kapazitaet, (0.0, kapazitaet), 0.5, format="%.1f",
                                key=f"ladegrenzen_{kapazitaet:g}",
                                help="Untere und obere Grenze für den Ladestand, z. B. 1 und 9 kWh. Unter die untere Grenze "
                                     "entlädt der Speicher nie, über die obere lädt er nie. Die Leistung bleibt gleich.")
        netzladen = st.checkbox("Auch aus dem Netz laden", value=False, key="netzladen",
                                help="Aus: der Speicher lädt nur PV-Überschuss (wie Stute et al. 2024). An: die Optimierung "
                                     "darf auch billigen Netzstrom laden, außer während einer § 14a-Dimmung.")
        speicher = Speicher(kapazitaet, kapazitaet * C_RATE, netzladen=netzladen, min_kwh=unten, max_kwh=oben)
        st.caption(f"{oben - unten:.1f} kWh nutzbar, {speicher.leistung_kw:.1f} kW, Wirkungsgrad {WIRKUNGSGRAD_GESAMT:.0%}".replace(".", ","))
        if not pv_an and not netzladen:
            st.info("Ohne PV-Anlage hat der Speicher nichts zu laden und bleibt aus.")
            speicher = None
    wp = None
    if st.toggle("Wärmepumpe (Luft-Wasser)", value=False, key="wp_an",
                 help=f"Heizung und Warmwasser für SFH28, höchstens {WP_PARAMETER['leistung_max_kw']:.1f} kW Strom, dazu ".replace(".", ",")
                      + f"{WP_PARAMETER['heizstab_kw']:.1f} kW Heizstab".replace(".", ",") + " (Daten-Logbuch). Ihr Strom kommt zum Haushalt dazu."):
        t_min, t_max = st.slider("Raumtemperatur (°C)", 17.0, 25.0, (float(WP_PARAMETER["raum_min_c"]), float(WP_PARAMETER["raum_max_c"])),
                                 0.5, format="%.1f", key="wp_band",
                                 help="Komfortband: Die Optimierung darf die Raumtemperatur in diesem Bereich frei wählen und das "
                                      "Haus so als Wärmespeicher nutzen. „Wie geplant“ hält ein Thermostat 20,5 °C.")
        if t_min == t_max:
            t_max += 0.5
            st.caption(f"Das Band ist mindestens 0,5 °C breit: {t_min:.1f} bis {t_max:.1f} °C.".replace(".", ",", 2))
        wp = Waermepumpe(t_min, t_max)
    st.subheader("Steuerbare Geräte")
    eauto_flex, pmin_ev = False, 0.0
    geraete = []
    for name, g in STANDARD_GERAETE.items():
        if not st.checkbox(name, value=False, key=f"a_{name}",
                           help=profil_hilfe(eauto(st.session_state.get("km", EAUTO_KM_PRO_TAG)) if name == "E-Auto" else g)):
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
                pmin_ev = EAUTO_PMIN_3P_KW          # unter 6 A je Phase lädt ein E-Auto nicht (IEC 61851-1)
        h, m = (int(x) for x in g.standard_start.split(":"))
        c1, c2 = st.columns(2)
        start = c1.time_input("Ankunft" if name == "E-Auto" else "Start geplant", time(h, m), step=900,
                              key=f"s_{name}")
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

# ---------------------------------------------------------------- Jahresansicht
if ansicht == "Ganzes Jahr":
    if "tag" in st.session_state:                      # gewählten Tag für die Tagesansicht merken
        st.session_state["tag"] = st.session_state["tag"]
    optionen = dict(grenze_kw=grenze_kw, eauto_flexibel=eauto_flex, eauto_pmin_kw=pmin_ev, speicher=speicher, waermepumpe=wp)
    if pv_an:
        optionen |= dict(pv_kw=pv_profil(), verguetung_ct=einspeiseverguetung(boerse, verguetung))
    ansicht_jahr.zeige((TARIF, festpreis, basis, grenze_kw, eauto_flex, pv_an and verguetung, pv_an, speicher, wp, tuple(geraete)),
                       {m3: endkundenpreis(boerse, TARIF, m3)["brutto"] for m3 in (False, True)}, haushalt_kw * faktor,
                       geraete, festpreis, optionen, modul3, FARBEN, dimm_an)
    st.stop()

# ---------------------------------------------------------------- Tagauswahl
tag = st.date_input("Tag im Jahr 2026", value=date(JAHR, 2, 10), min_value=date(JAHR, 1, 1),
                    max_value=date(JAHR, 12, 31), format="DD.MM.YYYY", key="tag")
quelltag = sfh28.loc[str(tag), "quelltag_2019"].iloc[0]
st.caption(f"{WOCHENTAGE[tag.weekday()]} · Tagtyp: {TAGTYPEN[h25.loc[str(tag), 'tagtyp'].iloc[0]]} · "
           f"SFH28: {sfh28.loc[str(tag), 'kw'].sum() / 4:.1f} kWh".replace(".", ",")
           + f" (Lastprofil vom {quelltag:%d.%m.%Y}) · "
           + f"H25: {h25.loc[str(tag), 'kw'].sum() / 4:.1f} kWh".replace(".", ","))

mit_preis = preis.notna().groupby(preis.index.date).all()      # Tage mit vollständigen Börsenpreisen
letzter_preistag = max(mit_preis.index[mit_preis])
if not mit_preis[tag]:
    st.info(f"Für diesen Tag enthält das Datenlogbuch keine Börsenpreise (vorhanden bis {letzter_preistag:%d.%m.%Y}). "
            "Kosten und Optimierung sind deshalb nicht möglich. Bitte einen früheren Tag wählen.")
    st.stop()

deckel = None
if dimm_an:
    # Mit Heizstab hat die Wärmepumpe über 11 kW Anschlussleistung, dafür gilt der Skalierungsfaktor 0,4 (``netz.py``)
    mit_auto = any(g.name == "E-Auto" for g in geraete)
    dimm_kw = mindestleistung_ems(max(mit_auto + (wp is not None), 1), p_wp_kw=ANSCHLUSS_KW if wp else 0.0)
    dimm_was = WAERMEPUMPE if wp and not mit_auto else f"Wallbox und {WAERMEPUMPE} zusammen" if wp else "Wallbox"
    st.info(f"§ 14a-Dimmung ist an: {dimm_was} ab {dimm_start:%H:%M} Uhr für " + f"{dimm_h:g} h auf {dimm_kw:.1f} kW begrenzt.".replace(".", ",", 2 if dimm_h % 1 else 1))
    beginn = pd.Timestamp.combine(tag, dimm_start).tz_localize(preis.index.tz, nonexistent="shift_forward", ambiguous=True)
    i0 = preis.index.searchsorted(pd.Timestamp(tag, tz=preis.index.tz))
    i2 = preis.index.searchsorted(pd.Timestamp(tag, tz=preis.index.tz) + pd.DateOffset(days=2))
    deckel = dimm_profil(preis.index[i0:i2], beginn, dimm_h, dimm_kw)
optionen = dict(grenze_kw=grenze_kw, eauto_flexibel=eauto_flex, eauto_pmin_kw=pmin_ev, steuve_grenze_kw=deckel)
if pv_an:
    optionen |= dict(pv_kw=pv_profil(), verguetung_ct=einspeiseverguetung(boerse, verguetung))
optionen |= dict(speicher=speicher, waermepumpe=wp)
aktiv = bool(geraete) or speicher is not None or wp is not None          # es gibt etwas zu planen
fest_planen = pv_an or wp is not None                  # auch beim Festpreis zählt, wann oder wie viel Strom fließt
festpreis_reihe = pd.Series(festpreis, index=preis.index)
vortag = vortag_fest = None
if speicher or wp:                                     # Ladestand und Raumtemperatur um 0 Uhr = Werte um 24 Uhr am Vortag
    ohne_dimmung = optionen | dict(steuve_grenze_kw=None)
    reihen = {("dynamisch", TARIF, modul3): preis} | ({("fest", festpreis): festpreis_reihe} if fest_planen else {})
    kette_ab = vorlauf_beginn(pd.Timestamp(tag)) if wp else None
    ablage = st.session_state.setdefault("ketten", {})
    einstellung = (basis, grenze_kw, eauto_flex, pv_an and verguetung, pv_an, speicher, wp, kette_ab, tuple(geraete))
    ketten = []
    for tarif_schluessel, reihe in reihen.items():
        schluessel = (*tarif_schluessel, *einstellung)
        ablage[schluessel] = ablage.pop(schluessel, None) or Kette(reihe, haushalt_kw * faktor, lambda t, g=geraete: g, ohne_dimmung, beginn=kette_ab)
        ketten.append(ablage[schluessel])
    while len(ablage) > 12:                            # nur die zuletzt benutzten Einstellungen merken
        ablage.pop(next(iter(ablage)))
    offen = sum(k.fehlende_tage(pd.Timestamp(tag)) for k in ketten)
    if offen:
        platz = st.empty()
        text = f"Tage vom {kette_ab or date(JAHR, 1, 1):%d.%m.} bis zum {tag:%d.%m.} werden nacheinander gerechnet …"
        balken_kette = platz.progress(0.0, text=text)
        parallel([lambda melde, k=k: k.start(pd.Timestamp(tag), melde) for k in ketten], offen,
                 lambda a: balken_kette.progress(a, text=text))
        platz.empty()
    vortag = ketten[0].start(pd.Timestamp(tag))
    vortag_fest = ketten[-1].start(pd.Timestamp(tag))
    if not speicher:            # ohne Speicher wird jeder Tag für sich abgerechnet, Geräte vom Vortag zählen dort
        vortag, vortag_fest = replace(vortag, last_kw=None), replace(vortag_fest, last_kw=None)
erg = aw.tag_konkret(preis, haushalt_kw * faktor, geraete, pd.Timestamp(tag), vortag=vortag, **optionen)
# Mit PV lohnt sich Verschieben auch beim Festpreis (mehr Eigenverbrauch), deshalb eine eigene Optimierung
erg_fest = (aw.tag_konkret(festpreis_reihe, haushalt_kw * faktor, geraete, pd.Timestamp(tag), vortag=vortag_fest,
                           **optionen) if fest_planen and aktiv else erg)
if erg.status == "Grenze unerfüllbar":
    st.error(f"Mit der Leistungsgrenze von {grenze_kw:.1f} kW gibt es keine zulässige Lösung "
             f"(Solver-Status: {erg.status}). Grenze erhöhen (Seitenleiste, „Haushalt und Netzanschluss“) oder Zeitfenster verlängern. "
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
# Nur mit Wärmepumpe hängt die Energiemenge vom Fahrplan ab
kwh_opt, kwh_fest = (sum(tagesenergie_kwh(e, tag, True).values()) for e in (erg, erg_fest))
fix_ct = fixkosten_ct(modul3)
ANLAGEN = " + ".join(["PV"] * pv_an + ["Speicher"] * (speicher is not None))
MIT = f" mit {ANLAGEN}" if ANLAGEN else ""
OHNE_PV = "Festpreis ohne PV" + (" und Speicher" if speicher else "")
DYNAMISCH = "Dynamisch" + MIT
DYN_REF = f"{DYNAMISCH}, wie geplant"
FEST_REF = f"Festpreis{MIT}, wie geplant"
if fest_planen:
    FEST = f"Festpreis{MIT}" + (", optimiert" if aktiv else "")
    vergleich = {FEST: kosten_festpreis(erg_fest, tag, festpreis, optimiert=True)}
else:           # ohne PV ist beim Festpreis die Uhrzeit egal und ein Speicher bringt nichts, er bleibt aus
    FEST = "Festpreis"
    vergleich = {FEST: {name: kwh * festpreis for name, kwh in energie.items()}}
if fest_planen and aktiv:
    vergleich = {FEST_REF: kosten_festpreis(erg_fest, tag, festpreis)} | vergleich
if pv_an:       # derselbe Verbrauch ohne Anlage: beim Festpreis ist die Uhrzeit egal, deshalb keine Optimierung
    ohne = {name: kwh * festpreis for name, kwh in energie.items()}
    if wp:
        ohne[WAERMEPUMPE] -= waermeaenderung_ct(erg_fest, tag, False)
    vergleich = {OHNE_PV: ohne} | vergleich
if aktiv:
    vergleich[DYN_REF] = kosten_dynamisch(erg, tag, False, fix_ct)
DYN = f"{DYNAMISCH}, optimiert" if aktiv else DYNAMISCH
vergleich[DYN] = kosten_dynamisch(erg, tag, True, fix_ct)
summe = {name: sum(k.values()) for name, k in vergleich.items()}
k_fest, k_opt = summe[FEST], summe[DYN]

st.markdown(f"**Tageskosten des ganzen Haushalts** ({kwh_tag:.1f} kWh, davon {energie[HAUSHALT]:.1f} kWh "
            .replace(".", ",") + f"{'Restlast' if geraete else 'Haushaltslast'} {kurzname})")
mit_ref = fest_planen and aktiv        # sonst hängen die Kosten beim Festpreis nicht vom Fahrplan ab
schnitt = f"{k_opt / kwh_opt:.1f} ct/kWh".replace(".", ",")
schnitt_fest = f"{k_fest / kwh_fest:.1f} ct/kWh".replace(".", ",")
hilfe_fest = (f"{kwh_tag:.1f} kWh × {festpreis:.1f} ct/kWh".replace(".", ","))
hilfe_pv = (", abzüglich PV-Eigenverbrauch" + (", Speicherstrom" if speicher else "") + " und Einspeiseerlös") if pv_an else ""


def ggue(name: str, basis: str, text: str) -> str:
    return f"{euro(summe[name] - summe[basis], True)} ggü. {text}"


# (Name, Vergleich, Hilfe). Geplant wird mit geplant verglichen, optimiert mit optimiert.
kacheln = []
if pv_an:
    kacheln.append((OHNE_PV, "Vergleich ohne Anlage", hilfe_fest))
if mit_ref:
    kacheln.append((FEST_REF, ggue(FEST_REF, OHNE_PV, f"ohne {ANLAGEN}") if pv_an else None, hilfe_fest + hilfe_pv))
kacheln.append((FEST, ggue(FEST, OHNE_PV, f"ohne {ANLAGEN}") if pv_an else ggue(FEST, FEST_REF, "wie geplant") if mit_ref else None,
                f"{kwh_fest:.1f} kWh × {festpreis:.1f} ct/kWh".replace(".", ",") + hilfe_pv))
if aktiv:
    kacheln.append((DYN_REF, ggue(DYN_REF, FEST_REF if mit_ref else FEST, "Festpreis" + (" geplant" if mit_ref else "")), None))
kacheln.append((DYN, ggue(DYN, FEST, "Festpreis" + (" optimiert" if mit_ref else MIT if pv_an else "")), None))
hilfe_schnitt = ("Tageskosten geteilt durch Tagesverbrauch, inklusive Fixkosten"
                 + (", PV-Eigenverbrauch und Einspeiseerlös" if pv_an else "") + (", Speicher" if speicher else ""))
# Festpreis ebenfalls geplant: Festpreis in der ersten, dynamischer Tarif in der zweiten Zeile
spalten = [*st.columns(3)[:3 if pv_an else 2], *st.columns(3)] if mit_ref else st.columns(len(kacheln) + 1)
for spalte, (name, delta, hilfe) in zip(spalten, kacheln):
    spalte.metric(name, euro(summe[name]), delta, help=hilfe, delta_arrow="off",
                  delta_color="off" if name == OHNE_PV else "inverse")
spalten[-1].metric(f"Ø Preis dynamisch{MIT}" + (", optimiert" if aktiv else ""), schnitt,
                   f"Festpreis{MIT if pv_an else ''} {schnitt_fest}", delta_color="off", delta_arrow="off", help=hilfe_schnitt)

# Ein Balken je Tarif, zusammengesetzt aus Haushaltslast, Geräten und Fixkosten
balken = go.Figure()
for teil in [HAUSHALT, *((WAERMEPUMPE,) if wp else ()), *(g.name for g in geraete), FIXKOSTEN, *((PV_EIGEN, PV_ERLOES) if pv_an else ()),
             *((SPEICHER,) if speicher else ())]:
    werte = [v.get(teil, 0) for v in vergleich.values()]
    balken.add_bar(y=list(vergleich), x=[w / 100 for w in werte], name=teil, orientation="h",
                   marker_color={HAUSHALT: "#9aa5b1", FIXKOSTEN: "#5b6470", PV_EIGEN: PV_FARBE, SPEICHER: SPEICHER_FARBE,
                                 PV_ERLOES: "#f2b89a"}.get(teil) or FARBEN[teil],
                   text=[euro(w) if w else "" for w in werte], textposition="inside", insidetextanchor="middle",
                   textangle=0, hovertemplate="%{x:.2f} €")
for name, v in vergleich.items():
    balken.add_annotation(y=name, x=sum(max(w, 0) for w in v.values()) / 100, text=f"<b>{'Summe ' if ANLAGEN else ''}{euro(summe[name])}</b>",
                          showarrow=False, xanchor="left", xshift=6)
if ANLAGEN:     # Abzüge stehen links der Null, deshalb die Summe als eigene Marke
    balken.add_scatter(y=list(vergleich), x=[s / 100 for s in summe.values()], name="Tageskosten (Summe)", mode="markers",
                       marker=dict(symbol="diamond", size=13, color="#111", line=dict(color="white", width=1.5)),
                       hovertemplate="%{x:.2f} €")
    balken.add_vline(x=0, line=dict(color="#666", width=1))
else:
    balken.add_vline(x=k_fest / 100, line=dict(color="#d1495b", dash="dash", width=2))
balken.update_layout(barmode="relative", height=130 + 62 * len(vergleich), margin=dict(t=10, l=10, r=60, b=10),
                     legend=dict(orientation="h", y=-0.3, traceorder="normal"), hovermode="y unified",
                     uniformtext=dict(minsize=10, mode="hide"))
balken.update_yaxes(autorange="reversed")
balken.update_xaxes(title_text="Stromkosten des Tages in €" + ("" if ANLAGEN else ", gestrichelt: Festpreis"), rangemode="tozero")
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
    ("Lieferantenaufschlag", f"{TARIF.lieferant_aufschlag:.2f} (änderbar unter „Preise anpassen“)", "Annahme"),
    ("Umsatzsteuer", f"{TARIF.mwst:.0%} auf die Summe", "UStG"),
    ("= Endpreis brutto", f"Ø {tag_d['brutto'].mean():.2f} · min {tag_d['brutto'].min():.2f} · "
                          f"max {tag_d['brutto'].max():.2f} (an diesem Tag)", ""),
], columns=["Bestandteil", "Wert", "Quelle"]), hide_index=True, width="stretch")

# ---------------------------------------------------------------- Diagramm
def gleiche_zeitachse(f: go.Figure) -> None:
    """Tag und Folgetag mit gleichen Rändern, damit alle Zeitdiagramme genau untereinander stehen."""
    f.update_layout(margin=dict(l=60, r=60))
    f.update_xaxes(range=[x[0], x[-1] + pd.Timedelta(minutes=15)], tickformat="%H:%M\n%d.%m.", dtick=6 * 3600 * 1000,
                   tick0=x[0], domain=[0, 1])
    f.update_yaxes(automargin=False)
    f.add_vline(x=pd.Timestamp(tag) + pd.Timedelta(days=1), line=dict(color="#999", dash="dot"))


last_ref, last_opt = erg.lastgang_kw(False), erg.lastgang_kw(True)
fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.09, row_heights=[0.5, 0.5],
                    subplot_titles=("Strompreis je Viertelstunde: Bestandteile (Flächen) und Endpreis brutto (Linie)",
                                    f"Last: Restlast {kurzname} + Geräte optimiert (Flächen), wie geplant (gestrichelt)"
                                    if geraete or wp else f"Haushaltslast {kurzname}"))
tag_df = preis_df.loc[erg.index[0]:erg.index[-1]]
BESTANDTEILE = [("boerse", "Börsenpreis", "#4c78a8"), ("lieferant", "Lieferantenaufschlag", "#e45756"),
                ("netz", "Netzentgelt", "#f58518"),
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
if erg.vortag_kw is not None and erg.vortag_kw[True].max() > 1e-6:
    fig.add_scatter(x=x, y=erg.vortag_kw[True], name="Geräte vom Vortag", stackgroup="l", fillcolor="#8d97a5",
                    line=dict(width=0, shape="hv"), row=2, col=1)
if wp:
    fig.add_scatter(x=x, y=erg.wp_opt.strom_kw, name=WAERMEPUMPE, stackgroup="l", fillcolor=FARBEN[WAERMEPUMPE],
                    line=dict(width=0, shape="hv"), row=2, col=1)
for name, p in last_opt.items():
    fig.add_scatter(x=x, y=p, name=name, stackgroup="l", fillcolor=FARBEN[name],
                    line=dict(width=0, shape="hv"), row=2, col=1)
if speicher:
    fig.add_scatter(x=x, y=erg.speicher_opt.laden_kw, name="Speicher lädt", stackgroup="l", fillcolor=SPEICHER_FARBE,
                    line=dict(width=0, shape="hv"), row=2, col=1)
fig.add_scatter(x=x, y=erg.basis_kw(False) + sum(last_ref.values()), name="wie geplant",
                line=dict(color="#222", dash="dash", width=1.5, shape="hv"), row=2, col=1)
if pv_an:
    n_heute = int((erg.index.date == tag).sum())       # Wetter ist nur für 24 Stunden bekannt
    fig.add_scatter(x=x[:n_heute], y=erg.pv_plan_kw[:n_heute], name="PV-Leistung", line=dict(color=PV_FARBE, width=2, shape="hv"),
                    row=2, col=1)
    fig.add_scatter(x=x[n_heute:], y=erg.pv_plan_kw[n_heute:], name="PV-Leistung Folgetag (erwartet)",
                    line=dict(color=PV_FARBE, width=2, dash="dot", shape="hv"), row=2, col=1)
# Leistungsgrenze nur einzeichnen, wenn der Netzbezug sie überschreitet (wie geplant oder optimiert)
bezug_max = max(erg.netz_kw(o)[0].max() for o in (False, True))
if grenze_kw is not None and bezug_max > grenze_kw + 1e-3:
    fig.add_hline(y=grenze_kw, line=dict(color="#d1495b", width=1.5, dash="dashdot"), row=2, col=1,
                  annotation_text=f"Leistungsgrenze {grenze_kw:.1f} kW", annotation_position="top left")
if dimm_an:
    dimm_x = beginn.tz_localize(None)
    fig.add_vrect(x0=dimm_x, x1=dimm_x + pd.Timedelta(hours=dimm_h), fillcolor="#d1495b", opacity=0.12, line_width=0,
                  row=2, col=1, annotation_text=f"§ 14a: {dimm_was} max. {dimm_kw:.1f} kW".replace(".", ",").replace("max,", "max."), annotation_position="top left")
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
gleiche_zeitachse(fig)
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


if pv_an:
    st.subheader("PV-Anlage: Eigenverbrauch und Einspeisung")
    st.caption("Solarstrom deckt in jeder Viertelstunde zuerst den Verbrauch im Haus. "
               + ("Der Überschuss lädt den Speicher, der Rest geht ins Netz. " if speicher else "Nur der Überschuss geht ins Netz. ")
               + "Dargestellt für den dynamischen Tarif" + (", optimiert." if aktiv else ".")
               + " Die Wettervorhersage reicht 24 Stunden. "
               + ("Am Folgetag ist der erwartete Ertrag gezeigt (Durchschnitt der letzten sieben Tage)." if speicher else
                  "Am Folgetag ist hier der tatsächliche Ertrag gezeigt, geplant wird mit dem Durchschnitt der letzten sieben Tage."))
    heute = np.asarray(erg.index.date == tag)
    ertrag = erg.pv_kw[heute].sum() / 4
    last_heute = erg.basis_kw(True) + sum(last_opt.values())
    pv_genutzt = erg.pv(True)              # ohne die bei negativem Endpreis abgeregelte Leistung
    eigen_kw = np.minimum(last_heute, pv_genutzt)
    in_speicher = speicher_aus_pv_kw(erg, True)
    ueberschuss = pv_genutzt - eigen_kw - in_speicher
    abgeregelt = erg.pv_kw - pv_genutzt
    verguetet = erg.verguetung_ct > 0
    p = st.columns(4)
    p[0].metric("PV-Ertrag", f"{ertrag:.1f} kWh".replace(".", ","))
    quote = eigen_kw[heute].sum() / 4 / ertrag if ertrag else 0
    if geraete:
        eigen_ref = np.minimum(erg.basis_kw(False) + sum(last_ref.values()), erg.pv_kw)[heute].sum() / 4
        zusatz = f"{eigen_kw[heute].sum() / 4 - eigen_ref:+.1f} kWh ggü. wie geplant".replace(".", ",", 1)
    p[1].metric("Eigenverbrauch direkt" if speicher else "Eigenverbrauch", f"{eigen_kw[heute].sum() / 4:.1f} kWh".replace(".", ","), zusatz if geraete else None,
                delta_arrow="off", delta_color="off", help=f"{quote:.0%} des PV-Ertrags")
    p[2].metric("Einspeisung vergütet", f"{ueberschuss[heute & verguetet].sum() / 4:.1f} kWh".replace(".", ","),
                help=f"{verguetung:.1f} ct/kWh".replace(".", ","))
    p[3].metric("Einspeisung ohne Vergütung", f"{ueberschuss[heute & ~verguetet].sum() / 4:.1f} kWh".replace(".", ","),
                help="Negativer Börsenpreis (§ 51 EEG)" if verguetung else "Vergütung ist auf 0 ct/kWh gestellt")
    if abgeregelt[heute].sum() > 0:
        st.caption("Bei negativem Endpreis regelt die Optimierung die Anlage ab (soweit der Speicher sie nicht nutzt), weil Netzbezug dann bezahlt wird: "
                   + f"{abgeregelt[heute].sum() / 4:.1f} kWh".replace(".", ",") + ".")
    f = go.Figure()
    for werte, titel, farbe in [(eigen_kw, "Eigenverbrauch", PV_FARBE),
                                *([(in_speicher, "In den Speicher", SPEICHER_FARBE)] if speicher else []),
                                (np.where(verguetet, ueberschuss, 0), "Einspeisung vergütet", "#f2b89a"),
                                (np.where(verguetet, 0, ueberschuss), "Einspeisung ohne Vergütung", "#a8a29e"),
                                *([(abgeregelt, "Abgeregelt", "#e7e5e4")] if abgeregelt.sum() > 0 else [])]:
        f.add_scatter(x=x, y=werte, name=titel, stackgroup="pv", fillcolor=farbe, line=dict(width=0, shape="hv"))
    f.add_scatter(x=x, y=last_heute, name="Verbrauch gesamt", line=dict(color="#111", width=1.5, shape="hv"))
    f.update_layout(height=340, hovermode="x unified", legend=dict(orientation="h", y=-0.3), margin=dict(t=10, l=10, r=10, b=10))
    f.update_traces(hovertemplate="%{y:.2f} kW")
    f.update_xaxes(title_text="Uhrzeit (Ortszeit, Tag und Folgetag)")
    gleiche_zeitachse(f)
    f.update_yaxes(title_text="Leistung in kW", rangemode="tozero")
    st.plotly_chart(f, width="stretch", key="fig_pv")

if wp:
    st.subheader("Wärmepumpe")
    st.caption("Dargestellt für den dynamischen Tarif. Die Optimierung heizt vor, wenn Strom billig ist oder die Sonne scheint, und lässt das "
               "Haus in teuren Stunden abkühlen. „Wie geplant“ hält ein Thermostat "
               + f"{wp.soll:.1f} °C. Am Folgetag gilt die Außentemperatur des gewählten Tages als Erwartung. Er ist nur grob geplant und wird am nächsten Tag neu gerechnet.".replace(".", ",", 1))
    heute = np.asarray(erg.index.date == tag)
    n_heute = int(heute.sum())
    b_ref, b_opt = erg.wp_ref, erg.wp_opt

    def zahl(wert: float, einheit: str) -> str:
        return f"{wert:.1f} {einheit}".replace(".", ",")

    q = st.columns(5)
    for spalte, titel, werte, einheit, hilfe in (
            (q[0], "Strom", [b.strom_kw[heute].sum() / 4 for b in (b_ref, b_opt)], "kWh", "Heizen, Warmwasser und Heizstab"),
            (q[1], "davon Warmwasser", [b.ww_kw[heute].sum() / 4 for b in (b_ref, b_opt)], "kWh",
             "Warmwasser wird das ganze Jahr gebraucht. Deshalb läuft die Wärmepumpe auch im Sommer."),
            (q[2], "davon Heizstab", [b.stab_kw[heute].sum() / 4 for b in (b_ref, b_opt)], "kWh", "Macht aus 1 kWh Strom nur 1 kWh Wärme"),
            (q[3], "Ø Raumtemperatur", [b.raum_c[:n_heute].mean() for b in (b_ref, b_opt)], "°C",
             "Ist es im Mittel kühler, kommt ein Teil der Ersparnis daher und nicht vom Verschieben."),
            (q[4], "Raumtemp. um 24 Uhr", [b.raum_c[n_heute] for b in (b_ref, b_opt)], "°C",
             "Mehr oder weniger Wärme als um 0 Uhr (Raum und Warmwasser) zählt in den Tageskosten mit dem Strom, den sie am Folgetag "
             "kostet: " + euro(waermeaenderung_ct(erg, tag, True), True) + ".")):
        spalte.metric(titel, zahl(werte[1], einheit), f"wie geplant {zahl(werte[0], einheit)}", delta_color="off", delta_arrow="off", help=hilfe)
    f = make_subplots(specs=[[{"secondary_y": True}]])
    f.add_scatter(x=x, y=b_opt.strom_kw - b_opt.stab_kw - b_opt.ww_kw, name="Heizen optimiert", stackgroup="w", fillcolor=FARBEN[WAERMEPUMPE],
                  line=dict(width=0, shape="hv"))
    f.add_scatter(x=x, y=b_opt.ww_kw, name="Warmwasser optimiert", stackgroup="w", fillcolor="#0e9aa7", line=dict(width=0, shape="hv"))
    if b_opt.stab_kw.max() > 1e-3:
        f.add_scatter(x=x, y=b_opt.stab_kw, name="Heizstab optimiert", stackgroup="w", fillcolor="#7f1d1d", line=dict(width=0, shape="hv"))
    f.add_scatter(x=x, y=b_ref.strom_kw, name="Leistung wie geplant", line=dict(color="#888", width=1, dash="dot", shape="hv"))
    f.update_traces(hovertemplate="%{y:.2f} kW")
    xs = x.append(x[-1:] + pd.Timedelta(minutes=15))
    for werte, titel, linie in ((b_opt.raum_c, "Raumtemperatur optimiert", dict(color="#111", width=2)),
                                (b_ref.raum_c, "Raumtemperatur wie geplant", dict(color="#111", width=1.2, dash="dash"))):
        f.add_scatter(x=xs, y=werte, name=titel, line=linie, hovertemplate="%{y:.1f} °C", secondary_y=True)
    for grenze in (wp.t_min, wp.t_max):
        f.add_scatter(x=[xs[0], xs[-1]], y=[grenze, grenze], name="Komfortband", legendgroup="band", showlegend=grenze == wp.t_min,
                      mode="lines", hoverinfo="skip", line=dict(color="#dc2626", width=1, dash="dot"), secondary_y=True)
    f.update_layout(height=360, hovermode="x unified", legend=dict(orientation="h", y=-0.3), margin=dict(t=10, l=10, r=10, b=10))
    f.update_xaxes(title_text="Uhrzeit (Ortszeit, Tag und Folgetag)")
    gleiche_zeitachse(f)
    f.update_yaxes(title_text="Leistung in kW", rangemode="tozero", secondary_y=False)
    unten = min(wp.t_min, b_opt.raum_c.min(), b_ref.raum_c.min())
    oben_c = max(wp.t_max, b_opt.raum_c.max(), b_ref.raum_c.max())
    f.update_yaxes(title_text="Raumtemperatur in °C", range=[unten - (oben_c - unten), oben_c + 0.3], showgrid=False,
                     tickvals=list(range(int(np.ceil(unten)), int(oben_c) + 1)), secondary_y=True)
    st.plotly_chart(f, width="stretch", key="fig_wp")
    aussen = WETTER.loc[erg.index[heute], "aussen_c"]
    st.caption(f"Außentemperatur am gewählten Tag: {aussen.min():.1f} bis {aussen.max():.1f} °C, im Mittel {aussen.mean():.1f} °C."
               .replace(".", ",", 3))

if speicher:
    st.subheader("Batteriespeicher")
    st.caption("Dargestellt für den dynamischen Tarif, optimiert. Der Ladestand um 0 Uhr ist der vom Ende des Vortags: Alle Tage ab dem "
               + f"{kette_ab or date(JAHR, 1, 1):%d.%m.} werden" + " mit den Einstellungen links nacheinander gerechnet. Geplant wird über beide Tage, am nächsten Tag wird mit "
               "neuen Preisen neu geplant. Die Kacheln gelten für den gewählten Tag.")
    plan, plan_ref = erg.speicher_opt, erg.speicher_ref
    aus_pv = speicher_aus_pv_kw(erg, True)
    heute = np.asarray(erg.index.date == tag)
    um_24 = int(heute.sum())
    q = st.columns(3 + speicher.netzladen)
    q[0].metric("Geladen aus PV", f"{aus_pv[heute].sum() / 4:.1f} kWh".replace(".", ","))
    if speicher.netzladen:
        q[1].metric("Geladen aus dem Netz", f"{(plan.laden_kw - aus_pv)[heute].sum() / 4:.1f} kWh".replace(".", ","))
    q[-2].metric("Ans Haus abgegeben", f"{plan.entladen_kw[heute].sum() / 4:.1f} kWh".replace(".", ","),
                f"wie geplant {plan_ref.entladen_kw[heute].sum() / 4:.1f} kWh".replace(".", ","), delta_color="off",
                delta_arrow="off", help="„Wie geplant“: lädt nur PV-Überschuss und entlädt bei Bedarf, ohne auf den Preis zu achten.")
    q[-1].metric("Ladestand um 24 Uhr", f"{plan.ladestand_kwh[um_24]:.1f} kWh".replace(".", ","),
                f"um 0 Uhr {plan.ladestand_kwh[0]:.1f} kWh".replace(".", ","), delta_color="off", delta_arrow="off",
                help="Der Unterschied zählt in den Tageskosten mit dem Wert, den der Strom am Folgetag hat: "
                     + euro(restwert_ct(erg, tag, True), True) + ".")
    f = make_subplots(specs=[[{"secondary_y": True}]])
    f.add_scatter(x=x, y=aus_pv, name="Lädt aus PV", stackgroup="s", fillcolor=PV_FARBE, line=dict(width=0, shape="hv"))
    if speicher.netzladen:
        f.add_scatter(x=x, y=plan.laden_kw - aus_pv, name="Lädt aus dem Netz", stackgroup="s", fillcolor="#64748b",
                      line=dict(width=0, shape="hv"))
    f.add_scatter(x=x, y=-plan.entladen_kw, name="Entlädt ins Haus", stackgroup="e", fillcolor=SPEICHER_FARBE,
                  line=dict(width=0, shape="hv"))
    f.update_traces(hovertemplate="%{y:.2f} kW")
    xs = x.append(x[-1:] + pd.Timedelta(minutes=15))       # Ladestand gilt am Anfang jeder Viertelstunde, plus Endwert
    f.add_scatter(x=xs, y=plan.ladestand_kwh, name="Ladestand", line=dict(color="#111", width=2),
                  hovertemplate="%{y:.1f} kWh", secondary_y=True)
    f.add_scatter(x=xs, y=plan_ref.ladestand_kwh, name="Ladestand wie geplant",
                  line=dict(color="#111", width=1.2, dash="dash"), hovertemplate="%{y:.1f} kWh", secondary_y=True)
    for grenze, titel in ((speicher.min_kwh, "Untere Ladegrenze"), (speicher.obergrenze_kwh, "Obere Ladegrenze")):
        if 0 < grenze < speicher.kapazitaet_kwh:
            f.add_scatter(x=[xs[0], xs[-1]], y=[grenze, grenze], name=titel, mode="lines", hoverinfo="skip",
                          line=dict(color="#dc2626", width=1, dash="dot"), secondary_y=True)
    f.update_layout(height=340, hovermode="x unified", legend=dict(orientation="h", y=-0.3), margin=dict(t=10, l=10, r=10, b=10))
    f.update_xaxes(title_text="Uhrzeit (Ortszeit, Tag und Folgetag)")
    gleiche_zeitachse(f)
    f.update_yaxes(title_text="Leistung in kW", range=[-speicher.leistung_kw * 1.05, speicher.leistung_kw * 1.05], secondary_y=False)
    f.update_yaxes(title_text="Ladestand in kWh", range=[-speicher.kapazitaet_kwh * 1.05, speicher.kapazitaet_kwh * 1.05],
                   tickvals=[0, speicher.kapazitaet_kwh / 2, speicher.kapazitaet_kwh], showgrid=False, secondary_y=True)
    st.plotly_chart(f, width="stretch", key="fig_speicher")

if geraete:
    st.subheader("Beitrag der einzelnen Geräte")
    gespart = summe[DYN_REF] - k_opt
    st.markdown(f"{'Verschieben, Speicher und Wärmepumpe sparen' if speicher and wp else 'Verschieben und Speichersteuerung sparen' if speicher else 'Verschieben und Wärmepumpe sparen' if wp else 'Verschieben spart'} an diesem Tag **{euro(gespart)}**"
                + (f" ({gespart / ref * 100:.0f} % der Gerätekosten)." if ref > 0 and not ANLAGEN and not wp else "."))
    if speicher:
        st.caption("Der Speicher ist in der Tabelle nicht enthalten: Gerätestrom, der aus ihm kommt, zählt hier wie Netzstrom.")
    if pv_an:
        ref_pv, opt_pv = geraete_mit_pv(erg, False), geraete_mit_pv(erg, True)
        kosten_ref, kosten_opt = ({n: w[0] for n, w in d.items()} for d in (ref_pv, opt_pv))
        st.caption("PV-Strom wird nach Leistung auf Haushalt und Geräte aufgeteilt. Kosten = Netzstrom + entgangene Vergütung "
                   "für selbst genutzten PV-Strom. Die Summe der Geräte kann deshalb leicht von der Ersparnis oben abweichen.")
    last_ref_t, last_opt_t = erg.lastgang_kw(False), erg.lastgang_kw(True)
    gesamt_ref = erg.basis_kw(False) + sum(last_ref_t.values())
    gesamt_opt = erg.basis_kw(True) + sum(last_opt_t.values())
    st.caption("Optimierung: **MILP** (PuLP, Solver CBC)"
               + (f" · Leistungsgrenze {grenze_kw:.1f} kW" if grenze_kw else "")
               + f" · Höchstlast wie geplant {gesamt_ref.max():.1f} kW → optimiert {gesamt_opt.max():.1f} kW")
    st.dataframe(pd.DataFrame([{
        "Gerät": g.name,
        "Läuft geplant": _zeitraum(last_ref_t[g.name]),
        "Läuft optimal": _zeitraum(last_opt_t[g.name]),
        "kWh": round(g.energie_kwh, 2),
        **({"davon PV geplant": round(ref_pv[g.name][1], 2), "davon PV optimal": round(opt_pv[g.name][1], 2)} if pv_an else {}),
        "Kosten geplant (€)": f"{kosten_ref[g.name] / 100:.2f}",
        "Kosten optimal (€)": f"{kosten_opt[g.name] / 100:.2f}",
        "Ersparnis (€)": f"{(kosten_ref[g.name] - kosten_opt[g.name]) / 100:.2f}",
    } for g in erg.geraete]), hide_index=True, width="stretch")

with st.expander("So wird gerechnet"):
    st.markdown(f"""
- **Strompreis** = (Börse + Lieferant + Netzentgelt + Umlagen + Stromsteuer + Konzessionsabgabe) × 1,19,
  je Viertelstunde – Werte siehe Tabelle „Preisbestandteile“. Fixkosten kommen getrennt dazu.
- **Tageskosten** = Haushaltslast von 0 bis 24 Uhr + an diesem Tag geplante Geräteläufe + Fixkosten je Tag. Die Energiemenge
  ist in allen Tarifen gleich.
- **Fixkosten dynamisch:** Netz-Grundpreis 150 €/a netto (RheinNetz 2026). Mit Modul 3 abzüglich 95,58 €/a netto, weil es Modul 3
  nur zusammen mit der pauschalen Reduzierung nach Modul 1 gibt. Beides × 1,19 / 365. Grundpreis des Lieferanten und Smart Meter sind nicht enthalten.
  Modul 1 und 3 setzen eine steuerbare Verbrauchseinrichtung voraus, z. B. die Wallbox.
- **PV-Anlage** (wenn eingeschaltet): Leistung = {ANLAGE_KWP:.1f} kWp × Strahlung auf die Modulfläche × {WIRKUNGSGRAD:.2f}, höchstens
  {WECHSELRICHTER_KW:.0f} kW (Open-Meteo 2026). In jeder Viertelstunde gilt: Haushalt + Geräte − PV = Netzbezug − Einspeisung. PV-Strom deckt immer
  zuerst den Verbrauch im Haus. Die Optimierung entscheidet, wann die Geräte laufen, und damit auch, wie viel selbst verbraucht wird.
  Ist sogar der Endpreis negativ, regelt sie die Anlage ab, weil Netzbezug dann bezahlt wird (nur im optimierten Betrieb).
  Vergütung {verguetung:.1f} ct/kWh, bei negativem Börsenpreis 0. Der Festpreis wird mit PV ebenfalls optimiert. Anschaffungskosten sind nicht enthalten.
- **Wettervorhersage:** Sie reicht 24 Stunden. Der Rechner plant um 0 Uhr und kennt den PV-Ertrag nur für den gewählten Tag. Für den Folgetag
  erwartet er je Uhrzeit den Durchschnitt der letzten sieben Tage. Mit Speicher wird am nächsten Tag mit dem dann bekannten Wetter neu geplant.
  Die Vorhersage für den gewählten Tag gilt als fehlerfrei, die Ersparnis ist also eher zu hoch.
- **Batteriespeicher** (wenn eingeschaltet): {KAPAZITAET_KWH:g} kWh, 0,5 kW je kWh, untere und obere Ladegrenze einstellbar, Wirkungsgrad {WIRKUNGSGRAD_GESAMT:.0%} für Laden und
  Entladen zusammen. Solarstrom geht zuerst in den eigenen Verbrauch und
  erst danach in den Speicher: In jeder Viertelstunde lädt nur der Überschuss. Haushaltsgeräte starten nur, wenn der PV-Überschuss für das ganze
  Programm reicht. Gibt es im Zeitfenster keine solche Zeit, zählt nur der Preis. „Wie geplant“ entlädt er, sobald das Haus Strom braucht, optimiert dann, wenn es am
  meisten spart. Mit „Auch aus dem Netz laden“ darf die Optimierung auch billigen Netzstrom laden, außer während einer § 14a-Dimmung. Er speist nichts ein. Die Tage sind verkettet: Am 01.01. steht er
  an der unteren Ladegrenze, danach beginnt jeder Tag mit dem Ladestand vom Ende des Vortags. Er plant über Tag und Folgetag, übernommen wird nur der erste Tag.
  Strom, der am Ende des Folgetags übrig wäre, zählt bei der Planung mit dem mittleren Strompreis beider Tage. In der Tagesansicht laufen die
  gewählten Geräte dabei jeden Tag. Läuft ein Gerät vom Vortag nach Mitternacht noch, erscheint es im Diagramm als „Geräte vom Vortag“, seine Kosten zählen zum Vortag.
  Liegt um 24 Uhr mehr Strom im Speicher als um 0 Uhr, wird das gutgeschrieben, sonst abgezogen. Wert je kWh: so viel, wie eine
  zusätzliche kWh am Folgetag spart (Schattenpreis der Optimierung).
  Ohne PV bringt er beim Festpreis nichts. Anschaffung, Alterung und Standby-Verbrauch sind nicht enthalten.
- **Wärmepumpe** (wenn eingeschaltet): Vaillant aroTHERM plus VWL 75/8.1 aus dem Daten-Logbuch. Das Haus ist ein einziger Raum, der Wärme speichert
  ({WP_PARAMETER['speicherfaehigkeit_kwh_k']:.2f} kWh je °C) und verliert ({WP_PARAMETER['ua_kw_k']:.2f} kW je °C Unterschied zu draußen). Personen, Geräte und Sonne heizen mit.
  Der COP hängt nur von der Außentemperatur ab. Je Viertelstunde heizt sie oder macht Warmwasser, mindestens 30 Minuten am Stück.
  „Wie geplant“ hält ein Thermostat 20,5 °C, optimiert schwankt die Raumtemperatur im gewählten Band. Raumtemperatur und Warmwasser gehen
  auf den nächsten Tag über, dafür rechnet die App 7 bis 13 Tage vor dem gewählten Tag mit. Dann beginnt auch der Batteriespeicher dort.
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
  Der Hausanschluss begrenzt Haushalt + Geräte. Die § 14a-Dimmung begrenzt nur Wallbox und Wärmepumpe.
- **Validierung:** Ohne Grenze und mit E-Auto am Stück liefert das MILP dieselben Kosten wie das vollständige
  Durchrechnen aller Startzeiten je Gerät (automatischer Test).
- Die Preise im Fenster gelten als bekannt. Tatsächlich stehen die Preise des Folgetags erst nach der Day-Ahead-Auktion
  gegen 13:00 Uhr fest (blaue Linie). Wer vorher plant, kennt nur die Preise bis Mitternacht (blau hinterlegt). Die Wallbox ist eine steuerbare Verbrauchseinrichtung nach § 14a;
  Waschmaschine, Trockner und Spülmaschine sind es nicht (Modul 3 gilt für sie nur bei gemeinsamem Zähler).
""")
