"""Live-Planung für Home Assistant mit nachgebauten Preisen und Wetterdaten."""
import math
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "home_assistant"))
pytest.importorskip("highspy")

import pulp  # noqa: E402

_CBC = pulp.PULP_CBC_CMD
from dene_ha import live, plan  # noqa: E402
from dene_ha import __main__ as start  # noqa: E402

_HIGHS = pulp.PULP_CBC_CMD
pulp.PULP_CBC_CMD = _CBC                        # die übrigen Tests rechnen weiter mit CBC


@pytest.fixture(autouse=True)
def highs(monkeypatch):
    monkeypatch.setattr(pulp, "PULP_CBC_CMD", _HIGHS)


def _unix(*z):
    return int(datetime(*z, tzinfo=live.ZONE).timestamp())


def _quellen(monkeypatch, jetzt, tage=2, sonne=700):
    a = live.tagesbeginn(plan.lokal(jetzt).date())
    std = {t: plan.lokal(t).hour + plan.lokal(t).minute / 60 for t in range(a, a + 2 * 86400, 900)}
    preis = {t: 10 - 6 * math.exp(-((h - 13) / 3) ** 2) + 8 * math.exp(-((h - 19) / 2) ** 2) - 3 * (h < 5)
             for t, h in std.items() if t < a + tage * 86400}
    monkeypatch.setattr(live, "boersenpreis", lambda *_: preis)
    monkeypatch.setattr(live, "einstrahlung", lambda *_: {t: max(0.0, sonne * math.sin((h - 7) / 12 * math.pi)) if 7 < h < 19 else 0.0
                                                          for t, h in std.items()})


@pytest.mark.parametrize("sonne", [50, 700])
@pytest.mark.parametrize("szenario,haushalt", [(1, "SFH28"), (2, "SFH28"), (3, "SFH28"), (3, "H25")])
def test_plan_ueber_den_jahreswechsel(monkeypatch, tmp_path, szenario, haushalt, sonne):
    jetzt = _unix(2026, 12, 31, 15, 20)
    _quellen(monkeypatch, jetzt, sonne=sonne)
    a = start.ausgabe(plan.Einstellungen(szenario=szenario, haushalt=haushalt), jetzt, tmp_path)
    assert a["stand"] == "Plan aktiv" and all(a["pruefung"].values())
    r = a["reihen"]
    assert r["zeit"][0] == _unix(2026, 12, 31, 15, 15) and len(r["zeit"]) == 35 + 96
    assert [g["name"] for g in a["geraete"]] == ["Waschtrockner", "Spülmaschine", "E-Auto"][:[0, 2, 3][szenario - 1]]
    if szenario == 3:
        auto = r["optimiert"]["E-Auto"]
        an = [t for t, x in zip(r["zeit"], auto) if x > 0]
        assert sum(auto) / 4 == pytest.approx(31 * 0.181, abs=0.01)
        assert _unix(2026, 12, 31, 18, 0) <= min(an) and max(an) < _unix(2027, 1, 1, 7, 0)
        assert a["kosten"]["ersparnis"] > 0


def test_highs_und_cbc_gleich_gut(monkeypatch, tmp_path):
    jetzt = _unix(2026, 12, 31, 15, 20)
    _quellen(monkeypatch, jetzt, sonne=300)
    a = start.ausgabe(plan.Einstellungen(), jetzt, tmp_path / "a")
    monkeypatch.setattr(pulp, "PULP_CBC_CMD", _CBC)
    b = start.ausgabe(plan.Einstellungen(), jetzt, tmp_path / "b")
    assert a["kosten"]["optimiert"] == pytest.approx(b["kosten"]["optimiert"], abs=0.011)


def test_ablauf_ueber_zwei_tage(monkeypatch, tmp_path):
    e, jetzt = plan.Einstellungen(), _unix(2026, 12, 31, 12, 0)
    _quellen(monkeypatch, jetzt, tage=1)
    assert start.ausgabe(e, jetzt, tmp_path)["stand"] == "Wartet auf Preise"
    jetzt = _unix(2026, 12, 31, 14, 0)
    _quellen(monkeypatch, jetzt)
    erster = start.ausgabe(e, jetzt, tmp_path)
    monkeypatch.setattr(start, "plane", lambda *a: pytest.fail("unnötig neu gerechnet"))
    assert start.ausgabe(e, jetzt + 7200, tmp_path) == erster
    vormittag = _unix(2027, 1, 1, 9, 0)
    _quellen(monkeypatch, vormittag, tage=1)
    assert start.ausgabe(e, vormittag, tmp_path) == erster          # Plan vom Vortag gilt weiter
    monkeypatch.setattr(start, "plane", plan.plane)
    nachmittag = _unix(2027, 1, 1, 14, 0)
    _quellen(monkeypatch, nachmittag)
    zweiter = start.ausgabe(e, nachmittag, tmp_path)
    i = erster["reihen"]["zeit"].index(nachmittag)
    assert zweiter["reihen"]["speicher_optimiert"][0] == pytest.approx(erster["reihen"]["speicher_optimiert"][i], abs=2e-3)


def test_strompreis_mit_stromsteuer_2027():
    alt, neu = (plan.strompreis([_unix(j, 1, 5, 12, 0)], [10.0], False)[0] for j in (2026, 2027))
    assert alt - neu == pytest.approx(1.95 * 1.19)


def test_einstellungen_und_vergleichstag():
    assert start.einstellungen(["szenario=2", "modul3=off", "km=50.0", "haushalt=unknown", "netzladen=on"]) == \
        plan.Einstellungen(szenario=2, modul3=False, km=50.0, netzladen=True)
    assert start.einstellungen(["szenario=u"]) == plan.Einstellungen()
    d = plan.vergleichstag(date(2027, 3, 10))
    assert d.weekday() == 2 and abs((d - date(2026, 3, 10)).days) <= 3
    assert plan.slp.tagtyp(plan.vergleichstag(date(2027, 1, 1)), plan.slp.feiertage(2026)) == "FT"
