# Mushitor

Mappa dei funghi per la Marsica.

Mappa interattiva per confrontare, da oggi a sette giorni avanti, le condizioni
per porcini e *Macrolepiota*. Il colore e i valori sotto il mouse sono una
superficie continua: non sono quadrati di osservazioni storiche.

## Che cosa calcola

Per ogni punto della griglia (~5,5 km) il generatore:

1. scarica da Open-Meteo la pioggia giornaliera reale;
2. somma la pioggia caduta tra 21 e 7 giorni prima del giorno selezionato;
3. passa giorno dell'anno e pioggia accumulata alla superficie del modello;
4. mostra moltiplicatore e percentile stagionale, interpolando bilinearmente
   fra i punti meteo adiacenti per il punto esatto sotto il mouse.

I ritrovamenti storici sono stati usati per addestrare la superficie in
`validazione/superficie.json`; non vengono riscaricati durante ogni aggiornamento.
Il modello deriva da 4.694 giornate di ritrovamento di *Boletus* e
*Macrolepiota* in 241 localita europee (2010–2026). La pioggia 7–21 giorni prima
ha ottenuto AUC 0,627 per i porcini e 0,637 per le mazze. È uno strumento
esplorativo, non una garanzia di ritrovamento; il trasferimento alla Marsica non
è stato validato con un campione locale sufficiente.

La vista “Specie arboree” usa la Carta tipologico-forestale della Regione
Abruzzo (rilievo 2006, edizione 2009). L'immagine è incorporata per evitare il
mixed content del servizio regionale HTTP; la tipologia compare sotto il mouse.

## Aggiornamento automatico

Il workflow `.github/workflows/aggiorna-mappa.yml` parte:

- a ogni push su `main`;
- manualmente da **Actions → Aggiorna e pubblica la mappa → Run workflow**;
- ogni sei ore, alle 00:17, 06:17, 12:17 e 18:17 (Europe/Rome).

Ogni esecuzione riscarica il meteo, rigenera `index.html`, esegue i controlli e
pubblica solo la pagina risultante su GitHub Pages. Se un blocco meteo manca, il
programma fallisce e non sostituisce il sito valido precedente con una mappa
parziale. `index.html` non è versionato: è un prodotto della pipeline, non un
sorgente.

Nei repository pubblici GitHub disattiva i cron dopo 60 giorni senza commit;
il job `keepalive` del workflow crea un commit vuoto ogni ~45 giorni per
mantenere acceso l'aggiornamento automatico.

## Protezione con password

Online va solo la versione cifrata della pagina (`proteggi_pagina.py`:
AES-256-GCM, chiave derivata con PBKDF2). Chi non ha la password vede solo la
schermata di accesso; il browser decifra in locale e ricorda la password sul
dispositivo. La password vive nel segreto `PAGINA_PASSWORD` del repository:
per cambiarla, `gh secret set PAGINA_PASSWORD` e poi rilanciare il workflow.
Senza segreto il workflow fallisce: la pagina in chiaro non viene mai
pubblicata per sbaglio.

Attenzione al perimetro: la password protegge **solo la pagina pubblicata**.
Il codice, il modello (`validazione/superficie.json`) e la carta forestale
restano leggibili nel repository pubblico; chiunque puo' rigenerare una mappa
per conto suo. Per nascondere anche quelli servirebbe un repository privato
(con un piano GitHub che includa Pages).

## Prova locale

Non ci sono dipendenze Python esterne:

```bash
python3 aggiorna_foreste.py --se-manca
python3 mappa_territorio.py --interattiva
python3 verifica_mappa.py index.html
python3 -m http.server 8000
```

Poi apri `http://localhost:8000`. Per il test completo con screenshot su macOS
e Brave:

```bash
node test_mappa_browser.mjs index.html
```

Il test aziona davvero le 16 combinazioni giorno/specie, cambia fra mappa e
satellite, attiva la carta forestale, verifica il testo al passaggio del mouse e
salva tre screenshot locali.

## Fonti

- Meteo operativo: [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api)
- Ritrovamenti per l'addestramento: [GBIF Occurrence API](https://techdocs.gbif.org/en/openapi/v1/occurrence)
- Cartografia di base: OpenStreetMap, CARTO ed Esri World Imagery
- Carta tipologico-forestale: Regione Abruzzo

GitHub Pages è normalmente pubblico anche quando il repository sorgente è
privato. La pubblicazione da un repository privato richiede un piano GitHub che
la includa; per rendere privato anche il sito serve invece un'organizzazione
GitHub Enterprise Cloud.
