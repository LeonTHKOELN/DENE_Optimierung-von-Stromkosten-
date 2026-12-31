from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from dene_shift.geraete import STANDARD_GERAETE, Geraet, bester_start, kosten_je_start, zeit_zu_slot
from dene_shift.slp import jahresprofil, tagtyp, feiertage
from dene_shift.tarif import Tarif, endkundenpreis, tarifstufe

JAHR = 2025


def test_slp_energie_und_dst():
    slp = jahresprofil(JAHR, 3000)
    assert slp["kwh"].sum() == pytest.approx(3000)
    tage = slp.groupby(slp.index.date).size()
    assert tage.min() == 92 and tage.max() == 100           # Zeitumstellung
    assert (slp["kw"] > 0).all()


def test_tagtyp():
    ft = feiertage(JAHR, "NW")
    assert tagtyp(pd.Timestamp("2025-06-19").date(), ft) == "FT"   # Fronleichnam NRW
    assert tagtyp(pd.Timestamp("2025-12-24").date(), ft) == "SA"
    assert tagtyp(pd.Timestamp("2025-03-12").date(), ft) == "WT"


def test_tarifstufen_rheinnetz():
    idx = pd.DatetimeIndex(pd.to_datetime(["2025-01-02 00:00", "2025-01-02 05:45", "2025-01-02 17:00",
                                           "2025-01-02 19:30", "2025-01-02 23:45"])).tz_localize("Europe/Berlin")
    assert list(tarifstufe(idx, Tarif())) == ["NT", "ST", "HT", "ST", "NT"]


def test_endkundenpreis_rechnung():
    t = Tarif()                                                 # Lieferantenaufschlag: Standard 2 ct/kWh netto
    idx = pd.date_range("2025-01-02 18:00", periods=1, freq="15min", tz="Europe/Berlin")
    df = endkundenpreis(pd.Series([10.0], index=idx), t, modul3=True)
    netto = 10 + 2 + 6.64 + 1.559 + 0.941 + 0.446 + 2.05 + 1.666
    assert df["brutto"].iloc[0] == pytest.approx(netto * 1.19)
    df2 = endkundenpreis(pd.Series([10.0], index=idx), t, modul3=False)
    assert df2["netz"].iloc[0] == 3.78


def test_kosten_je_start_handrechnung():
    preis = np.array([10, 20, 30, 40.0])
    k = kosten_je_start(preis, (4.0, 4.0))          # 1 kWh je Viertelstunde
    assert list(k) == [30, 50, 70]


def test_bester_start_findet_minimum_und_haelt_fenster():
    preis = np.array([50, 50, 50, 5, 5, 50, 1, 1.0])
    g = Geraet("x", (4.0, 4.0), 1, flex_stunden=1.25)   # 5 Slots Fenster
    v = bester_start(preis, g, 0)
    assert v.start_opt == 3 and v.ersparnis_ct == pytest.approx(90)
    v2 = bester_start(preis, Geraet("x", (4.0, 4.0), 1, flex_stunden=10), 0)
    assert v2.start_opt == 6


def test_zeit_zu_slot_dst():
    idx = pd.date_range("2025-03-30", periods=96 * 2, freq="15min", tz="Europe/Berlin")
    s = zeit_zu_slot(idx, pd.Timestamp("2025-03-30"), "04:00")
    assert idx[s].hour == 4 and s == 12                    # 4 h Ortszeit = 3 h Realzeit


def test_preisdatei_energy_charts_und_stundenwerte(tmp_path):
    from dene_shift.preise import kombiniere, lies_preisdatei
    viertel = tmp_path / "q.csv"
    viertel.write_text("Datum (MEZ),Nicht Erneuerbar,Day Ahead Auktion (DE-LU)\n"
                       ",Leistung (MW),\"Preis (EUR/MWh, EUR/tCO2)\"\n"
                       "2025-10-01T00:00+02:00,25000,102.6\n2025-10-01T00:15+02:00,25100,92.2\n")
    stunde = tmp_path / "h.csv"
    stunde.write_text("Datum;Preis\n2025-03-30T01:00+01:00;50,0\n2025-03-30T03:00+02:00;60,0\n")
    q, h = lies_preisdatei(viertel, 2025), lies_preisdatei(stunde, 2025)
    assert q.loc["2025-10-01 00:00"] == pytest.approx(10.26)       # nicht die MW-Spalte
    assert h.loc["2025-03-30 01:45"] == pytest.approx(5.0)          # Stundenwert auf 4 Viertelstunden
    assert h.loc["2025-03-30 03:00"] == pytest.approx(6.0)          # Sommerzeit-Sprung
    k = kombiniere([q, h])
    assert k.notna().sum() == q.notna().sum() + h.notna().sum()


def test_fehlender_boersenpreis_bleibt_fehlend():
    idx = pd.date_range("2025-01-02", periods=2, freq="15min", tz="Europe/Berlin")
    df = endkundenpreis(pd.Series([np.nan, 5.0], index=idx), Tarif(), modul3=False)
    assert np.isnan(df["brutto"].iloc[0]) and not np.isnan(df["brutto"].iloc[1])


def test_gemessene_profile_wie_excel():
    from dene_shift.geraete import STANDARD_GERAETE as G
    assert G["Waschmaschine"].energie_kwh == pytest.approx(0.48, abs=0.01)
    assert G["Trockner"].energie_kwh == pytest.approx(1.46, abs=0.01)
    assert G["Waschtrockner"].energie_kwh == pytest.approx(1.94, abs=0.01)
    assert G["Spülmaschine"].energie_kwh == pytest.approx(0.88, abs=0.01)
    assert G["Waschtrockner"].dauer_slots == 12


def test_eauto_wie_excel():
    from dene_shift.geraete import STANDARD_GERAETE as G
    e = G["E-Auto"]
    assert e.energie_kwh == pytest.approx(5.61, abs=0.01) and not e.im_h25
    assert e.profil_kw == pytest.approx((11, 11, 0.44), abs=0.01)   # wie AP3-Excel



def test_tagesanalyse_mit_echten_preisen():
    from dene_shift import auswertung as aw
    from dene_shift.preise import lade_mitgeliefert
    preis = endkundenpreis(lade_mitgeliefert(2026)[0], Tarif(), modul3=True)["brutto"]
    slp = jahresprofil(2026, 2800)
    geraete = list(STANDARD_GERAETE.values())
    erg = aw.tag_konkret(preis, slp["kw"], geraete, pd.Timestamp("2026-02-10"))
    assert len(erg.preis_ct) == 192
    for g, v in zip(geraete, erg.verschiebungen):
        assert v.ersparnis_ct >= 0 and v.start_opt >= v.start_ref
        assert v.start_opt + g.dauer_slots <= v.start_ref + g.flex_stunden * 4



def test_eauto_ladestand_und_reichweite():
    from dene_shift.geraete import eauto, eauto_km_max, eauto_soc_ankunft
    # Handrechnung: 31 km x 0,181 = 5,611 kWh (inkl. Ladeverluste) = 7,3 % von 77 kWh
    assert eauto_soc_ankunft(31) == pytest.approx(0.80 - 5.611 / 77, abs=1e-4)
    km = eauto_km_max(0.8)
    assert eauto_soc_ankunft(km) >= 0.20 > eauto_soc_ankunft(km + 1)
    assert eauto(km).energie_kwh <= 0.6 * 77 + 1e-6


def test_mindestleistung_14a():
    from dene_shift.netz import ist_steuve, mindestleistung_ems
    assert [round(mindestleistung_ems(n), 2) for n in (1, 2, 3)] == [4.2, 7.56, 10.5]
    assert mindestleistung_ems(2, p_wp_kw=15) == pytest.approx(6 + 0.8 * 4.2)
    assert not ist_steuve(4.2) and ist_steuve(11)


@pytest.mark.parametrize("pmin", [1.38, 4.14])
def test_mindestladeleistung_und_dimmung(pmin):
    """Höchstens eine Rest-Viertelstunde unter Pmin, Deckel eingehalten, Energie exakt, Optimum nie teurer als Referenz."""
    from dene_shift.geraete import eauto, laden_sofort
    from dene_shift.optimierung import Fenster, optimiere
    rng = np.random.default_rng(1)
    for km in (5, 10, 31, 120):
        g, preis = eauto(km), rng.uniform(-5, 40, 52)
        deckel = np.full(52, np.inf)
        deckel[:8] = 4.2
        ref = laden_sofort(g.energie_kwh, 0, np.minimum(11.0, deckel), pmin)
        opt = optimiere(preis, [g], [Fenster(0, 52)], eauto_flexibel=True, eauto_pmin_kw=pmin, steuve_grenze_kw=deckel)
        for p in (ref, opt.last_kw["E-Auto"]):
            assert p.sum() * 0.25 == pytest.approx(g.energie_kwh, abs=1e-4)
            assert ((p > 1e-6) & (p < pmin - 1e-5)).sum() <= 1 and (p <= np.minimum(11.0, deckel) + 1e-5).all()
        assert opt.kosten_ct["E-Auto"] <= (preis * ref).sum() * 0.25 + 1e-4


