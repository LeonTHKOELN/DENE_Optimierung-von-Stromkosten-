#!/bin/sh
# Startet die Planung mit dem Python von Home Assistant. Zusatzpakete liegen in /config/dene_pakete.
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PAKETE="${DENE_PAKETE:-/config/dene_pakete}"
cd "$REPO" && PYTHONPATH="$REPO:$REPO/home_assistant:$PAKETE" exec python3 -m dene_ha "$@"
