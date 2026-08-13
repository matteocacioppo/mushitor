#!/bin/bash
# Scarica il meteo aggiornato e apre una sola mappa interattiva.
#
#   ./aggiorna_mappe.sh
#
# Il cursore nella pagina va da oggi a 9 giorni avanti e il selettore passa
# fra porcini e Macrolepiota. La finestra (trapezio con picco 12-16 giorni
# prima) non viene mai tagliata: pioggia misurata per il passato, prevista
# per le date future (al massimo il 15% del peso, a +9; la pagina mostra la
# quota accanto alla data).

set -u
cd "$(dirname "$0")"

echo "Scarico il meteo aggiornato e preparo la mappa da oggi a +9 giorni..."
echo "(176 punti in una richiesta sola: di solito basta qualche secondo)"
echo

python3 aggiorna_foreste.py --se-manca || exit $?
python3 mappa_territorio.py --interattiva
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