def test_dimmung_trifft_nur_steuve():
    from dene_shift.optimierung import Fenster, optimiere
    g = Geraet("Spülmaschine", (6.0,), 1)
    opt = optimiere(np.ones(4), [g], [Fenster(0, 1)], steuve_grenze_kw=np.full(4, 4.2))
    assert opt.status == "Optimal" and opt.last_kw["Spülmaschine"][0] == 6.0


def test_milp_gleich_enumeration_ohne_grenze():
    from dene_shift.optimierung import Fenster, optimiere
    from dene_shift.geraete import bester_start
    rng = np.random.default_rng(3)
    preis = rng.uniform(5, 40, 192)
    geraete = [STANDARD_GERAETE[n] for n in ("Waschtrockner", "Spülmaschine", "E-Auto")]
    fenster = [Fenster(36, 36 + 96), Fenster(32, 32 + 96), Fenster(72, 72 + 52)]
    opt = optimiere(preis, geraete, fenster)
    enum = sum(bester_start(preis, g, f.start, f.ende).kosten_opt_ct for g, f in zip(geraete, fenster))
    assert opt.status == "Optimal" and sum(opt.kosten_ct.values()) == pytest.approx(enum, rel=1e-6)


def test_milp_beispiel_6_viertelstunden():
    """Handbeispiel aus der Projektdoku: E-Auto 5,5 kWh flexibel + Waschmaschine 2x2 kW, Grenze 11 kW."""
    from dene_shift.geraete import Geraet
    from dene_shift.optimierung import Fenster, optimiere
    preis = np.array([30, 25, 10, 8, 12, 28.0])
    auto = Geraet("E-Auto", (11.0, 11.0), 7)
    wm = Geraet("Waschmaschine", (2.0, 2.0), 3)
    ohne = optimiere(preis, [auto, wm], [Fenster(0, 6)] * 2, eauto_flexibel=True)
    mit = optimiere(preis, [auto, wm], [Fenster(0, 6)] * 2, eauto_flexibel=True, grenze_kw=11)
    assert sum(ohne.kosten_ct.values()) == pytest.approx(58.5)
    assert sum(mit.kosten_ct.values()) == pytest.approx(61.5)
    gesamt = mit.last_kw["E-Auto"] + mit.last_kw["Waschmaschine"]
    assert gesamt.max() <= 11 + 1e-6 and mit.last_kw["E-Auto"].sum() * 0.25 == pytest.approx(5.5)


def test_milp_grenze_unerfuellbar():
    from dene_shift.optimierung import Fenster, optimiere
    opt = optimiere(np.ones(8), [STANDARD_GERAETE["E-Auto"]], [Fenster(0, 8)], grenze_kw=5)
    assert opt.status != "Optimal"


def test_mindestleistung_wirkt_bei_knappem_anschluss():
    """Bleiben neben dem Haushalt nur 3 kW, kann dreiphasig (4,14 kW) nicht geladen werden, einphasig schon."""
    from dene_shift.geraete import eauto
    from dene_shift.optimierung import Fenster, optimiere
    arg = dict(grundlast_kw=np.full(52, 2.0), grenze_kw=5.0, eauto_flexibel=True)
    preis, g = np.linspace(10, 30, 52), eauto(31)
    assert optimiere(preis, [g], [Fenster(0, 52)], eauto_pmin_kw=4.14, **arg).status != "Optimal"
    assert optimiere(preis, [g], [Fenster(0, 52)], eauto_pmin_kw=1.38, **arg).status == "Optimal"


def test_stromsteuer_2027():
    from dene_shift.tarif import STROMSTEUER_2027
    idx = pd.date_range("2026-01-02", periods=4, freq="15min", tz="Europe/Berlin")
    b = pd.Series([5.0, 8.0, 10.0, -2.0], index=idx)
    alt, neu = (endkundenpreis(b, t, True)["brutto"] for t in (Tarif(), Tarif(stromsteuer=STROMSTEUER_2027)))
    assert (alt - neu).to_numpy() == pytest.approx(1.95 * 1.19)      # überall gleich viel günstiger


def test_sfh28_wie_logbuch():
    from dene_shift.haushalt import VERBRAUCH_KWH, lade_sfh28, restfaktor
    s = lade_sfh28()
    assert len(s) == 35040 and s["kw"].sum() / 4 == pytest.approx(3114.8, abs=0.1)
    # Die Restlast der App stimmt mit den Spalten im Logbuch überein
    for geraete, spalte in {("Spülmaschine",): "ohne_geschirrspueler_w", ("Waschmaschine",): "ohne_waschmaschine_w",
                            ("Waschtrockner",): "ohne_waschtrockner_w",
                            ("Spülmaschine", "Waschtrockner"): "ohne_alle_drei_w",
                            ("Spülmaschine", "Waschmaschine", "Waschtrockner"): "ohne_alle_drei_w"}.items():
        assert (s["haushalt_w"] * restfaktor(geraete)).to_numpy() == pytest.approx(s[spalte].to_numpy(), abs=0.01)
    assert restfaktor([]) == 1 and restfaktor(["E-Auto"]) == 1
    assert VERBRAUCH_KWH == pytest.approx(3099.4, abs=0.1)


def test_sfh28_tagtyp_passt():
    """Jeder Tag 2026 (Feiertage NRW) hat einen Quelltag 2019 mit gleichem Tagtyp (Feiertage Niedersachsen)."""
    from dene_shift.haushalt import lade_sfh28
    q = lade_sfh28()["quelltag_2019"].groupby(lambda t: t.date()).first()
    ft26, ft19 = feiertage(2026, "NW"), feiertage(2019, "NI")
    assert len(q) == 365
    assert all(tagtyp(tag, ft26) == tagtyp(quelle.date(), ft19) for tag, quelle in q.items())


def test_h25_wie_logbuch():
    """Ein Januar-Samstag entspricht der Tabelle im Blatt H25_skaliert (Logbuch-Summe 3.098 statt 3.099 kWh)."""
    from dene_shift.slp import lade_h25
    slp = jahresprofil(2026, 3099)
    assert slp.loc["2026-01-10", "kwh"].to_numpy() == pytest.approx(lade_h25()[(1, "SA")], rel=1e-3)


def _app(geraete=()):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    for name in geraete:
        app.checkbox(key=f"a_{name}").set_value(True)
    return app.run() if geraete else app


def _app_mit_geraeten():
    return _app(("Waschtrockner", "Spülmaschine", "E-Auto"))


def test_app_startet_ohne_geraete():
    app = _app()
    assert not app.exception and not app.error and len(app.metric) == 2
    assert not any(app.checkbox(key=f"a_{name}").value for name in STANDARD_GERAETE)
    app.toggle(key="pv_an").set_value(True).run()
    assert not app.exception and not app.error


@pytest.mark.parametrize("tag", ["2026-01-01", "2026-03-29", "2026-10-25", "2026-12-21", "2026-12-22", "2026-12-23",
                                 "2026-12-31"])
def test_app_laeuft_fuer_jeden_tag(tag):
    from datetime import date
    app = _app_mit_geraeten()
    app.date_input(key="tag").set_value(date.fromisoformat(tag)).run()
    assert not app.exception and not app.error
    assert bool(app.metric) == (tag <= "2026-12-22")           # Börsenpreise bis 22.12.2026


def test_tageskosten_handrechnung():
    from dene_shift.auswertung import TagesErgebnis
    from dene_shift.tageskosten import FIXKOSTEN, HAUSHALT, fixkosten_ct, kosten_dynamisch, kosten_festpreis
    idx = pd.date_range("2026-01-02", periods=192, freq="15min", tz="Europe/Berlin")
    preis = np.where(np.arange(192) < 96, 20.0, 1000.0)          # Folgetag darf nicht in die Haushaltslast eingehen
    erg = TagesErgebnis(idx, preis, np.full(192, 0.5), [], [])
    assert kosten_dynamisch(erg, "2026-01-02", True, 40) == pytest.approx({HAUSHALT: 12 * 20, FIXKOSTEN: 40})
    assert kosten_festpreis(erg, "2026-01-02", 37.3) == pytest.approx({HAUSHALT: 12 * 37.3})
    assert fixkosten_ct(False) == pytest.approx(150 * 1.19 / 365 * 100)
    assert fixkosten_ct(True) == pytest.approx((150 - 95.58) * 1.19 / 365 * 100)


def test_app_tageskosten():

    def kosten(app):
        assert not app.exception and len(app.metric) == 3
        return [float(m.value.split()[0].replace(",", ".")) for m in app.metric]

    app = _app_mit_geraeten()
    aufschlag = 15.9 * 0.02 * 1.19                              # 2 ct/kWh netto auf 15,9 kWh
    assert app.number_input(key="f_Waschtrockner").value == 24
    assert kosten(app)[2] == pytest.approx(3.90 + aufschlag, abs=0.01)      # Waschtrockner läuft Mi 02:15 statt Di 11:45
    app.number_input(key="f_Waschtrockner").set_value(10.0).run()          # Kontrollwerte mit Fenster bis 18 Uhr
    fest, geplant, optimiert = kosten(app)                  # 10.02.2026 mit Modul 3
    assert (fest, geplant, optimiert) == pytest.approx((5.93, 4.80 + aufschlag, 4.00 + aufschlag), abs=0.01)
    app.toggle(key="modul3").set_value(False).run()            # festes Netzentgelt
    assert kosten(app)[:3] == pytest.approx([5.93, 4.90 + aufschlag, 4.49 + aufschlag], abs=0.01)
    app.number_input(key="aufschlag").set_value(0.0).run()
    assert kosten(app)[:3] == pytest.approx([5.93, 4.90, 4.49], abs=0.01)


