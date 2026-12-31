#!/bin/sh
# Stellt configuration.yaml auf dieses Repo um. Vorher entsteht eine Sicherung. Mehrfaches Ausführen schadet nicht.
# Das frühere Dashboard kann direkt in der Datei stehen (dene-strommix) oder über dashboards.yaml eingebunden sein.
K="${1:-/config/configuration.yaml}"
NEU="dene_optimierung/home_assistant"
if grep -q "$NEU/packages" "$K" && grep -q "$NEU/dashboard" "$K"; then echo "Schon eingerichtet."; exit 0; fi
if ! grep -q "dene/homeassistant/packages" "$K" || ! grep -q "dene/homeassistant/dashboards" "$K"; then
  echo "Alte Einträge nicht gefunden, nichts geändert. Bitte von Hand eintragen, siehe home_assistant/README.md"; exit 1
fi
cp "$K" "$K.vor_dene_optimierung" || exit 1
sed -i \
  -e "s#dene/homeassistant/packages#$NEU/packages#" \
  -e "s#dene/homeassistant/dashboards\.yaml#$NEU/dashboards.yaml#" \
  -e "s#dene/homeassistant/dashboards/strommix\.yaml#$NEU/dashboard.yaml#" \
  -e "s#^\( *\)dene-strommix:#\1dene-optimierung:#" \
  -e "s#^\( *\)title: Strommix *\$#\1title: DENE Optimierung#" \
  -e "s#mdi:transmission-tower#mdi:home-lightning-bolt#" "$K"
echo "Fertig. Sicherung: $K.vor_dene_optimierung"
grep -n "$NEU" "$K"
