"""Home Assistant: „jetzt starten oder warten?“ mit nachgebauten Preisen und Wetterdaten."""
import sys
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "home_assistant"))

from dene_ha import __main__ as start  # noqa: E402
from dene_ha import live, modell, plan  # noqa: E402
from dene_shift.geraete import STANDARD_GERAETE, bester_start, eauto  # noqa: E402


def _unix(*z):
    return int(datetime(*z, tzinfo=live.ZONE).timestamp())


def _quellen(monkeypatch, bis, preis=lambda z: 10.0, gti=lambda z: 0.0):
    ts = range(_unix(2026, 12, 31), bis, 900)
    monkeypatch.setattr(live, "boersenpreis", lambda *_: {t: preis(plan.lokal(t)) for t in ts})
    monkeypatch.setattr(live, "einstrahlung", lambda *_: {t: gti(plan.lokal(t)) for t in ts})
    monkeypatch.setattr(live, "aussentemperatur", lambda *_: {t: 2.0 + 3 * ((plan.lokal(t).hour - 2) % 24) / 24 for t in ts})


def _je_name(a):
    return {v["name"]: v for v in a["verbraucher"]}


JETZT, MORGEN_24 = _unix(2026, 12, 31, 15, 50), _unix(2027, 1, 2)


def test_beste_zeit_liegt_in_den_guenstigen_stunden(monkeypatch, tmp_path):
    _quellen(monkeypatch, MORGEN_24, lambda z: 2.0 if 3 <= z.hour < 6 else 15.0)
    a = start.ausgabe([], JETZT, tmp_path)
    v = _je_name(a)["E-Auto"]
    assert a["stand"] == "OK" and a["bekannt_bis"] == "Fr 24:00" and a["zeit"][0] == _unix(2026, 12, 31, 15, 45)
    assert _unix(2027, 1, 1, 3) <= v["start"] and v["ende"] <= _unix(2027, 1, 1, 6) and not v["jetzt"]
    assert v["ersparnis_eur"] == pytest.approx(v["jetzt_eur"] - v["beste_eur"], abs=0.001) and v["ersparnis_eur"] > 0.5


def test_fertig_bis_wird_eingehalten(monkeypatch, tmp_path):
    _quellen(monkeypatch, MORGEN_24, lambda z: 2.0 if 3 <= z.hour < 6 else 15.0)
    v = _je_name(start.ausgabe(["eauto=23:00:00", "eauto_tag=Heute"], JETZT, tmp_path))["E-Auto"]
    assert v["ende"] <= _unix(2026, 12, 31, 23) and v["fertig_bis"] == "Do 23:00"
    v = _je_name(start.ausgabe(["eauto=16:00:00", "eauto_tag=Heute"], JETZT, tmp_path))["E-Auto"]
    assert "zeit" not in v and "heute 16:00 Uhr nicht mehr" in v["hinweis"]
    v = _je_name(start.ausgabe(["eauto=16:00:00", "eauto_tag=Morgen"], JETZT, tmp_path))["E-Auto"]
    assert v["fertig_bis"] == "Fr 16:00"


def test_gleicher_preis_heisst_jetzt(monkeypatch, tmp_path):
    monkeypatch.setattr(modell, "strompreis", lambda ts, *_: pd.Series(30.0, index=ts).to_numpy())
    _quellen(monkeypatch, MORGEN_24)
    assert all(v["jetzt"] and v["ersparnis_eur"] == 0 for v in start.ausgabe([], JETZT, tmp_path)["verbraucher"])


def test_vor_13_uhr_nur_bekannte_preise(monkeypatch, tmp_path):
    _quellen(monkeypatch, _unix(2027, 1, 1), lambda z: 5.0 if z.hour == 23 else 12.0)
    a = start.ausgabe([], _unix(2026, 12, 31, 10), tmp_path)
    v = _je_name(a)["E-Auto"]
    assert a["bekannt_bis"] == "Do 24:00" and v["ende"] <= _unix(2027, 1, 1) and v["hinweis"]
    spaet = _je_name(start.ausgabe([], _unix(2026, 12, 31, 23, 30), tmp_path))
    assert "zeit" not in spaet["Waschtrockner"] and spaet["Waschtrockner"]["hinweis"]