# ------------------------------------------------------------------ PV-Anlage
def _pv_fall(preis, pv, verg, profil=(2.0, 2.0), basis=0.0, grenze=None):
    from dene_shift.optimierung import Fenster, optimiere
    n = len(preis)
    g = Geraet("Spülmaschine", profil, 1)
    opt = optimiere(np.array(preis, float), [g], [Fenster(0, n)], np.full(n, basis), grenze, pv_kw=np.array(pv, float),
                    verguetung_ct=np.array(verg, float))
    return opt, opt.last_kw["Spülmaschine"]


def test_pv_logbuch_kontrollwerte():
    from dene_shift.pv import einspeiseverguetung, pv_leistung
    pv = pv_leistung()
    assert pv.sum() / 4 == pytest.approx(8704, abs=1) and pv.max() <= 6
    assert pv.loc["2026-06-25 10:30"] == pytest.approx(4.29, abs=0.01)      # Prüfwert 08:30 UTC
    assert list(einspeiseverguetung(pd.Series([-0.01, 0.0, 5.0]))) == [0, 7.7, 7.7]


def test_pv_geraet_laeuft_in_der_sonne():
    """Handrechnung: Netzstrom ist morgens etwas billiger, der PV-Strom ist trotzdem günstiger (7,7 statt 25 ct)."""
    opt, last = _pv_fall([25, 25, 30, 30, 30, 30], [0, 0, 0, 4, 4, 0], [7.7] * 6)
    assert opt.status == "Optimal" and list(np.flatnonzero(last)) == [3, 4]


def test_pv_negativer_preis_kein_doppelter_handel():
    """Bei negativem Endpreis darf das Modell nicht beliebig Netzstrom beziehen und gleichzeitig einspeisen."""
    opt, last = _pv_fall([-5, -5, -5, -5], [4, 4, 0, 0], [0] * 4)
    assert opt.status == "Optimal" and list(np.flatnonzero(last)) == [2, 3]         # bezahlter Bezug ohne Sonne


def test_pv_abregelung_nur_bei_negativem_endpreis():
    from dene_shift.pv import abregeln
    assert list(abregeln(np.array([4, 4, 4.0]), np.array([-0.1, 0, 30]))) == [0, 4, 4]


def test_pv_hausanschluss_zaehlt_netzbezug():
    assert _pv_fall([30, 30], [0, 0], [7.7] * 2, basis=2.0, grenze=3)[0].status != "Optimal"
    assert _pv_fall([30, 30], [2, 2], [7.7] * 2, basis=2.0, grenze=3)[0].status == "Optimal"


@pytest.mark.parametrize("tag", ["2026-01-15", "2026-03-29", "2026-05-01", "2026-06-21", "2026-08-16", "2026-12-22"])
@pytest.mark.parametrize("ankunft", ["18:00", "12:00"])
def test_pv_tageskosten_stimmen_mit_netzbilanz(tag, ankunft):
    from dataclasses import replace
    from dene_shift import auswertung as aw
    from dene_shift.haushalt import lade_sfh28
    from dene_shift.preise import lade_mitgeliefert
    from dene_shift.pv import einspeiseverguetung, pv_leistung
    from dene_shift.tageskosten import kosten_dynamisch, restwert_ct
    boerse = lade_mitgeliefert(2026)[0]
    preis = endkundenpreis(boerse, Tarif(), True)["brutto"]
    geraete = [STANDARD_GERAETE["Waschtrockner"], STANDARD_GERAETE["Spülmaschine"],
               replace(STANDARD_GERAETE["E-Auto"], standard_start=ankunft)]
    basis = lade_sfh28()["kw"]
    arg = dict(grenze_kw=30, eauto_flexibel=True, eauto_pmin_kw=4.14)
    erg = aw.tag_konkret(preis, basis, geraete, pd.Timestamp(tag), pv_kw=pv_leistung(),
                         verguetung_ct=einspeiseverguetung(boerse), **arg)
    assert erg.status == "Optimal"
    gueltig, heute = np.isfinite(erg.preis_ct), erg.index.date == pd.Timestamp(tag).date()

    def netzkosten(last, optimiert):
        netto = last - erg.pv(optimiert)
        k = np.where(netto > 0, erg.preis_ct * netto, erg.verguetung_ct * netto)
        return np.where(gueltig, k, 0) * 0.25

    kosten = {}
    for optimiert in (False, True):
        last = erg.grundlast_kw + sum(erg.lastgang_kw(optimiert).values())
        k, k0 = netzkosten(last, optimiert), netzkosten(erg.grundlast_kw, optimiert)
        soll = k[heute].sum() + (k - k0)[~heute].sum()
        kosten[optimiert] = sum(kosten_dynamisch(erg, pd.Timestamp(tag), optimiert, 0).values())
        if gueltig.all():
            assert kosten[optimiert] == pytest.approx(soll, abs=0.01)
    assert kosten[True] <= kosten[False] + 0.01
    ohne = aw.tag_konkret(preis, basis, geraete, pd.Timestamp(tag), **arg)
    assert kosten[True] <= sum(kosten_dynamisch(ohne, pd.Timestamp(tag), True, 0).values()) + 0.01


def test_pv_dimmung_begrenzt_nur_netzbezug():
    from dene_shift import auswertung as aw
    from dene_shift.geraete import eauto
    idx = pd.date_range("2026-01-01", "2027-01-01", freq="15min", tz="Europe/Berlin", inclusive="left")
    def reihe(w): return pd.Series(float(w), index=idx)
    erg = aw.tag_konkret(reihe(30), reihe(1), [eauto(31)], pd.Timestamp("2026-06-01"), eauto_flexibel=True,
                         steuve_grenze_kw=np.full(192, 4.2), pv_kw=reihe(4), verguetung_ct=reihe(7.7))
    for o in (False, True):
        assert erg.lastgang_kw(o)["E-Auto"].max() <= 4.2 + 3 + 1e-5       # 4,2 kW Netz + 3 kW PV-Überschuss
    assert erg.lastgang_kw(False)["E-Auto"].max() == pytest.approx(7.2)


def test_app_mit_pv():
    from datetime import date, time
    def zahl(m): return float(m.value.split()[0].replace(",", "."))
    app = _app_mit_geraeten()
    app.toggle(key="pv_an").set_value(True).run()
    for tag in (date(2026, 2, 10), date(2026, 5, 1), date(2026, 12, 22), date(2026, 12, 24)):
        app.date_input(key="tag").set_value(tag).run()
        assert not app.exception and not app.error
    app.date_input(key="tag").set_value(date(2026, 6, 21)).run()
    assert [m.label for m in app.metric[:5]] == ["Festpreis ohne PV", "Festpreis mit PV, wie geplant",
                                                 "Festpreis mit PV, optimiert", "Dynamisch mit PV, wie geplant",
                                                 "Dynamisch mit PV, optimiert"]
    assert zahl(app.metric[2]) <= zahl(app.metric[1]) + 0.01 and zahl(app.metric[4]) <= zahl(app.metric[3]) + 0.01
    abend = zahl(app.metric[4])
    app.time_input(key="s_E-Auto").set_value(time(12, 0)).run()    # Auto steht ab mittags zu Hause
    assert not app.exception and len(app.metric) == 9 and zahl(app.metric[4]) <= abend + 0.01
    ertrag, eigen, verguetet, ohne = (zahl(m) for m in app.metric[5:])
    ohne_pv = zahl(app.metric[0])                               # muss dem Festpreis bei ausgeschalteter PV entsprechen
    app.toggle(key="pv_an").set_value(False).run()
    assert app.metric[0].label == "Festpreis" and zahl(app.metric[0]) == ohne_pv
    assert eigen + verguetet + ohne == pytest.approx(ertrag, abs=0.2)


def test_app_grenze_nur_bei_ueberschreitung():

    def linie(app):
        assert not app.exception
        return any("Leistungsgrenze" in e.proto.spec for e in app.get("plotly_chart"))

    app = _app_mit_geraeten()
    assert not linie(app)                                      # 30 kW werden nie erreicht
    app.number_input(key="grenze").set_value(11.0).run()       # wie geplant: 11 kW Wallbox + Haushalt
    assert linie(app)
    app.checkbox(key="grenze_an").set_value(False).run()
    assert not linie(app)


def test_app_lastprofil_in_der_hilfe():
    app = _app_mit_geraeten()
    for name in ("Trockner", "Waschmaschine", "Waschtrockner", "Spülmaschine", "E-Auto"):
        assert "data:image/svg+xml;base64," in app.checkbox(key=f"a_{name}").help
    app.slider(key="km").set_value(100).run()                  # E-Auto-Profil folgt der Strecke
    assert "18,10 kWh" in app.checkbox(key="a_E-Auto").help and not app.exception


