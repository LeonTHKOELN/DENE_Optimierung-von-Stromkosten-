"""Day-Ahead-Börsenpreise (Gebotszone DE-LU) für ein Kalenderjahr.

Quelle: Energy-Charts-Export (Fraunhofer ISE) „Stromproduktion und Börsenstrompreise“
als CSV im Ordner ``daten/``.

Alle Funktionen liefern eine Serie in **ct/kWh** auf dem 15-min-Jahresindex (Ortszeit).
Stundenwerte (Day-Ahead vor 01.10.2025) werden auf die vier Viertelstunden übertragen.
"""
from __future__ import annotations

import io
from pathlib import Path

import pandas as pd

from .slp import TZ, jahresindex



def _auf_jahresraster(serie_eur_mwh: pd.Series, jahr: int) -> pd.Series:
    """UTC/Ortszeit-Serie in EUR/MWh -> 15-min-Jahresraster in ct/kWh (Vorwärtsfüllung max. 1 h)."""
    s = serie_eur_mwh.sort_index()
    s = s[~s.index.duplicated(keep="last")].tz_convert(TZ)
    idx = jahresindex(jahr)
    s15 = s.reindex(s.index.union(idx)).ffill(limit=3).reindex(idx)
    return (s15 / 10.0).rename("boerse_ct")       # EUR/MWh -> ct/kWh


def _zeit_parsen(spalte: pd.Series) -> pd.Series:
    """Zeitstempel parsen; mit UTC-Offset (+01:00/+02:00) -> UTC, sonst naiv (Ortszeit)."""
    text = spalte.astype(str)
    if text.str.contains(r"[+-]\d{2}:?\d{2}$|Z$", regex=True).sum() >= max(1, 0.3 * len(text)):
        return pd.to_datetime(text, errors="coerce", utc=True, format="ISO8601")
    if isinstance(spalte.dtype, pd.DatetimeTZDtype) or pd.api.types.is_datetime64_any_dtype(spalte):
        return spalte
    return pd.to_datetime(text, errors="coerce", dayfirst=True, format="mixed")


def lies_preisdatei(datei, jahr: int, einheit: str = "EUR/MWh") -> pd.Series:
    """Liest eine CSV/Excel-Datei: erste Spalte mit Zeitstempeln, erste Zahlen-Spalte = Preis.

    Zeitstempel mit Offset (``+01:00``) werden korrekt umgerechnet; ohne Offset wird Ortszeit
    (Europe/Berlin) angenommen. ``einheit``: 'EUR/MWh' oder 'ct/kWh'.
    """
    name = getattr(datei, "name", str(datei)).lower()
    if name.endswith((".xlsx", ".xls")):
        df = pd.read_excel(datei, header=None)
    else:
        raw = datei.read() if hasattr(datei, "read") else Path(datei).read_bytes()
        text = raw.decode("utf-8-sig", errors="replace") if isinstance(raw, bytes) else raw
        sep = ";" if text.count(";") > text.count(",") else ","
        df = pd.read_csv(io.StringIO(text), sep=sep, header=None, dtype=str)
    zeit_spalte, preis_spalte, zeiten = None, None, None
    for c in df.columns:
        t = _zeit_parsen(df[c])
        if t.notna().sum() >= max(1, 0.3 * len(t)):
            zeit_spalte, zeiten = c, t
            break
    if zeit_spalte is None:
        raise ValueError("Keine Zeitstempel-Spalte gefunden")
    # Bevorzugt die Spalte, deren Kopf "Preis" oder "Day Ahead" enthält (Energy-Charts-Export
    # enthält zusätzlich Erzeugungsspalten in MW, die nicht verwechselt werden dürfen).
    kopf = {c: " ".join(str(v) for v in df[c].head(3)).lower() for c in df.columns}
    kandidaten = [c for c in df.columns if c != zeit_spalte and
                  any(w in kopf[c] for w in ("preis", "price", "day ahead", "day-ahead"))]
    kandidaten += [c for c in df.columns if c != zeit_spalte and c not in kandidaten]
    for c in kandidaten:
        v = pd.to_numeric(df[c].astype(str).str.replace(",", ".", regex=False), errors="coerce")
        if v.notna().sum() > 0.2 * len(v):          # Stundenwerte: nur jede 4. Zeile belegt
            preis_spalte = v
            break
    if preis_spalte is None:
        raise ValueError("Keine Preis-Spalte gefunden")
    ok = zeiten.notna() & preis_spalte.notna()
    zeiten, preise = zeiten[ok], preis_spalte[ok].to_numpy(dtype=float)
    if getattr(zeiten.dt, "tz", None) is None:
        zeiten = zeiten.dt.tz_localize(TZ, ambiguous="infer", nonexistent="shift_forward")
    s = pd.Series(preise, index=pd.DatetimeIndex(zeiten))
    if einheit == "ct/kWh":
        s = s * 10.0
    return _auf_jahresraster(s, jahr)


DATEN_DIR = Path(__file__).resolve().parents[1] / "daten"


def kombiniere(reihen: list[pd.Series]) -> pd.Series:
    """Mehrere Preisreihen auf demselben Jahresraster zusammenführen (erste Reihe hat Vorrang)."""
    if not reihen:
        raise ValueError("Keine Preisreihe übergeben")
    out = reihen[0].copy()
    for r in reihen[1:]:
        out = out.fillna(r)
    return out.rename("boerse_ct")


def lade_mitgeliefert(jahr: int) -> tuple[pd.Series, list[str]]:
    """Alle Dateien ``daten/energy_charts*<jahr>*.csv`` lesen und zusammenführen.

    So lassen sich z. B. der 15-min-Export (ab 01.10.2025) und der Stunden-Export
    (bis 30.09.2025) einfach nebeneinander ablegen.
    """
    dateien = sorted(DATEN_DIR.glob(f"energy_charts*{jahr}*.csv"))
    if not dateien:
        raise FileNotFoundError(f"Keine Datei daten/energy_charts*{jahr}*.csv gefunden")
    return kombiniere([lies_preisdatei(d, jahr) for d in dateien]), [d.name for d in dateien]