def test_ohne_pv_gleich_der_enumeration_im_modell():
    ts = list(range(_unix(2026, 12, 31, 16), MORGEN_24, 900))
    boerse = [10 + 5 * ((i * 7) % 13) / 13 for i in range(len(ts))]
    preis, ende = modell.strompreis(ts, boerse), (1, time(7, 0))
    a = _je_name(plan.vergleiche(modell.grundlage(ts, boerse, None), 31, {"E-Auto": ende, "Spülmaschine": ende}))
    v, m = a["Spülmaschine"], bester_start(preis, STANDARD_GERAETE["Spülmaschine"], 0, 60)      # 16 Uhr bis 7 Uhr = 60 Viertelstunden
    assert v["start"] == ts[m.start_opt]
    assert (v["jetzt_eur"], v["beste_eur"]) == (round(m.kosten_ref_ct / 100, 2), round(m.kosten_opt_ct / 100, 2))
    v, m = a["E-Auto"], bester_start(preis, eauto(31), 0, 60)          # aufgeteilt: billigste Viertelstunden, nie teurer als am Stück
    billig = sorted(preis[:60])[:3]
    assert v["beste_eur"] == round((11 * (billig[0] + billig[1]) + (31 * 0.181 - 5.5) * 4 * billig[2]) / 4 / 100, 2)
    assert v["jetzt_eur"] == round(m.kosten_ref_ct / 100, 2) and v["beste_eur"] <= round(m.kosten_opt_ct / 100, 2)
    an = [(v["start"] - ts[0]) // 900 + i for i, kw in enumerate(v["kw"]) if kw > 0]
    aus_text = [(v["start"] - ts[0]) // 900 + int(x) + i for x, d in (b.split("+") for b in v["bloecke"].split(",")) for i in range(int(d))]
    assert an == aus_text and len(an) == 3 and sum(v["kw"]) / 4 == pytest.approx(31 * 0.181, abs=0.01)


def test_eauto_aufgeteilt_wie_im_modell(monkeypatch):
    """Gleiche Kosten wie die Optimierung der Streamlit-App, mit und ohne Solarstrom. Schrittweite: höchstens 0,5 ct Abstand."""
    pytest.importorskip("highspy")
    import random
    import numpy as np
    from dene_ha import loeser
    from dene_shift.optimierung import Fenster, optimiere
    monkeypatch.setattr(loeser.pulp, "PULP_CBC_CMD", loeser._highs)
    zufall = random.Random(3)
    for i in range(30):
        g, n = eauto(zufall.choice([5, 31, 60, 200])), zufall.randint(30, 110)
        preis = [zufall.uniform(-6 if i % 3 == 0 else 8, 32) for _ in range(n)]
        sonne = [max(0.0, zufall.choice([0, 3, 6, 12]) * (1 - abs(t % 96 - 40) / 15)) for t in range(n)]
        kw = plan.lade_geteilt(g.energie_kwh, n, preis, [7.7] * n, sonne, 4.14, 11.0)
        assert sum(kw) / 4 == pytest.approx(g.energie_kwh) and max(kw) <= 11 + 1e-9 and sum(1e-9 < x < 4.139 for x in kw) <= 1
        m = optimiere(np.array(preis), [g], [Fenster(0, n)], np.zeros(n), eauto_flexibel=True, eauto_pmin_kw=4.14,
                      pv_kw=np.array(sonne), verguetung_ct=np.full(n, 7.7)).last_kw["E-Auto"]
        assert abs(plan.kosten_ct(kw, preis, [7.7] * n, sonne)[0] - plan.kosten_ct(list(m), preis, [7.7] * n, sonne)[0]) < 0.5


def test_solarstrom_kostet_nur_die_verguetung(monkeypatch, tmp_path):
    _quellen(monkeypatch, MORGEN_24, gti=lambda z: 900.0 if 10 <= z.hour < 15 else 0.0)
    v = _je_name(start.ausgabe([], JETZT, tmp_path))["Spülmaschine"]
    assert plan.lokal(v["ende"]).hour <= 7                      # Frist 7 Uhr: keine Sonne erreichbar
    v = _je_name(start.ausgabe(["spuelmaschine=18:00"], _unix(2026, 12, 31, 18), tmp_path))["Spülmaschine"]
    assert 10 <= plan.lokal(v["start"]).hour < 15 and v["beste_eur"] == pytest.approx(0.88 * 0.077, abs=0.011)


def test_ohne_wetter_und_einstellungen(monkeypatch, tmp_path):
    _quellen(monkeypatch, MORGEN_24)
    monkeypatch.setattr(live, "einstrahlung", lambda *_: (_ for _ in ()).throw(OSError("weg")))
    a = start.ausgabe(["km=unknown"], JETZT, tmp_path)
    assert a["stand"] == "OK" and "ohne PV" in a["hinweis"]
    assert start.einstellungen(["km=50.0", "pv=off", "eauto=06:30:00"])[:2] == (50.0, False)


def test_stoerung_nutzt_letzten_stand(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "_json", lambda *_: {"unix_seconds": [0], "price": [100.0]})
    assert live.boersenpreis(date(2026, 12, 31), tmp_path) == {0: 10.0}
    monkeypatch.setattr(live, "CACHE_S", -1)
    monkeypatch.setattr(live, "_json", lambda *_: (_ for _ in ()).throw(OSError("weg")))
    assert live.boersenpreis(date(2026, 12, 31), tmp_path) == {0: 10.0}
    with pytest.raises(OSError):
        live.boersenpreis(date(2027, 1, 1), tmp_path)


def test_energy_charts_gestoert(monkeypatch, tmp_path):
    """504: zweiter Versuch, dann die gestern geholten Preise, sonst eine klare Meldung."""
    from urllib.error import HTTPError
    tag, n = date(2026, 12, 31), []
    monkeypatch.setattr(live, "PAUSE_S", 0)
    monkeypatch.setattr(live.time, "time", lambda: float(JETZT))
    def gestoert(*_):
        n.append(1)
        raise HTTPError("x", 504, "Gateway Time-out", None, None)
    monkeypatch.setattr(live, "_json", gestoert)
    a = start.ausgabe([], JETZT, tmp_path)
    assert a["stand"] == "Energy-Charts antwortet nicht" and "504" in a["hinweis"] and len(n) == 2
    gut = {"unix_seconds": list(range(_unix(2026, 12, 30), _unix(2027, 1, 1), 900)), "price": [50.0] * 192}
    monkeypatch.setattr(live, "_json", lambda *_: gut)
    assert live.boersenpreis(date(2026, 12, 30), tmp_path)[JETZT // 900 * 900] == 5.0
    monkeypatch.setattr(live, "_json", gestoert)
    assert live.boersenpreis(tag, tmp_path)[JETZT // 900 * 900] == 5.0          # Abruf von gestern gilt noch
    with pytest.raises(OSError):
        live.boersenpreis(date(2027, 1, 1), tmp_path)


def test_stromsteuer_2027():
    alt, neu = (modell.strompreis([_unix(j, 1, 5, 12, 0)], [10.0])[0] for j in (2026, 2027))
    assert alt - neu == pytest.approx(1.95 * 1.19)


def test_verbraucher_abwaehlen(monkeypatch, tmp_path):
    _quellen(monkeypatch, MORGEN_24)
    assert list(_je_name(start.ausgabe(["aus=eauto,spuelmaschine,"], JETZT, tmp_path))) == ["Waschtrockner"]
    a = start.ausgabe(["aus=eauto,waschtrockner,spuelmaschine,"], JETZT, tmp_path)
    assert a["stand"] == "OK" and a["verbraucher"] == [] and a["preis"]


def test_sonne_und_ertrag(monkeypatch, tmp_path):
    _quellen(monkeypatch, MORGEN_24, gti=lambda z: 500.0 if 10 <= z.hour < 14 else 0.0)
    s = start.ausgabe(["pv=off"], JETZT, tmp_path)["sonne"]          # Diagramm auch ohne PV in der Rechnung
    assert s["zeit"][0] == _unix(2026, 12, 31, 15, 45) and s["zeit"][-1] == MORGEN_24 - 900 and max(s["w_m2"]) == 500
    assert s["ertrag_kwh"] == {"heute": pytest.approx(7.2 * 0.5 * 0.84 * 4, abs=0.06), "morgen": pytest.approx(12.1, abs=0.06)}


def test_schalter_variables_netzentgelt(monkeypatch, tmp_path):
    _quellen(monkeypatch, MORGEN_24)                                  # Börsenpreis überall gleich
    an, aus = (start.ausgabe([f"modul3={x}"], JETZT, tmp_path) for x in ("on", "off"))
    unterschied = {plan.lokal(t).strftime("%H:%M"): a - b for t, a, b in zip(an["zeit"], an["preis"], aus["preis"])}
    assert unterschied["12:00"] == 0
    assert unterschied["18:00"] == pytest.approx((6.64 - 3.78) * 1.19, abs=0.011)      # Hochtarif
    assert unterschied["02:00"] == pytest.approx((1.13 - 3.78) * 1.19, abs=0.011)      # Niedertarif


def test_eauto_profil_wie_im_modell():
    for km in (5, 31, 46, 100, 250):
        g = eauto(km)
        assert plan.eauto_profil(km, 11.0, 18.1) == pytest.approx(list(g.profil_kw))


def test_neue_einstellung_ohne_modell(monkeypatch, tmp_path):
    """Innerhalb einer Viertelstunde wird das Modell nur einmal geladen."""
    _quellen(monkeypatch, MORGEN_24)
    start.ausgabe([], JETZT, tmp_path)
    monkeypatch.setattr(modell, "grundlage", lambda *_: pytest.fail("Modell unnötig geladen"))
    assert _je_name(start.ausgabe(["km=100"], JETZT + 60, tmp_path))["E-Auto"]["kwh"] == 18.1


def test_solaranteil(monkeypatch, tmp_path):
    _quellen(monkeypatch, MORGEN_24, gti=lambda z: 900.0 if 10 <= z.hour < 15 else 0.0)
    a = _je_name(start.ausgabe(["spuelmaschine=18:00"], JETZT, tmp_path))["Spülmaschine"]
    assert a["solar_kwh"] == a["kwh"] == 0.9
    assert _je_name(start.ausgabe(["spuelmaschine=18:00", "pv=off"], JETZT, tmp_path))["Spülmaschine"]["solar_kwh"] == 0


def test_pv_regel_wie_in_der_app(monkeypatch, tmp_path):
    """Reicht der Überschuss für das ganze Programm, gewinnt die Sonne auch gegen eine sehr billige Nacht."""
    preis = lambda z: -8.0 if z.hour < 5 else 15.0                    # Nachtstrom billiger als die Vergütung
    _quellen(monkeypatch, MORGEN_24, preis, lambda z: 900.0 if 9 <= z.hour < 15 else 0.0)
    v = _je_name(start.ausgabe(["spuelmaschine=18:00"], JETZT, tmp_path))["Spülmaschine"]
    assert v["pv_reicht"] and 9 <= plan.lokal(v["start"]).hour < 15
    _quellen(monkeypatch, MORGEN_24, preis, lambda z: 100.0 if 9 <= z.hour < 15 else 0.0)
    v = _je_name(start.ausgabe(["spuelmaschine=18:00"], JETZT, tmp_path / "wenig"))["Spülmaschine"]
    assert not v["pv_reicht"] and plan.lokal(v["start"]).hour < 5 and v["pv_max_kw"] < v["bedarf_kw"]


def test_grundlast_h25_und_deckung(monkeypatch, tmp_path):
    """Heute gilt H25 für Dezember, ab Mitternacht für Januar (Neujahr = Feiertag). Die Anteile ergeben die Grundlast."""
    _quellen(monkeypatch, MORGEN_24, gti=lambda z: 500.0 if 10 <= z.hour < 14 else 0.0)
    a = start.ausgabe(["aus=eauto,waschtrockner,spuelmaschine"], JETZT, tmp_path)
    d, i = a["deckung"], a["zeit"].index(_unix(2027, 1, 1, 12))
    januar = modell.slp.jahresprofil(2027, modell.haushalt.VERBRAUCH_KWH)
    mittag = januar.loc["2027-01-01 12:00:00+01:00"]
    assert mittag["tagtyp"] == "FT" and d["solar"][i] == pytest.approx(mittag["kw"], abs=0.001) and d["netz"][i] == 0
    m = d["kwh"]["morgen"]
    assert m["last"] == pytest.approx(januar.loc["2027-01-01", "kwh"].sum(), abs=0.06)
    assert m["solar"] + m["speicher"] + m["netz"] == pytest.approx(m["last"], abs=0.16) and m["speicher"] == 0 < m["solar"]
    assert start.ausgabe(["pv=off"], JETZT, tmp_path)["deckung"]["kwh"]["morgen"]["solar"] == 0


SPEICHER = ["speicher=on", "eauto=18:00", "spuelmaschine=18:00"]


@pytest.mark.parametrize("netz", ["off", "on"])
def test_speicher_plan(monkeypatch, tmp_path, netz):
    pytest.importorskip("highspy")
    _quellen(monkeypatch, MORGEN_24, lambda z: 1.0 if z.hour < 5 else 20.0 if z.hour >= 17 else 10.0,
             lambda z: 700.0 if 9 <= z.hour < 14 and netz == "off" else 0.0)      # Netzladen an einem trüben Tag
    a = start.ausgabe([*SPEICHER, f"netzladen={netz}"], JETZT, tmp_path)
    s = a["speicher"]
    assert a["stand"] == "OK" and a["hinweis"] == "" and s["ersparnis_eur"] > 0
    assert len(s["stand"]) == len(a["zeit"]) and min(s["stand"]) >= -0.001 and max(s["stand"]) <= 10.001
    abends, nachts = (next(x for t, x in zip(a["zeit"], s["stand"]) if plan.lokal(t).hour == h) for h in (23, 5))
    assert nachts > abends + 1 if netz == "on" else nachts <= abends  # nur mit Netzladen nachts gefüllt
    # Ladestand folgt aus Laden und Entladen, Speicherstrom deckt höchstens die Grundlast
    eta = 0.9 ** 0.5
    for i in range(len(s["stand"]) - 1):
        laden = s["laedt_pv"][i] + s["laedt_netz"][i]
        assert s["stand"][i + 1] - s["stand"][i] == pytest.approx((eta * laden - s["entlaedt"][i] / eta) / 4, abs=0.02)
        assert min(s["laedt_pv"][i], s["laedt_netz"][i]) >= -0.001 and a["deckung"]["speicher"][i] <= s["entlaedt"][i] + 0.001
    assert (s["kwh_netz"] > 0) == (netz == "on") and a["deckung"]["kwh"]["morgen"]["speicher"] > 0
    for v in a["verbraucher"]:
        assert v["ende"] <= v["spaetestens"] and "beste_eur" not in v


def test_speicher_und_cbc_gleich_gut(monkeypatch, tmp_path):
    pytest.importorskip("highspy")
    from dene_ha import loeser
    _quellen(monkeypatch, MORGEN_24, lambda z: 5.0 + z.hour % 7, lambda z: 500.0 if 9 <= z.hour < 14 else 0.0)
    a = start.ausgabe(SPEICHER, JETZT, tmp_path / "a")["speicher"]
    monkeypatch.setattr(loeser, "_highs", loeser.pulp.PULP_CBC_CMD)
    b = start.ausgabe(SPEICHER, JETZT, tmp_path / "b")["speicher"]
    assert a["plan_eur"] == pytest.approx(b["plan_eur"], abs=0.011)


def test_speicher_enthaelt_solarstrom_von_heute(monkeypatch, tmp_path):
    pytest.importorskip("highspy")
    _quellen(monkeypatch, MORGEN_24, gti=lambda z: 500.0 if 10 <= z.hour < 12 and z.year == 2026 else 0.0)
    def stand(ordner, *arg, um=JETZT):
        return start.ausgabe([*SPEICHER, *arg], um, tmp_path / ordner)["speicher"]["stand"][0]
    # von Hand: 2 h Überschuss laden, danach deckt der Speicher die Grundlast bis 15:45 Uhr
    ts = range(_unix(2026, 12, 31), _unix(2026, 12, 31, 15, 45), 900)
    last = dict(zip(ts, modell.standardprofil(list(ts))))
    kw, eta = float(modell.pv_leistung([500.0])[0]), 0.9 ** 0.5
    soll = sum(eta * (kw - x) / 4 if 10 <= plan.lokal(t).hour < 12 else -x / eta / 4 for t, x in last.items() if plan.lokal(t).hour >= 10)
    assert stand("a") == pytest.approx(soll, abs=0.02) and soll > 1
    assert stand("b", "pv=off") == 0 and stand("c", um=_unix(2026, 12, 31, 9)) == 0 and stand("d", um=_unix(2026, 12, 31)) == 0


def test_speicher_ladestand_laeuft_weiter(monkeypatch, tmp_path):
    pytest.importorskip("highspy")
    from dene_ha import speicher
    _quellen(monkeypatch, MORGEN_24, gti=lambda z: 700.0 if 9 <= z.hour < 14 else 0.0)
    a = start.ausgabe(SPEICHER, JETZT, tmp_path)
    mittag = _unix(2027, 1, 1, 13)
    b = start.ausgabe(SPEICHER, mittag, tmp_path)
    assert b["speicher"]["stand"][0] == pytest.approx(a["speicher"]["stand"][a["zeit"].index(mittag)], abs=0.011) and b["speicher"]["stand"][0] > 0
    monkeypatch.setattr(speicher, "plane", lambda *_, **__: 1 / 0)
    assert start.ausgabe(SPEICHER, mittag + 60, tmp_path)["speicher"] == b["speicher"]      # nicht neu gerechnet
    c = start.ausgabe([*SPEICHER, "km=50"], mittag + 60, tmp_path)     # Fehler im Speicher: Zeiten ohne Speicher bleiben
    assert c["speicher"] is None and "nicht gerechnet" in c["hinweis"] and "beste_eur" in c["verbraucher"][0]


def test_karten_auch_bei_fehlenden_werten(monkeypatch, tmp_path):
    """Home Assistant bricht bei nicht vorhandenen Werten ab, die Karte bliebe leer."""
    jinja2, yaml = pytest.importorskip("jinja2"), pytest.importorskip("yaml")
    pytest.importorskip("highspy")
    ansicht = yaml.safe_load((Path(start.__file__).parents[1] / "dashboard.yaml").read_text(encoding="utf-8"))["views"][0]
    texte = [k["content"] for x in ansicht["sections"] for k in x["cards"] if k["type"] == "markdown"]
    umgebung = jinja2.Environment(undefined=jinja2.StrictUndefined)
    _quellen(monkeypatch, MORGEN_24, lambda z: 2.0 if z.hour < 5 else 15.0)
    for i, argumente in enumerate(([], SPEICHER, ["pv=off", "waermepumpe=on"], ["eauto_tag=Heute"], ["aus=eauto,waschtrockner,spuelmaschine"])):
        a = start.ausgabe(argumente, JETZT, tmp_path / str(i))
        texte_neu = [umgebung.from_string(x).render(states=lambda e: a["stand"], state_attr=lambda e, n: a.get(n), is_state=lambda *_: True)
                     for x in texte]
        assert ("Beste Zeit" in texte_neu[0]) == (i < 3)
    for x in texte:                                                    # Sensor hat noch keine Werte
        umgebung.from_string(x).render(states=lambda e: "unknown", state_attr=lambda e, n: None, is_state=lambda *_: False)


@pytest.mark.parametrize("argumente", [[], ["speicher=on"]])
def test_lastgaenge_zur_besten_zeit(monkeypatch, tmp_path, argumente):
    if argumente:
        pytest.importorskip("highspy")
    _quellen(monkeypatch, MORGEN_24, lambda z: 2.0 if 3 <= z.hour < 6 else 15.0)
    a = start.ausgabe([*argumente, "aus=spuelmaschine"], JETZT, tmp_path)
    assert list(a["last"]) == ["E-Auto", "Waschtrockner"]
    for name, reihe in a["last"].items():
        v = _je_name(a)[name]
        an = [t for t, x in zip(a["zeit"], reihe) if x > 0]
        assert len(reihe) == len(a["zeit"]) and an[0] == v["start"] and an[-1] + 900 == v["ende"]
        assert sum(reihe) / 4 == pytest.approx(v["kwh"], abs=0.06)


WP = ["waermepumpe=on", "wp_min=19.0", "wp_max=22.0"]


@pytest.mark.parametrize("argumente", [[], ["pv=off"], SPEICHER])
def test_waermepumpe(monkeypatch, tmp_path, argumente):
    """Heizt bei billigem Strom vor, bleibt im Komfortband und spart gegenüber dem Thermostat."""
    pytest.importorskip("highspy")
    from dene_shift import waermepumpe as modell_wp
    _quellen(monkeypatch, MORGEN_24, lambda z: 2.0 if z.hour < 6 or 11 <= z.hour < 15 else 25.0,
             lambda z: 300.0 if 10 <= z.hour < 14 else 0.0)
    a = start.ausgabe([*WP, *argumente], JETZT, tmp_path)
    w, n = a["waermepumpe"], len(a["zeit"])
    assert a["stand"] == "OK" and a["hinweis"] == ""
    assert all(len(w[k]) == n for k in ("heizen", "warmwasser", "thermostat", "raum", "raum_thermostat"))
    assert w["raum"][0] == w["raum_thermostat"][0] == 20.5 and 18.95 <= w["raum_min"] and w["raum_max"] <= 22.05
    strom = [x + y for x, y in zip(w["heizen"], w["warmwasser"])]
    assert a["last"]["Wärmepumpe"] == pytest.approx(strom, abs=0.011) and sum(strom) / 4 == pytest.approx(w["kwh"], abs=0.2)
    if argumente == SPEICHER:
        assert a["speicher"] and "plan_eur" not in w
    else:
        assert a["speicher"] is None and w["ersparnis_eur"] == pytest.approx(w["normal_eur"] - w["plan_eur"], abs=0.001) and w["ersparnis_eur"] > 0.2
    # Raumtemperatur von Hand nachgerechnet: Wärme, Gewinne und Verluste der ersten Stunden
    p, ts = modell_wp.P, a["zeit"]
    u = modell_wp.umgebung(modell.pd.to_datetime(ts, unit="s", utc=True).tz_convert("Europe/Berlin"),
                           modell.np.array([live.aussentemperatur()[t] for t in ts]), modell.np.array([live.einstrahlung()[t] for t in ts]))
    raum = 20.5
    for i in range(20):
        raum += 0.25 / p["speicherfaehigkeit_kwh_k"] * (u.gewinne_kw[i] - p["ua_kw_k"] * (raum - u.aussen_c[i]) + w["heizen"][i] * u.cop[i])
    assert w["kwh_heizstab"] > 0 or raum == pytest.approx(w["raum"][20], abs=0.05)


def test_waermepumpe_laeuft_weiter(monkeypatch, tmp_path):
    """Der nächste Plan beginnt mit der Raumtemperatur des letzten. Gleiche Einstellung wird nicht neu gerechnet."""
    pytest.importorskip("highspy")
    from dene_ha import heizung
    _quellen(monkeypatch, MORGEN_24, lambda z: 2.0 if z.hour < 6 else 25.0)
    a = start.ausgabe(WP, JETZT, tmp_path)
    b = start.ausgabe(WP, JETZT + 4500, tmp_path)
    assert b["waermepumpe"]["raum"][0] == pytest.approx(a["waermepumpe"]["raum"][5], abs=0.006) != 20.5
    monkeypatch.setattr(heizung, "plane", lambda *_, **__: 1 / 0)
    assert start.ausgabe(WP, JETZT + 4560, tmp_path)["waermepumpe"] == b["waermepumpe"]
    c = start.ausgabe([*WP, "km=50"], JETZT + 4560, tmp_path)
    assert c["waermepumpe"] is None and "Wärmepumpe nicht gerechnet" in c["hinweis"] and c["verbraucher"][0]["beste_eur"]
    assert start.ausgabe([], JETZT + 4560, tmp_path)["waermepumpe"] is None


def test_aussentemperatur_aus_stundenwerten(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "_json", lambda *_: {"hourly": {"time": [0, 3600, 7200], "temperature_2m": [2.0, 4.0, None]}})
    assert live.aussentemperatur(tmp_path) == {0: 2.0, 900: 2.5, 1800: 3.0, 2700: 3.5}


@pytest.mark.parametrize("argumente", [[], SPEICHER])
def test_eauto_am_stueck(monkeypatch, tmp_path, argumente):
    """Schalter „Ladung aufteilen“ aus: ein Block mit 11 kW zur besten Zeit, nie billiger als aufgeteilt."""
    if argumente:
        pytest.importorskip("highspy")
    _quellen(monkeypatch, MORGEN_24, lambda z: 2.0 if z.hour < 6 and z.minute in (0, 30) else 15.0)
    a, b = (start.ausgabe([*argumente, f"teilen={x}"], JETZT, tmp_path) for x in ("on", "off"))
    geteilt, block = _je_name(a)["E-Auto"], _je_name(b)["E-Auto"]
    assert "," in geteilt["bloecke"] and block["bloecke"] == "0+3"
    assert block["kw"] == pytest.approx(plan.eauto_profil(31, 11.0, 18.1), abs=0.006) and not block["jetzt"]
    assert [x for x in b["last"]["E-Auto"] if x] == block["kw"] and block["ende"] <= block["spaetestens"]
    if argumente:
        assert b["speicher"]["plan_eur"] >= a["speicher"]["plan_eur"] - 0.011
    else:
        assert geteilt["beste_eur"] < block["beste_eur"] < block["jetzt_eur"] and geteilt["jetzt_eur"] == block["jetzt_eur"]