def test_app_dimmung_wird_angezeigt():
    app = _app()
    assert not app.info
    app.checkbox(key="dimm_an").set_value(True).run()
    assert not app.exception and "ab 18:00 Uhr für 2 h" in app.info[0].value


# ------------------------------------------------------------------ Batteriespeicher
def _sp_fall(preis, last, pv=None, sp=None):
    from dene_shift.optimierung import optimiere
    n = len(preis)
    pv = np.zeros(n) if pv is None else np.array(pv, float)
    return optimiere(np.array(preis, float), [], [], np.array(last, float), None, pv_kw=pv,
                     verguetung_ct=np.full(n, 7.7), speicher=sp, n_plan=n).speicher


def test_speicher_netzladen_handrechnung():
    """Laden zu 10 ct, Entladen zu 30 ct. 0,5 kWh Bedarf brauchen bei 80 % Wirkungsgrad 0,625 kWh Netzstrom."""
    from dene_shift.speicher import Speicher
    plan = _sp_fall([10, 30], [0, 2], sp=Speicher(10, 5, 0.8, netzladen=True))
    assert plan.laden_kw == pytest.approx([2.5, 0]) and plan.entladen_kw == pytest.approx([0, 2])
    # Preisabstand kleiner als die Verluste: 25 / 0,8 = 31,25 > 30, der Speicher bleibt aus
    plan = _sp_fall([25, 30], [0, 2], sp=Speicher(10, 5, 0.8, netzladen=True))
    assert plan.laden_kw.sum() == pytest.approx(0, abs=1e-6)


def test_speicher_speist_nicht_ein():
    """Netzstrom für 1 ct laden und für 7,7 ct verkaufen würde sich lohnen, ist aber ausgeschlossen."""
    from dene_shift.speicher import Speicher
    plan = _sp_fall([1, 1, 1], [0, 0, 0], pv=[0, 1, 0], sp=Speicher(10, 5, 0.9, netzladen=True))
    assert plan.entladen_kw.sum() == pytest.approx(0, abs=1e-6)


def test_speicher_eigenverbrauch_handrechnung():
    from dene_shift.speicher import Speicher, eigenverbrauch
    plan = eigenverbrauch(Speicher(10, 5, 1.0), np.array([0, 4, 4.0]), np.array([6, 0, 0.0]), 3)
    assert plan.laden_kw == pytest.approx([5, 0, 0])                        # höchstens 5 kW, 1 kW wird eingespeist
    assert plan.entladen_kw == pytest.approx([0, 4, 1])


@pytest.mark.parametrize("tag", ["2026-02-10", "2026-03-29", "2026-08-12", "2026-10-25", "2026-12-03", "2026-04-26"])
@pytest.mark.parametrize("mit_pv, netzladen", [(True, False), (True, True), (False, True)])
def test_speicher_bilanz_am_ganzen_tag(tag, mit_pv, netzladen):
    from dene_shift.auswertung import tag_konkret
    from dene_shift.haushalt import lade_sfh28
    from dene_shift.preise import lade_mitgeliefert
    from dene_shift.pv import einspeiseverguetung, pv_leistung
    from dene_shift.speicher import Speicher
    from dene_shift.tageskosten import kosten_dynamisch, restwert_ct
    boerse = lade_mitgeliefert(2026)[0]
    pv = dict(pv_kw=pv_leistung(), verguetung_ct=einspeiseverguetung(boerse)) if mit_pv else {}
    t, sp = pd.Timestamp(tag), Speicher(netzladen=netzladen)

    def rechne(speicher):
        return tag_konkret(endkundenpreis(boerse, Tarif(), True)["brutto"], lade_sfh28()["kw"], [], t, grenze_kw=30,
                           speicher=speicher, **pv)
    erg = rechne(sp)
    heute = np.asarray(erg.index.date == t.date())
    for opt in (False, True):
        plan, (bezug, einspeisung) = erg.speicher(opt), erg.netz_kw(opt)
        assert plan.ladestand_kwh[0] == pytest.approx(plan.ladestand_kwh[-1], abs=1e-5)
        assert plan.ladestand_kwh.min() >= -1e-6 and plan.ladestand_kwh.max() <= sp.kapazitaet_kwh + 1e-6
        assert plan.laden_kw.sum() * sp.wirkungsgrad == pytest.approx(plan.entladen_kw.sum(), abs=1e-3)
        assert np.minimum(plan.laden_kw, plan.entladen_kw).max() < 1e-4         # nie beides zugleich
        assert np.minimum(einspeisung, plan.entladen_kw).max() < 1e-4           # kein Speicherstrom ins Netz
        if not netzladen:
            assert np.minimum(bezug, plan.laden_kw).max() < 1e-4                # lädt nur PV-Überschuss
        direkt = (erg.preis_ct * bezug - (erg.verguetung_ct * einspeisung if mit_pv else 0))[heute].sum() / 4
        assert sum(kosten_dynamisch(erg, t, opt, 0).values()) + restwert_ct(erg, t, opt) == pytest.approx(direkt, abs=0.01)
    kosten = [sum(kosten_dynamisch(e, t, o, 0).values()) for e, o in ((erg, True), (erg, False), (rechne(None), True))]
    assert kosten[0] <= min(kosten[1:]) + 0.02
    null = rechne(Speicher(0, 0))                                               # 0 kWh = kein Speicher
    assert sum(kosten_dynamisch(null, t, True, 0).values()) == pytest.approx(kosten[2], abs=0.02)


def test_app_mit_speicher():
    app = _app()
    fest = app.metric[0].value
    app.toggle(key="speicher_an").set_value(True).run()
    assert not app.exception and app.checkbox(key="netzladen").value is False
    assert app.metric[1].label == "Dynamisch" and "Ohne PV-Anlage" in app.info[0].value      # Speicher bleibt aus
    app.checkbox(key="netzladen").set_value(True).run()
    assert not app.exception and app.metric[0].label == "Festpreis" and app.metric[0].value == fest
    assert app.metric[2].label == "Dynamisch mit Speicher, optimiert"
    app.toggle(key="pv_an").set_value(True).run()
    assert not app.exception and app.metric[4].label == "Dynamisch mit PV + Speicher, optimiert"
    app.number_input(key="speicher_kwh").set_value(5.0).run()
    app.checkbox(key="a_E-Auto").set_value(True).run()
    app.checkbox(key="dimm_an").set_value(True).run()
    assert not app.exception and not app.error


def test_app_zeitdiagramme_sind_deckungsgleich():
    import json
    app = _app()
    for schalter in ("pv_an", "speicher_an"):
        app.toggle(key=schalter).set_value(True)
    app.run()
    layouts = [json.loads(e.proto.spec)["layout"] for e in app.get("plotly_chart")]
    zeit = [(la["xaxis"]["range"], la["xaxis"]["domain"], la["margin"]["l"], la["margin"]["r"]) for la in layouts
            if "Ortszeit" in str(la)]
    assert not app.exception and len(zeit) == 3 and all(z == zeit[0] for z in zeit)


# ------------------------------------------------------------------ Jahresrechnung
def test_jahr_geraetelaeufe_wie_logbuch():
    from dene_shift.haushalt import geraete_kwh
    from dene_shift.jahr import geraete_je_tag
    G = STANDARD_GERAETE
    for namen in (["Waschtrockner", "Spülmaschine"], ["Waschmaschine", "Trockner", "Spülmaschine"], ["Trockner"],
                  ["Waschtrockner", "Waschmaschine", "Trockner"]):
        plan = geraete_je_tag([G[n] for n in namen])
        assert len(plan) == 365
        assert sum(g.energie_kwh for tag in plan for g in tag) == pytest.approx(geraete_kwh(namen))
    plan = geraete_je_tag([G["Waschmaschine"], G["Trockner"], G["E-Auto"]])
    waschen, trocknen = ([any(g.name == n for g in tag) for tag in plan] for n in ("Waschmaschine", "Trockner"))
    assert (sum(waschen), sum(trocknen)) == (204, 113)
    assert all(w for w, t in zip(waschen, trocknen) if t)              # getrocknet wird nur an Waschtagen
    assert all(any(g.name == "E-Auto" for g in tag) for tag in plan)


