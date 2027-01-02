"""HiGHS statt CBC: Der Löser der Streamlit-App läuft in Home Assistant nicht (anderes Linux). Gelöst wird dieselbe Aufgabe."""
from __future__ import annotations

from contextlib import contextmanager

import pulp


def _highs(msg=False, timeLimit=None, gapAbs=None, **_):
    return pulp.HiGHS(msg=False, timeLimit=30, gapAbs=gapAbs or 0.01)


@contextmanager
def highs():
    """Solange der Block läuft, rechnet ``dene_shift.optimierung`` mit HiGHS."""
    cbc, pulp.PULP_CBC_CMD = pulp.PULP_CBC_CMD, _highs
    try:
        yield
    finally:
        pulp.PULP_CBC_CMD = cbc
