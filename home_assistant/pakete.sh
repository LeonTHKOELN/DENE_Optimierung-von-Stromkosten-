#!/bin/sh
# Installiert die Zusatzpakete mit dem Python von Home Assistant (Aktion „shell_command.dene_pakete“).
# Nötig bei der Einrichtung und wenn Home Assistant eine neue Python-Version bekommt.
PAKETE="${DENE_PAKETE:-/config/dene_pakete}"
rm -rf "$PAKETE.neu"
python3 -m pip install --only-binary=:all: --target "$PAKETE.neu" pandas holidays highspy "pulp<3" >"$PAKETE.log" 2>&1 || exit 1
rm -rf "$PAKETE.alt"
[ -d "$PAKETE" ] && mv "$PAKETE" "$PAKETE.alt"
mv "$PAKETE.neu" "$PAKETE" && rm -rf "$PAKETE.alt"