@pytest.mark.parametrize("anlagen", [False, True])
def test_jahr_gleich_tagesrechnung(anlagen):
    """Die Summen je Tag stimmen mit der Tagesrechnung überein, und Optimieren kostet nie mehr."""
    from dene_shift import auswertung as aw
    from dene_shift.haushalt import lade_sfh28
    from dene_shift.jahr import geraete_je_tag, jahreskosten, rechenbare_tage
    from dene_shift.preise import lade_mitgeliefert
    from dene_shift.pv import einspeiseverguetung, pv_leistung
    from dene_shift.speicher import Speicher
    from dene_shift.tageskosten import fixkosten_ct, kosten_dynamisch
    boerse = lade_mitgeliefert(2026)[0]
    preise = {m: endkundenpreis(boerse, Tarif(), m)["brutto"] for m in (False, True)}
    tage = rechenbare_tage(preise[False])
    assert len(tage) == 355 and tage[-1] == pd.Timestamp("2026-12-21")
    geraete = [STANDARD_GERAETE[n] for n in ("Waschtrockner", "Spülmaschine", "E-Auto")]
    basis = lade_sfh28()["kw"]
    arg = dict(grenze_kw=30, eauto_flexibel=True, eauto_pmin_kw=4.14)
    if anlagen:
        arg |= dict(pv_kw=pv_leistung(), verguetung_ct=einspeiseverguetung(boerse), speicher=Speicher())
    auswahl = tage[:8] if anlagen else tage[40:300:65]                  # mit Speicher sind die Tage verkettet
    j = jahreskosten(preise, basis, geraete, 37.3, arg, tage=auswahl)
    k = j.kosten
    assert list(k.index) == auswahl and j.grenze_verletzt == 0
    for name in ("netz_fest", "modul3", "fest"):
        if anlagen:                          # der Speicher verschiebt Kosten zwischen den Tagen, deshalb zählt die Summe
            assert k[f"{name}_optimiert"].sum() < k[f"{name}_geplant"].sum()
        else:
            assert (k[f"{name}_optimiert"] <= k[f"{name}_geplant"] + 0.05).all()
    if anlagen:
        return
    t = auswahl[1]
    e = aw.tag_konkret(preise[True], basis, geraete_je_tag(geraete)[t.day_of_year - 1], t, **arg)
    assert k.loc[t, "modul3_optimiert"] == pytest.approx(sum(kosten_dynamisch(e, t, True, fixkosten_ct(True)).values()), abs=0.05)
    if not anlagen:                          # ohne PV und Speicher ist die Ersparnis genau die Summe der Geräte
        assert j.geraete["modul3"].sum(axis=1).to_numpy() == pytest.approx((k["modul3_geplant"] - k["modul3_optimiert"]).to_numpy())


