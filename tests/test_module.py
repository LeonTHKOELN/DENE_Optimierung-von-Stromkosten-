import numpy as np
import pandas as pd
import pytest

from dene_shift import auswertung as aw
from dene_shift.geraete import STANDARD_GERAETE, Geraet, bester_start, kosten_je_start, zeit_zu_slot
from dene_shift.preise import demo_preise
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
    t = Tarif(lieferant_aufschlag=2.0)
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


def test_geraet_anpassen_erhaelt_energie():
    g = STANDARD_GERAETE["Spülmaschine"].angepasst(dauer_h=3.5)
    assert g.dauer_slots == 14 and g.energie_kwh == pytest.approx(STANDARD_GERAETE["Spülmaschine"].energie_kwh)
    assert g.angepasst(energie_kwh=1.5).energie_kwh == pytest.approx(1.5)


def test_zeit_zu_slot_dst():
    idx = pd.date_range("2025-03-30", periods=96 * 2, freq="15min", tz="Europe/Berlin")
    s = zeit_zu_slot(idx, pd.Timestamp("2025-03-30"), "04:00")
    assert idx[s].hour == 4 and s == 12                    # 4 h Ortszeit = 3 h Realzeit


def test_jahresauswertung_ersparnis_nie_negativ():
    preis = endkundenpreis(demo_preise(JAHR), Tarif(), modul3=True)["brutto"]
    slp = jahresprofil(JAHR, 3000)
    g = STANDARD_GERAETE["Spülmaschine"]
    df = aw.jahr_je_tag(preis, g, slp["tagtyp"], slp["jahreszeit"])
    assert len(df) >= 364 and (df["ersparnis_ct"] >= -1e-9).all()
    df_real = aw.jahr_je_tag(preis, g, slp["tagtyp"], slp["jahreszeit"], day_ahead_realistisch=True)
    assert df_real["ersparnis_ct"].mean() <= df["ersparnis_ct"].mean() + 1e-9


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
    assert G["Wäschetrockner"].energie_kwh == pytest.approx(1.46, abs=0.01)
    assert G["Waschtrockner"].energie_kwh == pytest.approx(1.94, abs=0.01)
    assert G["Spülmaschine"].energie_kwh == pytest.approx(0.88, abs=0.01)
    assert G["Waschtrockner"].dauer_slots == 12
