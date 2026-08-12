#!/bin/bash
# Scarica il meteo aggiornato e apre una sola mappa interattiva.
#
#   ./aggiorna_mappe.sh
#
# Il cursore nella pagina va da oggi a 7 giorni avanti e il selettore passa
# fra porcini e Macrolepiota. La finestra usa pioggia gia' caduta 21-7 giorni
# prima, quindi non deve inventare previsioni meteorologiche.

set -u
cd "$(dirname "$0")"

echo "Scarico il meteo aggiornato e preparo la mappa da oggi a +7 giorni..."
echo "(qualche minuto: sono 1748 punti, e il servizio limita il traffico)"
echo

python3 aggiorna_foreste.py --se-manca
python3 mappa_territorio.py --hd --interattiva
ESITO=$?

if [ $ESITO -ne 0 ]; then
  echo "La generazione e' fallita."
  exit $ESITO
fi

FILE="index.html"
if [ ! -f "$FILE" ]; then
  echo "manca $FILE"
  exit 1
fi

echo
echo "Mappa pronta: $FILE"
if [ "${CI:-}" != "true" ]; then
  open "$FILE"
fi