def test_app_jahresansicht(monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    import ansicht_jahr
    alle = ansicht_jahr.rechenbare_tage
    monkeypatch.setattr(ansicht_jahr, "rechenbare_tage", lambda p: alle(p)[::60])
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    app.radio(key="ansicht").set_value("Ganzes Jahr")
    for g in ("Spülmaschine", "E-Auto"):
        app.checkbox(key=f"a_{g}").check()
    app.run()
    assert not app.exception and not app.metric
    app.button(key="jahr_start").click().run()

    def werte():
        assert not app.exception
        return [float(m.value.split()[0].replace(".", "")) for m in app.metric]

    w = werte()
    assert [m.label for m in app.metric] == ["Gesamt", "Dynamischer Stromtarif", "Netzentgelt Modul 3", "Lastverschiebung"]
    assert w[0] == pytest.approx(sum(w[1:]), abs=2) and w[3] > 0
    app.toggle(key="modul3").set_value(False).run()          # ohne neue Rechnung umschaltbar
    assert len(werte()) == 3
    app.toggle(key="pv_an").set_value(True).run()            # andere Einstellung: neu rechnen
    assert not app.exception and not app.metric
    app.button(key="jahr_start").click().run()
    assert len(werte()) == 4 and app.metric[1].label == "PV-Anlage"
def test_speicherwert_handrechnung():
    """Folgetag 40 ct, Tag 1 10 ct: Eine kWh mehr um Mitternacht ersetzt bei 80 % Wirkungsgrad 0,894 kWh Netzstrom."""
    from dene_shift.optimierung import optimiere
    from dene_shift.speicher import Speicher
    opt = optimiere(np.array([10, 10, 40, 40.0]), [], [], np.array([0, 0, 4, 4.0]), None, speicher=Speicher(1, 5, 0.8, netzladen=True), n_plan=4,
                    mitternacht=2)
    assert opt.speicher.ladestand_kwh[2] == pytest.approx(1)                # voll in den teuren Tag
    assert opt.speicherwert_ct[1] == pytest.approx(40 * 0.8 ** 0.5)


def test_speicher_hebt_solarstrom_fuer_den_folgetag_auf():
    app = _app()
    from datetime import date
    for schalter in ("pv_an", "speicher_an"):
        app.toggle(key=schalter).set_value(True)
    app.date_input(key="tag").set_value(date(2026, 2, 10)).run()               # sonnig, die Tage davor waren trüb
    assert not app.exception
    kacheln = {m.label: float(m.value.split()[0].replace(",", ".")) for m in app.metric}
    assert kacheln["Geladen aus PV"] > 4 and "Ladestand um 24 Uhr" not in kacheln
    app.date_input(key="tag").set_value(date(2026, 12, 22)).run(timeout=300)              # ohne Preise für den Folgetag
    assert not app.exception


# ------------------------------------------------------------------ Verkettung der Tage mit Speicher
def _kette(namen, ab=None, **mehr):
    from dene_shift.haushalt import lade_sfh28
    from dene_shift.kette import Kette
    from dene_shift.preise import lade_mitgeliefert
    from dene_shift.pv import einspeiseverguetung, pv_leistung
    from dene_shift.speicher import Speicher
    boerse = lade_mitgeliefert(2026)[0]
    arg = dict(grenze_kw=30, eauto_flexibel=True, eauto_pmin_kw=4.14, pv_kw=pv_leistung(), verguetung_ct=einspeiseverguetung(boerse),
               speicher=Speicher()) | mehr
    geraete = [STANDARD_GERAETE[n] for n in namen]
    k = Kette(endkundenpreis(boerse, Tarif(), True)["brutto"], lade_sfh28()["kw"], lambda t: geraete, arg)
    if ab is not None:                       # Vortage überspringen
        from dene_shift.auswertung import Uebertrag
        k.starts = [Uebertrag((3.0, 3.0))] * pd.Timestamp(ab).day_of_year
    return k


@pytest.mark.parametrize("ab", ["2026-01-01", "2026-03-27", "2026-05-06", "2026-10-23"])      # auch über die Zeitumstellungen
def test_kette_ohne_sprung_und_bilanz(ab):
    k = _kette(["Spülmaschine", "E-Auto"], ab)
    eta = k.optionen["speicher"].eta
    voll, nach_mitternacht = {}, 0.0
    for tag in pd.date_range(ab, periods=5):
        e = k.rechne_tag(tag)
        n = int((e.index.date == tag.date()).sum())
        for o in (False, True):
            p = e.speicher(o)
            if o in voll:
                stand, last = voll[o]
                assert p.ladestand_kwh[0] == pytest.approx(stand, abs=1e-6)                   # 0 Uhr = 24 Uhr am Vortag
                assert e.vortag_kw[o][:n].sum() == pytest.approx(last.sum())                  # Last nach Mitternacht kommt an
            assert np.diff(p.ladestand_kwh) == pytest.approx((eta * p.laden_kw - p.entladen_kw / eta) / 4, abs=1e-5)
            bezug, einspeisung = e.netz_kw(o)
            last = e.basis_kw(o) + sum(e.lastgang_kw(o).values())
            assert last + p.laden_kw + einspeisung == pytest.approx(e.pv(o) + p.entladen_kw + bezug, abs=1e-5)
            voll[o] = p.ladestand_kwh[n], sum(e.lastgang_kw(o).values())[n:]
        nach_mitternacht += voll[True][1].sum()
    assert nach_mitternacht > 0                                                               # sonst prüft der Test nichts


def test_kette_gleicher_ladestand_egal_welcher_tag():
    """Der Ladestand am 08.05. um 0 Uhr ist gleich, ob der 07.05. oder der 08.05. gewählt ist."""
    from dene_shift.auswertung import tag_konkret
    k = _kette(["Spülmaschine"], "2026-05-04")
    t7, t8 = pd.Timestamp("2026-05-07"), pd.Timestamp("2026-05-08")
    start = {t: k.start(t) for t in (t7, t8)}
    e7, e8 = (tag_konkret(k.preis, k.last_kw, k.geraete(t), t, vortag=start[t], **k.optionen) for t in (t7, t8))
    assert e7.speicher(True).ladestand_kwh[96] == pytest.approx(e8.speicher(True).ladestand_kwh[0], abs=1e-6)
    assert e7.speicher(False).ladestand_kwh[96] == pytest.approx(e8.speicher(False).ladestand_kwh[0], abs=1e-6)


def test_startwert_schattenpreis_handrechnung():
    """Leerer Start, danach fester Startwert: eine kWh im Speicher spart 40 ct x eta Netzbezug."""
    from dene_shift.optimierung import optimiere
    from dene_shift.speicher import Speicher
    def rechne(start):
        return optimiere(np.array([40, 40, 40, 40.0]), [], [], np.array([4, 4, 4, 4.0]), None, speicher=Speicher(5, 5, 0.81),
                         n_plan=4, mitternacht=2, start_kwh=start)
    assert rechne(0.0).speicher.entladen_kw.sum() == pytest.approx(0)
    o = rechne(2.0)
    assert o.speicher.ladestand_kwh[0] == pytest.approx(2) and o.speicherwert_ct == pytest.approx((36, 36))


def test_solver_fahrplan_gueltig_26_mai():
    """An diesem Tag lieferte CBC mit Vorverarbeitung einen Fahrplan, der einen leeren Speicher entlädt."""
    k = _kette(["Spülmaschine"], "2026-05-26")
    p = k.rechne_tag(pd.Timestamp("2026-05-26")).speicher(True)
    eta = k.optionen["speicher"].eta
    assert np.diff(p.ladestand_kwh) == pytest.approx((eta * p.laden_kw - p.entladen_kw / eta) / 4, abs=1e-5)


def test_letzter_preistag_mit_startwert():
    """22.12.: Der Folgetag hat keine Preise. Der Ladestand um 24 Uhr behält trotzdem einen Wert."""
    from dene_shift.auswertung import tag_konkret
    from dene_shift.tageskosten import kosten_dynamisch
    t = pd.Timestamp("2026-12-22")
    k = _kette(["Spülmaschine"], t)
    e = tag_konkret(k.preis, k.last_kw, k.geraete(t), t, vortag=k.start(t), **k.optionen)
    assert e.speicherwert_ct[1] > 10
    assert all(np.isfinite(sum(kosten_dynamisch(e, t, o, 0).values())) for o in (False, True))


def test_wetter_nur_24_stunden_bekannt():
    """Der Plan für einen Tag darf nicht vom tatsächlichen Ertrag des Folgetags abhängen."""
    from dene_shift.pv import erwartung_folgetag
    t = pd.Timestamp("2026-05-08")
    plaene = []
    for faktor in (0.0, 1.0):
        k = _kette(["Spülmaschine", "E-Auto"], t)
        pv = k.optionen["pv_kw"].copy()
        pv[pv.index.date > t.date()] *= faktor
        k.optionen["pv_kw"] = pv
        plaene.append(k.rechne_tag(t))
    a, b = plaene
    assert a.speicher_opt.ladestand_kwh == pytest.approx(b.speicher_opt.ladestand_kwh)
    assert all(a.lastgang_kw(True)[n] == pytest.approx(b.lastgang_kw(True)[n]) for n in a.lastgang_kw(True))
    # Erwartung = Durchschnitt der letzten sieben Tage zur selben Uhrzeit, auch am 01.01. und bei Zeitumstellung
    mittag = [pv[pd.Timestamp(f"2026-05-{d:02d} 12:00", tz=pv.index.tz)] for d in range(2, 9)]
    assert a.pv_plan_kw[96 + 48] == pytest.approx(np.mean(mittag))
    for tag, n in (("2026-01-01", 96), ("2026-03-28", 92), ("2026-10-24", 100)):
        assert len(erwartung_folgetag(pv, pd.Timestamp(tag))) == n


def test_ohne_speicher_wird_mit_echtem_ertrag_abgerechnet():
    from dene_shift.auswertung import tag_konkret
    t = pd.Timestamp("2026-05-08")
    k = _kette(["Waschmaschine"], t, speicher=None)
    e = tag_konkret(k.preis, k.last_kw, k.geraete(t), t, **k.optionen)
    echt = k.optionen["pv_kw"][e.index].to_numpy()
    assert e.pv_kw == pytest.approx(echt) and np.abs(e.pv_plan_kw - echt)[96:].max() > 0.5
    assert e.pv_plan_kw[:96] == pytest.approx(echt[:96])


@pytest.mark.parametrize("netzladen", [False, True])
def test_solarstrom_erst_verbrauchen_dann_speichern(netzladen):
    from dene_shift.speicher import Speicher
    from dene_shift.tageskosten import speicher_aus_pv_kw
    k = _kette(["Waschtrockner", "Spülmaschine", "E-Auto"], "2026-05-06", speicher=Speicher(netzladen=netzladen))
    for t in pd.date_range("2026-05-06", periods=5):
        e = k.rechne_tag(t)
        for o in (False, True):
            last = e.basis_kw(o) + sum(e.lastgang_kw(o).values())
            laden, bezug = e.speicher(o).laden_kw, e.netz_kw(o)[0]
            assert (speicher_aus_pv_kw(e, o) <= np.maximum(e.pv(o) - last, 0) + 1e-6).all()
            if not netzladen:                # solange er lädt, ist der Verbrauch ganz durch PV gedeckt
                assert laden[last > e.pv(o) + 1e-4].max(initial=0) < 1e-3 and bezug[laden > 1e-3].max(initial=0) < 1e-3


def test_speicher_laedt_so_viel_wie_moeglich():
    """2 h Sonne mit 6 kW, danach 1 kW Verbrauch. Auch ohne späteren Bedarf wird zuerst voll geladen, dann eingespeist."""
    from dene_shift.optimierung import optimiere
    from dene_shift.speicher import Speicher
    pv, last = np.array([6.0] * 8 + [0.0] * 4), np.array([0.0] * 8 + [1.0] * 4)
    for preis in (30.0, -5.0):                          # auch bei negativem Preis wird erst geladen, dann abgeregelt
        o = optimiere(np.full(12, preis), [], [], last, None, pv_kw=pv, verguetung_ct=np.full(12, 7.7 if preis > 0 else 0.0),
                      speicher=Speicher(4, 5, 1.0), n_plan=12, start_kwh=0.0)
        assert o.speicher.laden_kw[:8] == pytest.approx([5, 5, 5, 1, 0, 0, 0, 0], abs=0.005)


@pytest.mark.parametrize("netzladen", [False, True])
@pytest.mark.parametrize("beginn", ["2026-02-10", "2026-04-24", "2026-06-20"])
def test_speicher_immer_vollladen(beginn, netzladen):
    """Eingespeist oder abgeregelt wird nur, wenn der Speicher mit voller Leistung lädt oder voll ist."""
    from dene_shift.speicher import Speicher
    sp = Speicher(netzladen=netzladen, min_kwh=1, max_kwh=9)
    k = _kette(["Waschtrockner", "Spülmaschine", "E-Auto"], beginn, speicher=sp)
    for t in pd.date_range(beginn, periods=4):
        e = k.rechne_tag(t)
        assert e.status == "Optimal"
        for o in (False, True):
            plan, last = e.speicher(o), e.basis_kw(o) + sum(e.lastgang_kw(o).values())
            rest = e.pv_kw - np.minimum(last, e.pv_kw) - plan.laden_kw      # PV-Strom, der nicht im Haus bleibt
            kann = np.minimum(sp.leistung_kw - plan.laden_kw, (sp.obergrenze_kwh - plan.ladestand_kwh[1:]) * 4)
            assert np.minimum(rest, kann).max() < 1e-2


def test_startregel_pv_vor_speicher():
    """Gerät startet im PV-Überschuss, auch wenn Speicherstrom billiger wäre. Reicht die Sonne nie, zählt nur der Preis."""
    from dene_shift.optimierung import Fenster, optimiere
    from dene_shift.speicher import Speicher
    g = replace(STANDARD_GERAETE["Spülmaschine"], profil_kw=(1.0,))
    def start(pv):
        o = optimiere(np.array([30, 30, 30, 20.0]), [g], [Fenster(0, 4)], np.zeros(4), None, pv_kw=np.array(pv, dtype=float),
                      verguetung_ct=np.full(4, 7.7), speicher=Speicher(), n_plan=4, start_kwh=0.0)
        return int(np.argmax(o.last_kw[g.name]))
    assert start([0, 2, 0, 0]) == 1
    assert start([0, 0, 0.5, 0]) in (2, 3) and start([0, 0, 0, 0]) == 3


@pytest.mark.parametrize("tag", ["2026-04-26", "2026-05-08"])
def test_dimmung_begrenzt_wallbox_und_speicher_zusammen(tag):
    """Wallbox und Speicher dürfen denselben PV-Überschuss nicht doppelt nutzen (am 26.04. waren es 9,2 statt 4,2 kW)."""
    from dene_shift.auswertung import Uebertrag, tag_konkret
    from dene_shift.geraete import eauto
    from dene_shift.netz import dimm_profil
    from dene_shift.speicher import Speicher
    t = pd.Timestamp(tag)
    k = _kette([], speicher=Speicher(netzladen=True))
    idx = k.preis.index[(k.preis.index.date >= t.date()) & (k.preis.index.date <= (t + pd.Timedelta(days=1)).date())]
    deckel = dimm_profil(idx, pd.Timestamp(f"{tag} 12:00", tz=idx.tz), 2, 4.2)
    auto = replace(eauto(200), standard_start="11:00", flex_stunden=5.0)
    e = tag_konkret(k.preis, k.last_kw, [auto], t, vortag=Uebertrag(), steuve_grenze_kw=deckel, **k.optionen)
    assert e.status == "Optimal"
    gedimmt = np.isfinite(deckel)
    ueberschuss = np.maximum(e.pv(True) - e.basis_kw(True), 0)
    steuve = e.lastgang_kw(True)["E-Auto"] + e.speicher_opt.laden_kw - ueberschuss
    assert steuve[gedimmt].max() <= 4.2 + 1e-4
    assert np.minimum(e.speicher_opt.laden_kw, e.netz_kw(True)[0])[gedimmt].max() < 1e-3
    assert np.minimum(e.speicher_opt.laden_kw, e.netz_kw(True)[0])[~gedimmt].max() > 1        # sonst bleibt Netzladen erlaubt


@pytest.mark.parametrize("netzladen", [False, True])
def test_ladegrenzen_werden_eingehalten(netzladen):
    from dene_shift.speicher import Speicher
    k = _kette(["Spülmaschine", "E-Auto"], speicher=Speicher(netzladen=netzladen, min_kwh=1, max_kwh=9))
    tage = [k.rechne_tag(t) for t in pd.date_range("2026-01-01", periods=4)]
    k.starts = k.starts[:1] * pd.Timestamp("2026-06-20").day_of_year
    tage += [k.rechne_tag(t) for t in pd.date_range("2026-06-20", periods=3)]
    for o in (False, True):
        stand = np.concatenate([e.speicher(o).ladestand_kwh for e in tage])
        assert tage[0].speicher(o).ladestand_kwh[0] == pytest.approx(1)                 # 01.01.: untere Grenze
        assert stand.min() == pytest.approx(1, abs=1e-5) and stand.max() == pytest.approx(9, abs=1e-5)


def test_ladegrenzen_ungueltig():
    from dene_shift.speicher import Speicher
    for grenzen in ((9, 1), (-1, 9), (1, 11)):
        with pytest.raises(ValueError):
            Speicher(10, 5, min_kwh=grenzen[0], max_kwh=grenzen[1])


def test_app_ladegrenzen():
    from datetime import date
    app = _app()
    for schalter in ("pv_an", "speicher_an"):
        app.toggle(key=schalter).set_value(True)
    app.date_input(key="tag").set_value(date(2026, 1, 8)).run()
    assert not app.exception and app.slider(key="ladegrenzen_10").value == (0.0, 10.0)
    app.slider(key="ladegrenzen_10").set_value((1.0, 9.0)).run()
    assert not app.exception and any("8,0 kWh nutzbar, 5,0 kW" in c.value for c in app.caption)
    app.number_input(key="speicher_kwh").set_value(5.0).run()              # kleinere Kapazität: Grenzen wieder voll
    assert not app.exception and app.slider(key="ladegrenzen_5").value == (0.0, 5.0)


# ------------------------------------------------------------------ Wärmepumpe
def _wp_kette(namen=(), beginn=None, **mehr):
    from dene_shift.waermepumpe import Waermepumpe
    k = _kette(list(namen), **({"waermepumpe": Waermepumpe()} | mehr))
    k.beginn = beginn
    return k


def test_wp_pruefwert_aus_dem_logbuch():
    """Logbuch, Abschnitt 7: 0 °C außen, 20,5 °C innen ohne Sonne: COP 3,84, 5,10 kW Wärme, 1,33 kW Strom."""
    from dene_shift.waermepumpe import P, raum_danach, umgebung
    u = umgebung(pd.date_range("2026-01-15", periods=2, freq="15min", tz="Europe/Berlin"), np.array([0.0, -11.0]), np.zeros(2))
    assert u.cop[0] == pytest.approx(3.84, abs=0.01) and u.cop[1] == pytest.approx(2.42, abs=0.01)
    waerme = P["ua_kw_k"] * 20.5 - P["innere_gewinne_kw"]
    assert waerme == pytest.approx(5.10, abs=0.01) and waerme / u.cop[0] == pytest.approx(1.33, abs=0.01)
    assert raum_danach(20.5, waerme, u, 0) == pytest.approx(20.5)


def test_wp_jahresverbrauch_wie_im_logbuch():
    """Thermostat 20,5 °C mit Wetter 2026: Logbuch nennt rund 16.700 kWh Wärme und 4.800 kWh Strom. Warmwasser 6,04 kWh je Tag."""
    from dene_shift.waermepumpe import WETTER, thermostat, umgebung
    w = WETTER.dropna()
    u = umgebung(w.index, w["aussen_c"].to_numpy(), w["strahlung"].to_numpy())
    b = thermostat(u, 20.5)
    assert b.strom_kw.sum() / 4 == pytest.approx(4800, rel=0.05)
    assert u.zapfung_kw[:96].sum() / 4 == pytest.approx(6.04, abs=0.01)
    assert b.raum_c.min() > 20 and b.wasser_kwh.min() >= 0


def test_wp_thermostat_heizt_im_sommer_nicht():
    """Früher heizte das Thermostat nach dem Warmwasser wegen der Mindestlaufzeit kurz weiter, auch bei 28 °C im Haus."""
    from dene_shift.waermepumpe import P, WETTER, thermostat, umgebung
    w = WETTER.dropna()
    u = umgebung(w.index, w["aussen_c"].to_numpy(), w["strahlung"].to_numpy())
    for soll in (19.0, 20.5):
        b = thermostat(u, soll)
        heizen = np.diff(b.raum_c) * P["speicherfaehigkeit_kwh_k"] * 4 - u.gewinne_kw + P["ua_kw_k"] * (b.raum_c[:-1] - u.aussen_c)
        assert heizen[b.raum_c[:-1] > soll + 0.5].max() < 1e-6
        assert _laufzeiten(b.an).min() >= 2 and b.wasser_kwh.min() > 0
        wasser = np.diff(b.wasser_kwh) * 4 + u.zapfung_kw
        assert b.ww_kw == pytest.approx(wasser / u.cop_ww, abs=1e-6)


def _laufzeiten(an):
    wechsel = np.flatnonzero(np.diff(an))
    return np.diff(wechsel)


@pytest.mark.parametrize("beginn, namen, speicher", [("2026-01-10", (), None), ("2026-03-27", ("Spülmaschine", "E-Auto"), "ja"),
                                                      ("2026-06-20", ("E-Auto",), "ja")])
def test_wp_bilanz_grenzen_und_uebergang(beginn, namen, speicher):
    from dene_shift.speicher import Speicher
    from dene_shift.waermepumpe import P, vorhersage
    k = _wp_kette(namen, pd.Timestamp(beginn), speicher=Speicher() if speicher else None)
    an, vortag = {False: [], True: []}, {}
    for tag in pd.date_range(beginn, periods=4):
        e = k.rechne_tag(tag)
        n = int((e.index.date == tag.date()).sum())
        u = vorhersage(tag, e.index)
        assert e.status == "Optimal"
        for o in (False, True):
            b = e.wp(o)
            waerme = np.diff(b.raum_c) * P["speicherfaehigkeit_kwh_k"] * 4 - u.gewinne_kw + P["ua_kw_k"] * (b.raum_c[:-1] - u.aussen_c)
            wasser = np.diff(b.wasser_kwh) * 4 + u.zapfung_kw
            # Strom unabhängig aus der Wärme zurückgerechnet
            assert (waerme - b.stab_kw)[:n].min() > -1e-3 and wasser[:n].min() > -1e-3
            strom = (waerme - b.stab_kw) / u.cop + wasser / u.cop_ww + b.stab_kw
            # (0,04 kW Spielraum: Ist der Warmwasserspeicher leer, darf der kleine Bereitschaftsverlust kurz ungedeckt bleiben)
            assert b.strom_kw[:n] == pytest.approx(strom[:n], abs=0.04) and np.abs(b.strom_kw - strom)[:n].sum() / 4 < 0.05
            assert np.minimum(waerme, wasser)[:n].max() < 0.1                                      # nie beides zugleich
            assert (b.strom_kw - b.stab_kw).max() <= P["leistung_max_kw"] + 1e-6 and b.stab_kw.max() <= P["heizstab_kw"] + 1e-6
            lauf = b.an[:n] > 0.5
            assert ((waerme - b.stab_kw + wasser)[:n][lauf] >= u.q_min[:n][lauf] - 1e-3).all()
            if vortag:
                assert (b.raum_c[0], b.wasser_kwh[0]) == pytest.approx(vortag[o], abs=1e-6)
            an[o].append(np.round(b.an[:n]))
            # Bilanz am Hausanschluss
            bezug, einspeisung = e.netz_kw(o)
            last = e.grundlast_kw + b.strom_kw + sum(e.lastgang_kw(o).values(), np.zeros(len(e.index))) + (0 if e.vortag_kw is None else e.vortag_kw[o])
            sp = e.speicher(o)
            netto = 0 if sp is None else sp.laden_kw - sp.entladen_kw
            assert (bezug - einspeisung)[:n] == pytest.approx((last + netto - e.pv(o))[:n], abs=1e-6)
        vortag = {o: (e.wp(o).raum_c[n], e.wp(o).wasser_kwh[n]) for o in (False, True)}
        b = e.wp_opt
        assert b.raum_c[:n + 1].min() >= 19 - 0.05
        heizt = np.diff(b.raum_c)[:n] * P["speicherfaehigkeit_kwh_k"] * 4 - u.gewinne_kw[:n] + P["ua_kw_k"] * (b.raum_c[:n] - u.aussen_c[:n]) > 0.01
        assert b.raum_c[1:n + 1][heizt].max(initial=0) <= 22 + 1e-3                                # über 22 °C wird nicht geheizt
    for o in (False, True):
        assert _laufzeiten(np.concatenate(an[o])).min(initial=99) >= 2                                       # 30 min, auch über Mitternacht


def test_wp_heizt_im_billigen_fenster_vor():
    from dene_shift.auswertung import Uebertrag, tag_konkret
    k = _wp_kette(speicher=None, pv_kw=None, verguetung_ct=None)
    tag = pd.Timestamp("2026-01-12")
    preis = pd.Series(40.0, index=k.preis.index)
    preis[(preis.index.hour >= 2) & (preis.index.hour < 5)] = 10.0
    e = tag_konkret(preis, k.last_kw, [], tag, vortag=Uebertrag(), **k.optionen)
    billig = (preis[e.index] < 20).to_numpy()[:96]
    assert e.wp_opt.strom_kw[:96][billig].sum() > 2 * e.wp_ref.strom_kw[:96][billig].sum()
    assert e.wp_opt.raum_c[20] > e.wp_opt.raum_c[8] + 0.5                                          # 05:00 wärmer als 02:00 Uhr


def test_wp_mit_speicher_heizt_im_sommer_nicht():
    """Mit PV und Speicher fand der Solver in 5 s nur schlechte Fahrpläne: Am 02.08. heizte er bei 25 °C im Haus mit 23 kWh Heizstab."""
    from dene_shift.speicher import Speicher
    k = _wp_kette(("Waschtrockner", "Spülmaschine", "E-Auto"), pd.Timestamp("2026-08-01"), speicher=Speicher())
    for tag in pd.date_range("2026-08-01", periods=5):
        b = k.rechne_tag(tag).wp_opt
        assert b.stab_kw[:96].sum() / 4 < 0.01 and (b.strom_kw - b.ww_kw)[:96].sum() / 4 < 0.01


def test_wp_kennt_das_wetter_von_morgen_nicht(monkeypatch):
    from dene_shift import waermepumpe as wp
    tag = pd.Timestamp("2026-03-10")
    index = wp.WETTER.index[(wp.WETTER.index.date >= tag.date()) & (wp.WETTER.index.date <= (tag + pd.Timedelta(days=1)).date())]
    vorher = wp.vorhersage(tag, index)
    anders = wp.WETTER.copy()
    anders.loc[anders.index.date > tag.date()] += 15
    monkeypatch.setattr(wp, "WETTER", anders)
    nachher = wp.vorhersage(tag, index)
    assert vorher.cop == pytest.approx(nachher.cop) and vorher.gewinne_kw == pytest.approx(nachher.gewinne_kw)
    assert vorher.aussen_c[96:] == pytest.approx(vorher.aussen_c[:96])
    for t, n in (("2026-03-28", 92), ("2026-03-29", 96), ("2026-10-24", 100), ("2026-12-23", 96)):      # Zeitumstellung
        t = pd.Timestamp(t)
        i = anders.index[(anders.index.date >= t.date()) & (anders.index.date <= (t + pd.Timedelta(days=1)).date())]
        u = wp.vorhersage(t, i)
        assert len(u.cop) == len(i) and np.isfinite(u.aussen_c).all() and np.isfinite(u.gewinne_kw).all()


def test_wp_dimmung_mit_wallbox():
    """§ 14a: Wallbox und Wärmepumpe (12 kW mit Heizstab) dürfen zusammen 0,4 x 12 + 0,8 x 4,2 = 8,16 kW aus dem Netz ziehen."""
    from dene_shift.auswertung import Uebertrag, tag_konkret
    from dene_shift.netz import dimm_profil, mindestleistung_ems
    from dene_shift.waermepumpe import ANSCHLUSS_KW
    grenze = mindestleistung_ems(2, p_wp_kw=ANSCHLUSS_KW)
    assert grenze == pytest.approx(8.16) and mindestleistung_ems(1, p_wp_kw=ANSCHLUSS_KW) == pytest.approx(4.8)
    k, t = _wp_kette(), pd.Timestamp("2026-01-06")
    idx = k.preis.index[(k.preis.index.date >= t.date()) & (k.preis.index.date <= (t + pd.Timedelta(days=1)).date())]
    deckel = dimm_profil(idx, pd.Timestamp("2026-01-06 18:00", tz=idx.tz), 2, grenze)
    e = tag_konkret(k.preis, k.last_kw, [STANDARD_GERAETE["E-Auto"]], t, vortag=Uebertrag(), steuve_grenze_kw=deckel, **k.optionen)
    for o in (False, True):
        steuve = e.lastgang_kw(o)["E-Auto"] + e.wp(o).strom_kw
        assert steuve[np.isfinite(deckel)].max() <= grenze + 1e-4


def test_wp_ohne_preise_fuer_den_folgetag():
    """22.12.: Geplant wird nur bis 24 Uhr. Früher heizte der Heizstab an diesem Tag unnötig vor."""
    from dene_shift.auswertung import Uebertrag, tag_konkret
    k, t = _wp_kette(), pd.Timestamp("2026-12-22")
    e = tag_konkret(k.preis, k.last_kw, [], t, vortag=Uebertrag(), **k.optionen)
    assert e.wp_opt.strom_kw[:96].sum() < 1.1 * e.wp_ref.strom_kw[:96].sum() and e.wp_opt.strom_kw[96:].max() == 0
    assert e.wp_opt.raum_c[96] >= 20.5 - 1e-3


def test_wp_vorlauf():
    from dene_shift.kette import vorlauf_beginn
    for tag in pd.date_range("2026-01-01", "2026-12-22"):
        abstand = (tag - vorlauf_beginn(tag)).days
        assert 7 <= abstand <= 13 or vorlauf_beginn(tag) == pd.Timestamp("2026-01-01")


def test_wp_jahr_trennt_kuehlere_raeume():
    from dene_shift.haushalt import lade_sfh28
    from dene_shift.jahr import jahreskosten
    from dene_shift.preise import lade_mitgeliefert
    from dene_shift.waermepumpe import Waermepumpe
    boerse, tage = lade_mitgeliefert(2026)[0], list(pd.date_range("2026-01-28", "2026-02-03"))
    preise = {m: endkundenpreis(boerse, Tarif(), m)["brutto"] for m in (False, True)}
    k = jahreskosten(preise, lade_sfh28()["kw"], [], 37.3, dict(grenze_kw=30, waermepumpe=Waermepumpe()), tage).kosten.sum()
    for art in ("fest", "netz_fest", "modul3"):
        assert k[f"{art}_optimiert"] < k[f"{art}_kalt"] * 1.03 and k[f"{art}_kalt"] < k[f"{art}_geplant"]
    assert k["fest_ohne_anlage"] == pytest.approx(k["fest_geplant"], rel=1e-6)                     # ohne PV dasselbe


def test_app_mit_waermepumpe():
    from datetime import date
    app = _app()
    app.date_input(key="tag").set_value(date(2026, 1, 5))
    app.toggle(key="wp_an").set_value(True).run(timeout=200)
    assert not app.exception and not app.error
    assert [m.label for m in app.metric[:4]] == ["Festpreis, wie geplant", "Festpreis, optimiert", "Dynamisch, wie geplant", "Dynamisch, optimiert"]
    kacheln = {m.label: float(m.value.split()[0].replace(",", ".")) for m in app.metric}
    assert kacheln["Dynamisch, optimiert"] < kacheln["Dynamisch, wie geplant"] and 19 <= kacheln["Ø Raumtemperatur"] <= 22
    app.slider(key="wp_band").set_value((20.0, 20.0)).run(timeout=200)                             # Band der Breite 0
    assert not app.exception
    app.toggle(key="pv_an").set_value(True)
    app.toggle(key="speicher_an").set_value(True)
    app.checkbox(key="dimm_an").set_value(True).run(timeout=200)
    assert not app.exception and any("Wärmepumpe ab 18:00 Uhr für 2 h auf 4,8 kW" in i.value for i in app.info)


def test_app_einspeiseverguetung_einstellbar():
    """Mehr Vergütung senkt die Kosten um Einspeisung x Aufschlag, auch mit Speicher (keine alten Ketten im Zwischenspeicher)."""
    from datetime import date
    from dene_shift.pv import einspeiseverguetung
    assert list(einspeiseverguetung(pd.Series([-0.01, 0.0]), 12.0)) == [0, 12.0]
    def zahl(m): return float(m.value.split()[0].replace(",", "."))
    app = _app_mit_geraeten()
    app.date_input(key="tag").set_value(date(2026, 1, 20))
    app.toggle(key="pv_an").set_value(True)
    app.toggle(key="speicher_an").set_value(True).run()
    werte = []
    for satz in (0.0, 7.7, 20.0):
        app.number_input(key="verguetung").set_value(satz).run()
        assert not app.exception and not app.error
        werte.append([zahl(m) for m in app.metric[:5]])
    assert werte[0][0] == werte[1][0] == werte[2][0]                 # ohne PV ohne Wirkung
    for i in (2, 4):                                                   # optimiert: Festpreis und dynamisch
        assert werte[0][i] >= werte[1][i] - 0.02 and werte[1][i] >= werte[2][i] - 0.02
    assert app.metric[0].label == "Festpreis ohne PV und Speicher"
    assert len([k for k in app.session_state["ketten"]]) >= 6         # je Satz und Tarif eine eigene Kette
