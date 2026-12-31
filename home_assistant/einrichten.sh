#!/bin/sh
# Stellt configuration.yaml auf dieses Repo um. Vorher entsteht eine Sicherung. Mehrfaches Ausführen schadet nicht.
K="${1:-/config/configuration.yaml}"
NEU="dene_optimierung/home_assistant"
if grep -q "$NEU/packages" "$K" && grep -q "$NEU/dashboards.yaml" "$K"; then echo "Schon eingerichtet."; exit 0; fi
if ! grep -q "dene/homeassistant/packages" "$K" || ! grep -q "dene/homeassistant/dashboards.yaml" "$K"; then
  echo "Alte Einträge nicht gefunden, nichts geändert. Bitte von Hand eintragen, siehe home_assistant/README.md"; exit 1
fi
cp "$K" "$K.vor_dene_optimierung" || exit 1
sed -i "s#dene/homeassistant/packages#$NEU/packages#; s#dene/homeassistant/dashboards.yaml#$NEU/dashboards.yaml#" "$K"
echo "Fertig. Sicherung: $K.vor_dene_optimierung"
grep -n "$NEU" "$K"
