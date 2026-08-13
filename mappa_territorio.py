"""
La mappa del territorio: il punteggio, punto per punto, sulla Marsica.

    python3 mappa_territorio.py
    python3 mappa_territorio.py --giorno 2026-09-20
    python3 mappa_territorio.py --passo 0.03 --bersaglio mazze

Chiede a un servizio meteo la pioggia giornaliera su una griglia di punti,
la somma con i pesi trapezoidali della finestra (peso pieno 12-16 giorni
prima, rampe ai lati: vedi validazione/studio_finestra.py), e per ogni punto
legge il moltiplicatore sulla superficie continua ricavata dai dati.

Il risultato e' una mappa: dove conviene andare, oggi, in questa zona.

Sul servizio meteo: uso quello gratuito e senza chiave. Per usarne un altro
(molti richiedono una chiave a pagamento) basta cambiare l'indirizzo qui
sotto, purche' restituisca la pioggia giornaliera per piu' punti.
"""

import argparse
import base64
import datetime
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

CARTELLA = os.path.dirname(os.path.abspath(__file__))
SUPERFICIE = os.path.join(CARTELLA, "validazione", "superficie.json")
FORESTE_IMMAGINE = os.path.join(CARTELLA, "assets", "foreste_marsica.png")
FORESTE_METADATI = os.path.join(CARTELLA, "assets", "foreste_marsica.json")

# Due sorgenti: l'archivio per la pioggia gia' caduta (accetta richieste batch
# senza il limite aggressivo della forecast API sui molti punti) e le
# previsioni per le date future della finestra. Cosi' la finestra e' sempre
# completa: misurata nel passato, prevista nel futuro, mai tagliata.
METEO = "https://archive-api.open-meteo.com/v1/archive"
METEO_PREVISIONE = "https://api.open-meteo.com/v1/forecast"
GIORNI_PREVISIONE = 16    # il massimo dell'API: oggi + 15 giorni futuri

# Il riquadro meteorologico: resta ampio per non cambiare il calcolo del
# territorio, ma le mappe HD mostrano una porzione piu' leggibile della Marsica
# (vedi MAP_* piu' sotto).
LAT_MIN, LAT_MAX = 41.60, 42.35
LON_MIN, LON_MAX = 13.05, 13.95
PASSO = 0.05          # gradi: circa 5.5 km

# Inquadratura cartografica per le mappe da usare sul campo: Marsica centrale
# e aree immediatamente vicine, senza arrivare fino a Frosinone.
MAP_LAT_MIN, MAP_LAT_MAX = 41.75, 42.25
MAP_LON_MIN, MAP_LON_MAX = 13.10, 13.85

# Quanti punti chiedere in una volta. Il limite vero e' la lunghezza
# dell'indirizzo: con 800 punti il servizio risponde "richiesta troppo lunga",
# con 400 passa. Prima ne chiedevo 60, cioe' sei volte piu' richieste del
# necessario.
PUNTI_PER_RICHIESTA = 350

# i posti da segnare sulla mappa, per orientarsi
RIFERIMENTI = [
    ("Avezzano",       42.03, 13.43),
    ("Celano",         42.09, 13.54),
    ("Ovindoli",       42.13, 13.52),
    ("Tagliacozzo",    42.07, 13.25),
    ("Balsorano",      41.81, 13.58),
    ("Pescasseroli",   41.81, 13.79),
]

MESI = ["", "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
        "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]


def oggi_locale():
    """Data italiana anche sui runner GitHub, che lavorano in UTC."""
    return datetime.datetime.now(ZoneInfo("Europe/Rome")).date()


def riincorpora_foreste(percorso):
    """Aggiorna solo la carta forestale in un HTML gia' generato."""
    if not os.path.exists(percorso):
        raise FileNotFoundError(percorso)
    with open(FORESTE_METADATI, encoding="utf-8") as sorgente:
        metadati = json.dumps(json.load(sorgente), ensure_ascii=False,
                              separators=(",", ":"))
    with open(FORESTE_IMMAGINE, "rb") as sorgente:
        immagine = json.dumps(
            "data:image/png;base64," + base64.b64encode(
                sorgente.read()).decode("ascii"))
    with open(percorso, encoding="utf-8") as sorgente:
        pagina = sorgente.read()
    inizio = pagina.index("    const datiForeste = ")
    fine = pagina.index(";\n    const passoLat", inizio)
    sostituzione = (
        "    const datiForeste = " + metadati + ";\n"
        "    const immagineForesteUrl = " + immagine)
    pagina = pagina[:inizio] + sostituzione + pagina[fine:]
    with open(percorso, "w", encoding="utf-8") as destinazione:
        destinazione.write(pagina)
    print(f"  carta forestale reincorporata in {percorso}")


def griglia(passo, lat_min=LAT_MIN, lat_max=LAT_MAX,
            lon_min=LON_MIN, lon_max=LON_MAX):
    lat = []
    valore = lat_min
    while valore <= lat_max + 1e-9:
        lat.append(round(valore, 4))
        valore += passo
    lon = []
    valore = lon_min
    while valore <= lon_max + 1e-9:
        lon.append(round(valore, 4))
        valore += passo
    return lat, lon


def chiedi_blocco(punti, giorni_passati, tentativi=6, previsione=False):
    """Un'unica richiesta per molti punti: il servizio accetta liste.

    Con la griglia fitta le richieste diventano una trentina, e a un certo
    punto il servizio comincia a rifiutarle (errore 429, troppo traffico).
    Senza nuovi tentativi la mappa esce con dei buchi, e i buchi sono peggio
    di un'attesa: sembrano zone senza dati quando invece sono zone non
    chieste. Quindi riprovo aspettando ogni volta di piu'.

    Con `previsione` interroga la forecast API: stessi punti, pioggia
    giornaliera PREVISTA da oggi a +15.
    """
    parametri = {
        "latitude": ",".join(f"{la}" for la, lo in punti),
        "longitude": ",".join(f"{lo}" for la, lo in punti),
        "daily": "precipitation_sum",
        "timezone": "Europe/Rome",
    }
    if previsione:
        parametri["forecast_days"] = str(GIORNI_PREVISIONE)
        indirizzo = METEO_PREVISIONE + "?" + urllib.parse.urlencode(parametri)
    else:
        parametri["start_date"] = (
            oggi_locale() - datetime.timedelta(days=giorni_passati)).isoformat()
        parametri["end_date"] = oggi_locale().isoformat()
        indirizzo = METEO + "?" + urllib.parse.urlencode(parametri)
    for tentativo in range(tentativi):
        try:
            richiesta = urllib.request.Request(
                indirizzo, headers={"User-Agent": "mappa-funghi/1.0"})
            with urllib.request.urlopen(richiesta, timeout=180) as risposta:
                dati = json.loads(risposta.read().decode("utf-8"))
            # con un punto solo torna un oggetto, con piu' di uno una lista
            return dati if isinstance(dati, list) else [dati]
        except urllib.error.HTTPError as errore:
            if errore.code != 429 or tentativo == tentativi - 1:
                raise
            attesa = 20 * (tentativo + 1)
            print(f"    traffico limitato, aspetto {attesa}s", flush=True)
            time.sleep(attesa)
        except Exception:
            if tentativo == tentativi - 1:
                raise
            time.sleep(10 * (tentativo + 1))
    raise RuntimeError("richiesta fallita dopo tutti i tentativi")


def somma_pesata(giornaliera, giorno, pesi):
    """La pioggia che conta: ogni giorno di ritardo pesato dal trapezio.

    I pesi vengono da superficie.json e sono gli stessi usati per addestrare
    la superficie: peso pieno 12-16 giorni prima, rampe lineari ai lati.
    Con la finestra netta di prima un temporale intero entrava o usciva dalla
    somma da un giorno all'altro e il percentile saltava anche di 30 punti;
    con le rampe entra ed esce al 10% al giorno.

    La finestra non viene mai tagliata: `giornaliera` contiene la pioggia
    misurata per il passato e quella PREVISTA per le date future, scaricate
    insieme. Qualunque data assente (archivio in ritardo, previsioni non
    disponibili) oltre il 15% del peso invalida la cella: meglio nessun
    numero che un numero calcolato su una finestra monca.
    """
    totale = 0.0
    peso_mancante = 0.0
    peso_totale = 0.0
    for indietro, peso in enumerate(pesi):
        if peso <= 0:
            continue
        peso_totale += peso
        data = giorno - datetime.timedelta(days=indietro)
        if data in giornaliera:
            totale += peso * giornaliera[data]
        else:
            peso_mancante += peso
    if peso_mancante > 0.15 * peso_totale:
        return None
    return totale


def in_date(blocco):
    giornaliera = {}
    for testo, valore in zip(blocco["daily"]["time"],
                             blocco["daily"]["precipitation_sum"]):
        if valore is None:
            continue
        anno, mese, giorno = (int(x) for x in testo.split("-"))
        giornaliera[datetime.date(anno, mese, giorno)] = valore
    return giornaliera


def leggi_superficie(superficie, bersaglio, giorno_anno, millimetri):
    """Il moltiplicatore in un punto qualsiasi, interpolando fra i nodi.

    La superficie e' salvata su una griglia fitta; fra un nodo e l'altro vado
    in linea retta nelle due direzioni. E' interpolazione, non invenzione: i
    nodi vicini sono a due giorni e due millimetri di distanza.
    """
    giorni = superficie["giorni"]
    piogge = superficie["pioggia"]
    tabella = superficie["bersagli"][bersaglio]["moltiplicatore"]

    millimetri = max(piogge[0], min(millimetri, piogge[-1]))

    def indici(elenco, valore):
        for i in range(len(elenco) - 1):
            if elenco[i] <= valore <= elenco[i + 1]:
                peso = ((valore - elenco[i]) / (elenco[i + 1] - elenco[i])
                        if elenco[i + 1] > elenco[i] else 0.0)
                return i, i + 1, peso
        return len(elenco) - 1, len(elenco) - 1, 0.0

    i0, i1, pg = indici(giorni, giorno_anno)
    j0, j1, pp = indici(piogge, millimetri)

    angoli = [tabella[i0][j0], tabella[i0][j1], tabella[i1][j0], tabella[i1][j1]]
    if any(a is None for a in angoli):
        return None          # siamo fuori da dove ci sono dati
    sopra = angoli[0] * (1 - pp) + angoli[1] * pp
    sotto = angoli[2] * (1 - pp) + angoli[3] * pp
    return sopra * (1 - pg) + sotto * pg


def percentile_di(valore, quantili):
    """Meglio di quante giornate di stagione.

    I quantili sono 201 valori ordinati che descrivono le giornate reali di
    stagione: la posizione dentro quell'elenco E' il percentile.
    Sapere che oggi vale 1.86x non dice se e' buono; sapere che e' meglio del
    50% delle giornate di stagione, si'.
    """
    if not quantili or valore is None:
        return None
    sotto = 0
    for q in quantili:
        if q < valore:
            sotto += 1
        else:
            break
    return 100.0 * sotto / len(quantili)


# come disegnare ogni classe di strada: spessore, colore, trasparenza
STILE_STRADE = {
    "motorway":  (2.2, "#3a3a3a", 0.85),
    "trunk":     (1.8, "#454545", 0.80),
    "primary":   (1.3, "#555555", 0.70),
    "secondary": (0.8, "#666666", 0.55),
    "tertiary":  (0.45, "#777777", 0.35),
}


def disegna_sfondo(asse, sfondo, lat, lon, massimo_etichette=40):
    """Strade, acque, confini dei parchi e paesi, sopra la mappa di colore.

    Serve a poter usare la mappa: senza riferimenti sul terreno una macchia
    di colore non dice dove andare.
    """
    from matplotlib.patches import Polygon

    dentro = lambda la, lo: (lat[0] <= la <= lat[-1]) and (lon[0] <= lo <= lon[-1])

    # acque per prime, cosi' stanno sotto tutto il resto
    for specchio in sfondo["acque"]:
        punti = [(p[1], p[0]) for p in specchio["punti"]]
        if len(punti) > 2 and any(dentro(p[1], p[0]) for p in punti):
            asse.add_patch(Polygon(punti, closed=True, facecolor="#7fb3d5",
                                   edgecolor="#5a8fb5", linewidth=0.3, alpha=0.55,
                                   zorder=3))

    for classe in ("tertiary", "secondary", "primary", "trunk", "motorway"):
        spessore, colore, trasparenza = STILE_STRADE[classe]
        for strada in sfondo["strade"]:
            if strada["classe"] != classe:
                continue
            xs = [p[1] for p in strada["punti"]]
            ys = [p[0] for p in strada["punti"]]
            if not any(dentro(y, x) for x, y in zip(xs, ys)):
                continue
            # Un bordo bianco sottile separa le strade dalla superficie
            # colorata; il tracciato resta leggibile anche nelle zone verdi.
            asse.plot(xs, ys, color="white", linewidth=spessore + 1.5,
                      alpha=0.72, solid_capstyle="round", zorder=4)
            asse.plot(xs, ys, color=colore, linewidth=spessore,
                      alpha=trasparenza, solid_capstyle="round", zorder=4.2)

    for confine in sfondo["confini"]:
        xs = [p[1] for p in confine["punti"]]
        ys = [p[0] for p in confine["punti"]]
        if not any(dentro(y, x) for x, y in zip(xs, ys)):
            continue
        asse.plot(xs, ys, color="#1b5e20", linewidth=1.6, alpha=0.75,
                  linestyle=(0, (6, 3)), zorder=5)

    # I paesi: 266 sarebbero illeggibili. Tengo i piu' grandi, ma imponendo
    # anche una distanza minima fra un'etichetta e l'altra: senza, le zone
    # densamente abitate diventano un grumo di scritte sovrapposte e le zone
    # vuote restano senza nessun riferimento.
    candidati = [p for p in sfondo["paesi"]
                 if p["nome"] and dentro(p["lat"], p["lon"])]
    candidati.sort(key=lambda p: (-(p["genere"] == "city") * 1000000
                                  - (p["genere"] == "town") * 100000
                                  - p["abitanti"]))

    larghezza = lon[-1] - lon[0]
    altezza = lat[-1] - lat[0]
    distanza_minima = 0.040 * max(larghezza, altezza)

    scelti = []
    for paese in candidati:
        if len(scelti) >= massimo_etichette:
            break
        troppo_vicino = any(
            abs(paese["lon"] - altro["lon"]) < distanza_minima
            and abs(paese["lat"] - altro["lat"]) < distanza_minima * 0.6
            for altro in scelti)
        if not troppo_vicino:
            scelti.append(paese)

    for paese in scelti:
        grande = paese["genere"] in ("city", "town")
        asse.plot(paese["lon"], paese["lat"], "o", color="black",
                  markersize=5.5 if grande else 3.4,
                  markeredgecolor="white", markeredgewidth=1.0, zorder=6)
        # vicino al bordo destro scrivo a sinistra del punto, altrimenti
        # l'etichetta finirebbe tagliata fuori dalla mappa
        vicino_al_bordo = paese["lon"] > lon[0] + larghezza * 0.82
        asse.annotate(paese["nome"], (paese["lon"], paese["lat"]),
                      fontsize=10.5 if grande else 8.5,
                      fontweight="bold" if grande else "normal",
                      xytext=(-7, 4) if vicino_al_bordo else (7, 4),
                      textcoords="offset points", zorder=7,
                      ha="right" if vicino_al_bordo else "left",
                      annotation_clip=True,
                      bbox=dict(boxstyle="round,pad=0.18", facecolor="white",
                                alpha=0.78, edgecolor="none"))
    return len(scelti)


def disegna_percentile(lat, lon, percentile, moltiplicatore, quota, bersaglio,
                       giorno, percorso, quantili, dpi, sfondo=None):
    """Il solo percentile, grande e ad alta risoluzione.

    Un pannello unico invece di tre: quando serve guardare la mappa per
    decidere dove andare, il moltiplicatore e la pioggia sono numeri
    intermedi, e il percentile e' l'unico che si legge senza conversioni.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    C = np.array([[percentile[(la, lo)] if percentile.get((la, lo)) is not None
                   else np.nan for lo in lon] for la in lat])
    M = np.array([[moltiplicatore[(la, lo)] if moltiplicatore.get((la, lo)) is not None
                   else np.nan for lo in lon] for la in lat])
    Q = np.array([[quota.get((la, lo), np.nan) for lo in lon] for la in lat])

    figura, asse = plt.subplots(figsize=(13.5, 11.5))
    estensione = [lon[0], lon[-1], lat[0], lat[-1]]

    immagine = asse.imshow(C, origin="lower", extent=estensione, cmap="RdYlGn",
                           vmin=0, vmax=100, aspect="equal",
                           interpolation="bicubic", alpha=0.82, zorder=1)

    if np.isfinite(C).any():
        livelli = [l for l in (10, 25, 50, 75, 90)
                   if np.nanmin(C) < l < np.nanmax(C)]
        if livelli:
            contorni = asse.contour(lon, lat, C, levels=livelli,
                                    colors="#26352d", linewidths=0.9,
                                    alpha=0.48, zorder=8)
            asse.clabel(contorni, fmt="%d%%", fontsize=9, inline=True,
                        inline_spacing=5)

    # il rilievo, molto tenue: con le strade sopra, di piu' sarebbe confuso
    if np.isfinite(Q).any():
        rilievo = asse.contour(lon, lat, Q, levels=[900, 1500],
                               colors="black", linewidths=0.35, alpha=0.16,
                               zorder=2)

    if sfondo:
        quanti = disegna_sfondo(asse, sfondo, lat, lon)
        print(f"    sfondo: {quanti} paesi etichettati, strade e confini dei parchi")
    else:
        for nome, la, lo in RIFERIMENTI:
            if lat[0] <= la <= lat[-1] and lon[0] <= lo <= lon[-1]:
                asse.plot(lo, la, "o", color="black", markersize=5,
                          markeredgecolor="white", markeredgewidth=1.0)
                asse.annotate(nome, (lo, la), fontsize=10, fontweight="bold",
                              xytext=(7, 4), textcoords="offset points")

    # Una piccola freccia nord e una scala rendono l'inquadratura leggibile
    # anche quando si guarda solo il file PNG, senza una mappa interattiva.
    larghezza = lon[-1] - lon[0]
    altezza = lat[-1] - lat[0]
    x_nord = lon[0] + larghezza * 0.035
    y_nord = lat[0] + altezza * 0.84
    asse.annotate("N", xy=(x_nord, y_nord + altezza * 0.055),
                  xytext=(x_nord, y_nord), ha="center", va="center",
                  fontsize=11, fontweight="bold", color="#17221b",
                  arrowprops=dict(arrowstyle="-|>", color="#17221b",
                                  linewidth=1.2), zorder=12)
    lat_media = (lat[0] + lat[-1]) / 2
    scala_km = 10
    delta_lon = scala_km / (111.0 * math.cos(math.radians(lat_media)))
    x_scala = lon[0] + larghezza * 0.035
    y_scala = lat[0] + altezza * 0.045
    asse.plot([x_scala, x_scala + delta_lon], [y_scala, y_scala],
              color="white", linewidth=4, solid_capstyle="butt", zorder=12)
    asse.plot([x_scala, x_scala + delta_lon], [y_scala, y_scala],
              color="#17221b", linewidth=1.4, solid_capstyle="butt", zorder=13)
    asse.text(x_scala + delta_lon / 2, y_scala + altezza * 0.012, "10 km",
              ha="center", va="bottom", fontsize=8.5, color="#17221b",
              bbox=dict(facecolor="white", alpha=0.78, edgecolor="none",
                        pad=1.5), zorder=13)

    mediana = quantili[len(quantili) // 2] if quantili else float("nan")
    migliore = np.nanmax(C) if np.isfinite(C).any() else float("nan")
    asse.set_title(
        f"{bersaglio.capitalize()}  ·  {giorno.day} {MESI[giorno.month]} "
        f"{giorno.year}\n"
        f"percentile: meglio di quante giornate della stagione\n"
        f"50% = la giornata tipica ({mediana:.2f}x)  ·  "
        f"oggi il massimo in zona e' il {migliore:.0f}esimo percentile",
        fontsize=13, pad=14)
    asse.set_xlabel("longitudine", fontsize=10)
    asse.set_ylabel("latitudine", fontsize=10)
    asse.grid(alpha=0.10, linewidth=0.4, zorder=0)
    asse.set_xlim(lon[0], lon[-1])
    asse.set_ylim(lat[0], lat[-1])

    barra = figura.colorbar(immagine, ax=asse, pad=0.015, shrink=0.82)
    barra.set_label("percentile delle giornate di stagione", fontsize=10)
    barra.set_ticks([0, 10, 25, 50, 75, 90, 100])

    figura.tight_layout()
    figura.savefig(percorso, dpi=dpi)
    plt.close(figura)
    print(f"  salvata {percorso}  ({dpi} punti per pollice)")


def disegna_html(lat, lon, percentile, moltiplicatore, pioggia, quota,
                 bersaglio, giorno, percorso, quantili):
    """Mappa Leaflet con superficie continua e valori al passaggio del mouse.

    Il canvas viene ricostruito interpolando la stessa griglia usata dal PNG:
    non ci sono riquadri visibili. Il tooltip riporta il punto geografico
    esatto sotto il mouse e i valori interpolati della superficie.
    """
    celle = []
    for la in lat:
        for lo in lon:
            chiave = (la, lo)
            valore_pioggia = pioggia.get(chiave)
            valore_moltiplicatore = moltiplicatore.get(chiave)
            valore_percentile = percentile.get(chiave)
            if valore_pioggia is None:
                stato = "meteo non scaricato"
            elif valore_moltiplicatore is None or valore_percentile is None:
                stato = "superficie senza copertura"
            else:
                stato = "ok"
            celle.append({
                "lat": la,
                "lon": lo,
                "pioggia": round(float(valore_pioggia), 2)
                           if valore_pioggia is not None else None,
                "moltiplicatore": round(float(valore_moltiplicatore), 3)
                                  if valore_moltiplicatore is not None else None,
                "percentile": round(float(valore_percentile), 2)
                              if valore_percentile is not None else None,
                "quota": round(float(quota[chiave]), 0)
                         if chiave in quota else None,
                "stato": stato,
            })

    riferimento = [
        {"nome": nome, "lat": la, "lon": lo}
        for nome, la, lo in RIFERIMENTI
        if lat[0] <= la <= lat[-1] and lon[0] <= lo <= lon[-1]
    ]
    dati = {
        "celle": celle,
        "lat": lat,
        "lon": lon,
        "riferimenti": riferimento,
        "giorno": giorno.isoformat(),
        "bersaglio": bersaglio,
        "finestra": "pioggia pesata, picco 12-16 giorni prima",
    }
    dati_json = json.dumps(dati, ensure_ascii=False)
    passo_lat = (lat[1] - lat[0]) if len(lat) > 1 else 0.02
    passo_lon = (lon[1] - lon[0]) if len(lon) > 1 else 0.02

    pagina = r'''<!doctype html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>''' + bersaglio.capitalize() + " · " + giorno.isoformat() + r'''</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
  <style>
    html, body { height: 100%; margin: 0; }
    body { font-family: system-ui, -apple-system, sans-serif; background: #f4f1eb; }
    #mappa { height: 100%; min-height: 680px; }
    .titolo { position: absolute; z-index: 1000; top: 12px; left: 58px;
      background: rgba(255,255,255,.95); padding: 9px 13px; border-radius: 5px;
      box-shadow: 0 1px 5px rgba(0,0,0,.25); font-size: 17px; font-weight: 650; }
    .titolo small { display: block; margin-top: 3px; color: #555; font-size: 11px; font-weight: 400; }
    .legenda, .diagnostica { background: rgba(255,255,255,.94); padding: 8px 10px;
      border-radius: 4px; box-shadow: 0 1px 4px rgba(0,0,0,.2); font-size: 11px; }
    .etichetta-luogo { background: rgba(255,255,255,.82); border: 0; box-shadow: none;
      color: #20252b; font-size: 12px; font-weight: 600; padding: 2px 4px; }
    .etichetta-luogo:before { display: none; }
    .campione { display: inline-block; width: 16px; height: 10px; margin-right: 4px; border: 1px solid #777; }
    .diagnostica { max-width: 330px; line-height: 1.4; }
    .mancante { color: #555; }
  </style>
</head>
<body>
  <div class="titolo">''' + bersaglio.capitalize() + " · " + giorno.strftime("%d %B %Y") + r'''
    <small>Passa il mouse sulla superficie continua per coordinate e valori interpolati · trascina per spostarti · zoom per i dettagli</small>
  </div>
  <div id="mappa"></div>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script>
    const dati = ''' + dati_json + r''';
    const passoLat = ''' + str(passo_lat) + r''';
    const passoLon = ''' + str(passo_lon) + r''';
    const mappa = L.map('mappa', { preferCanvas: true });
    const celle = dati.celle;
    const lat = dati.lat;
    const lon = dati.lon;
    const bounds = L.latLngBounds([[lat[0] - passoLat / 2, lon[0] - passoLon / 2],
                                   [lat[lat.length - 1] + passoLat / 2,
                                    lon[lon.length - 1] + passoLon / 2]]);
    // La finestra del browser e' molto piu' larga che alta: fitBounds da solo
    // lascerebbe la Marsica come un piccolo rettangolo. Questo zoom la rende
    // il soggetto principale, lasciando comunque contesto geografico.
    mappa.setView([42.02, 13.47], 11);
    mappa.setMaxBounds(bounds.pad(0.65));
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).addTo(mappa);

    function rgb(hex) {
      return [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)];
    }
    // Interpolazione dei colori in tre tappe, vicina alla RdYlGn usata nel PNG.
    const palette = [
      [0,   rgb('#b2182b')], [25, rgb('#ef8a62')], [50, rgb('#fee08b')],
      [75,  rgb('#a6d96a')], [100, rgb('#1a9850')]
    ];
    function colore(percentile) {
      let i = 0;
      while (i < palette.length - 2 && percentile > palette[i + 1][0]) i++;
      const a = palette[i], b = palette[i + 1];
      const t = Math.max(0, Math.min(1, (percentile - a[0]) / (b[0] - a[0])));
      const c = a[1].map((v, j) => Math.round(v + (b[1][j] - v) * t));
      return '#' + c.map(v => v.toString(16).padStart(2, '0')).join('');
    }
    function dato(riga, colonna) {
      return celle[riga * lon.length + colonna];
    }

    // Ricostruisce una superficie raster continua dal modello, senza bordi
    // delle celle. Un'immagine piu' grande della griglia evita pixel visibili.
    const canvas = document.createElement('canvas');
    const W = 900, H = Math.max(600, Math.round(W * (lat.length / lon.length)));
    canvas.width = W; canvas.height = H;
    const ctx = canvas.getContext('2d');
    const pixels = ctx.createImageData(W, H);
    function interpolato(latitudine, longitudine, campo) {
      let x = (longitudine - lon[0]) / (lon[lon.length - 1] - lon[0]) * (lon.length - 1);
      let y = (latitudine - lat[0]) / (lat[lat.length - 1] - lat[0]) * (lat.length - 1);
      x = Math.max(0, Math.min(lon.length - 1, x));
      y = Math.max(0, Math.min(lat.length - 1, y));
      const x0 = Math.min(lon.length - 2, Math.floor(x)), x1 = x0 + 1;
      const y0 = Math.min(lat.length - 2, Math.floor(y)), y1 = y0 + 1;
      const fx = x - x0, fy = y - y0;
      const a = dato(y0, x0)[campo], b = dato(y0, x1)[campo];
      const c = dato(y1, x0)[campo], d = dato(y1, x1)[campo];
      if ([a, b, c, d].some(v => v === null)) return null;
      return a * (1 - fx) * (1 - fy) + b * fx * (1 - fy) +
             c * (1 - fx) * fy + d * fx * fy;
    }
    for (let py = 0; py < H; py++) {
      const la = lat[lat.length - 1] - (py / (H - 1)) * (lat[lat.length - 1] - lat[0]);
      for (let px = 0; px < W; px++) {
        const lo = lon[0] + (px / (W - 1)) * (lon[lon.length - 1] - lon[0]);
        const p = interpolato(la, lo, 'percentile');
        const offset = (py * W + px) * 4;
        if (p === null) { pixels.data[offset + 3] = 0; continue; }
        const c = rgb(colore(p));
        pixels.data[offset] = c[0]; pixels.data[offset + 1] = c[1];
        pixels.data[offset + 2] = c[2]; pixels.data[offset + 3] = 205;
      }
    }
    ctx.putImageData(pixels, 0, 0);
    const superficie = L.imageOverlay(canvas.toDataURL('image/png'), bounds,
      { opacity: 0.82, interactive: false }).addTo(mappa);

    function tooltip(latitudine, longitudine) {
      const p = interpolato(latitudine, longitudine, 'percentile');
      const m = interpolato(latitudine, longitudine, 'moltiplicatore');
      const r = interpolato(latitudine, longitudine, 'pioggia');
      const q = interpolato(latitudine, longitudine, 'quota');
      if (p === null || m === null) return '<strong>Dati mancanti</strong>' +
        '<br>Latitudine: ' + latitudine.toFixed(5) + ' N' +
        '<br>Longitudine: ' + longitudine.toFixed(5) + ' E';
      return '<strong>Lat ' + latitudine.toFixed(5) + ' N · Lon ' + longitudine.toFixed(5) + ' E</strong>' +
        '<br>Percentile: <b>' + p.toFixed(1) + '%</b>' +
        '<br>Moltiplicatore: ' + m.toFixed(2) + '×' +
        '<br>Pioggia pesata: ' + (r === null ? 'n.d.' : r.toFixed(1) + ' mm') +
        '<br>Quota: ' + (q === null ? 'n.d.' : q.toFixed(0) + ' m') +
        '<br><small>valori interpolati sulla superficie</small>';
    }

    const popup = L.popup({ closeButton: false, autoPan: false, offset: [0, -8] });
    mappa.on('mousemove', e => {
      if (!bounds.contains(e.latlng)) { popup.remove(); return; }
      popup.setLatLng(e.latlng).setContent(tooltip(e.latlng.lat, e.latlng.lng)).openOn(mappa);
    });
    mappa.on('mouseout', () => popup.remove());

    const luoghi = L.layerGroup().addTo(mappa);
    dati.riferimenti.forEach(p => {
      L.circleMarker([p.lat, p.lon], { radius: 4, color: '#111', fillColor: '#fff',
        fillOpacity: 1, weight: 1.4 }).bindTooltip(p.nome, { permanent: true,
        direction: 'right', className: 'etichetta-luogo', offset: [6, 0] }).addTo(luoghi);
    });
    L.control.layers(null, { 'Heatmap continuo': superficie,
      'Luoghi principali': luoghi }, { collapsed: false }).addTo(mappa);

    const legenda = L.control({ position: 'bottomright' });
    legenda.onAdd = function() {
      const div = L.DomUtil.create('div', 'legenda');
      div.innerHTML = '<b>Percentile</b><br>' +
        '<span class="campione" style="background:#d73027"></span>0–25% &nbsp;' +
        '<span class="campione" style="background:#fee08b"></span>50% &nbsp;' +
        '<span class="campione" style="background:#1a9850"></span>75–100%';
      return div;
    };
    legenda.addTo(mappa);

    const diagnostica = L.control({ position: 'bottomleft' });
    diagnostica.onAdd = function() {
      const div = L.DomUtil.create('div', 'diagnostica');
      const meteo = celle.filter(c => c.stato === 'meteo non scaricato').length;
      const senzaCopertura = celle.filter(c => c.stato === 'superficie senza copertura').length;
      div.innerHTML = '<b>Diagnostica</b><br>' +
        'Celle valide: ' + (celle.length - meteo - senzaCopertura) + '<br>' +
        '<span class="mancante">Meteo non scaricato: ' + meteo + '<br>' +
        'Superficie senza copertura: ' + senzaCopertura + '</span>';
      return div;
    };
    diagnostica.addTo(mappa);
    L.control.scale({ imperial: false, position: 'bottomleft' }).addTo(mappa);
  </script>
</body>
</html>
'''
    with open(percorso, "w", encoding="utf-8") as file_uscita:
        file_uscita.write(pagina)
    print(f"  salvata {percorso}")


def disegna_html_interattivo(lat, lon, giornaliere, quota, superficie,
                             giorno_base, percorso):
    """Una sola mappa per entrambi i funghi e per i prossimi otto giorni."""
    celle = [(la, lo) for la in lat for lo in lon]
    quote = [round(float(quota[(la, lo)]), 0) if (la, lo) in quota else None
             for la, lo in celle]
    giorni = []

    # Fino a +9: le date future della finestra sono coperte dalle previsioni
    # (a +9 pesano il 15%, tutte entro 6 giorni, dove le previsioni di
    # pioggia sono ancora affidabili). Oltre, la quota di previsione
    # crescerebbe e il punteggio non sarebbe piu' una misura.
    oggi = oggi_locale()
    peso_totale_finestra = sum(p for p in superficie["pesi_pioggia"] if p > 0)
    for avanti in range(10):
        giorno = giorno_base + datetime.timedelta(days=avanti)
        piogge = []
        for chiave in celle:
            valore = somma_pesata(giornaliere.get(chiave, {}), giorno,
                                  superficie["pesi_pioggia"])
            piogge.append(round(float(valore), 2) if valore is not None else None)

        bersagli = {}
        for bersaglio in ("porcini", "mazze"):
            quantili = superficie["bersagli"][bersaglio].get(
                "quantili_stagione", [])
            moltiplicatori = []
            percentili = []
            for pioggia in piogge:
                valore = (leggi_superficie(
                    superficie, bersaglio, giorno.timetuple().tm_yday, pioggia)
                    if pioggia is not None else None)
                percentuale = percentile_di(valore, quantili)
                moltiplicatori.append(
                    round(float(valore), 3) if valore is not None else None)
                percentili.append(
                    round(float(percentuale), 2)
                    if percentuale is not None else None)
            validi = [v for v in percentili if v is not None]
            bersagli[bersaglio] = {
                "moltiplicatore": moltiplicatori,
                "percentile": percentili,
                "validi": len(validi),
                "minimo": round(min(validi), 1) if validi else None,
                "massimo": round(max(validi), 1) if validi else None,
            }

        # quanta parte del peso della finestra cade su date ancora future,
        # cioe' su pioggia prevista e non misurata: e' uguale per tutte le
        # celle e la pagina la mostra accanto alla data
        peso_previsto = sum(
            p for i, p in enumerate(superficie["pesi_pioggia"])
            if p > 0 and giorno - datetime.timedelta(days=i) > oggi)
        giorni.append({
            "avanti": avanti,
            "data": giorno.isoformat(),
            "previsione": round(100 * peso_previsto / peso_totale_finestra),
            "pioggia": piogge,
            "bersagli": bersagli,
        })

    riferimenti = [
        {"nome": nome, "lat": la, "lon": lo}
        for nome, la, lo in RIFERIMENTI
        if lat[0] <= la <= lat[-1] and lon[0] <= lo <= lon[-1]
    ]
    passo_lat = (lat[1] - lat[0]) if len(lat) > 1 else 0.02
    passo_lon = (lon[1] - lon[0]) if len(lon) > 1 else 0.02
    dati = {
        "lat": lat,
        "lon": lon,
        "quota": quote,
        "giorni": giorni,
        "riferimenti": riferimenti,
        "generata": datetime.datetime.now(
            ZoneInfo("Europe/Rome")).isoformat(timespec="minutes"),
        "finestra": "pioggia pesata, picco 12-16 giorni prima",
    }
    dati_json = json.dumps(dati, ensure_ascii=False, separators=(",", ":"))
    foreste_json = "null"
    foreste_immagine_json = "null"
    if os.path.exists(FORESTE_IMMAGINE) and os.path.exists(FORESTE_METADATI):
        with open(FORESTE_METADATI, encoding="utf-8") as file_foreste:
            foreste = json.load(file_foreste)
        with open(FORESTE_IMMAGINE, "rb") as file_foreste:
            immagine_base64 = base64.b64encode(file_foreste.read()).decode("ascii")
        foreste_json = json.dumps(foreste, ensure_ascii=False,
                                  separators=(",", ":"))
        foreste_immagine_json = json.dumps(
            "data:image/png;base64," + immagine_base64)
    else:
        print("  carta forestale locale non disponibile: "
              "lancia aggiorna_foreste.py")

    pagina = r'''<!doctype html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Mushitor · Marsica</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
  <style>
    :root { color-scheme: light; --ink:#18211b; --cream:#fbfaf6; --green:#245a3c; }
    * { box-sizing: border-box; }
    html, body, #mappa { height:100%; width:100%; margin:0; }
    body { overflow:hidden; font-family:Inter,ui-sans-serif,system-ui,-apple-system,sans-serif; color:var(--ink); }
    #mappa { background:#dce6dc; }
    .pannello { position:absolute; z-index:1000; top:14px; left:58px; width:min(680px,calc(100vw - 76px));
      padding:13px 15px 12px; border:1px solid rgba(24,33,27,.13); border-radius:12px;
      background:rgba(251,250,246,.96); box-shadow:0 7px 24px rgba(21,38,27,.22); backdrop-filter:blur(8px); }
    .testata { display:flex; align-items:baseline; justify-content:space-between; gap:12px; margin-bottom:10px; }
    h1 { margin:0; font-family:Georgia,serif; font-size:21px; line-height:1; letter-spacing:-.2px; }
    #data-scelta { color:#526057; font-size:13px; font-weight:650; white-space:nowrap; }
    .riga { display:grid; grid-template-columns:210px 1fr; align-items:center; gap:15px; }
    .specie { display:grid; grid-template-columns:1fr 1fr; gap:5px; padding:4px; border-radius:9px; background:#e9ece6; }
    .specie button { appearance:none; border:0; border-radius:7px; padding:8px 10px; cursor:pointer;
      background:transparent; color:#4d5850; font:700 12px/1 system-ui,sans-serif; transition:.15s ease; }
    .specie button[aria-pressed="true"] { background:white; color:#143e29; box-shadow:0 1px 5px rgba(0,0,0,.16); }
    .giorni { min-width:0; display:grid; grid-template-columns:auto 1fr; column-gap:9px; align-items:center; }
    .tasto-play { width:28px; height:28px; display:flex; align-items:center; justify-content:center; padding:0;
      border:0; border-radius:50%; background:#e9ece6; color:#2c5b40; cursor:pointer; transition:.15s; }
    .tasto-play[aria-pressed="true"] { background:var(--green); color:#fff; }
    .tasto-play .icona-pausa { display:none; }
    .tasto-play[aria-pressed="true"] .icona-play { display:none; }
    .tasto-play[aria-pressed="true"] .icona-pausa { display:block; }
    #giorno { width:100%; margin:0; accent-color:var(--green); cursor:pointer; }
    .tacche { grid-column:2; display:flex; justify-content:space-between; padding:2px 2px 0; color:#647068; font-size:10px; }
    .tacche .parziale { color:#b07a2a; }
    .stato { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px; margin-top:8px; color:#58645c; font-size:11px; }
    #aggiornata { color:#6b776f; white-space:nowrap; }
    #riepilogo { font-weight:650; color:#34453a; }
    .base { display:flex; align-items:center; gap:3px; padding:3px; border-radius:8px; background:#e9ece6; }
    .base span { padding:0 5px 0 3px; color:#59645d; font-weight:650; }
    .base button { appearance:none; border:0; border-radius:6px; padding:5px 8px; cursor:pointer;
      background:transparent; color:#4d5850; font:700 11px/1 system-ui,sans-serif; }
    .base button[aria-pressed="true"] { background:white; color:#143e29; box-shadow:0 1px 4px rgba(0,0,0,.15); }
    .toggle-alberi { position:relative; display:flex; align-items:center; gap:6px; border:0; border-radius:8px; padding:6px 9px;
      cursor:pointer; background:#e9ece6; color:#4d5850; font:700 11px/1 system-ui,sans-serif; }
    .toggle-alberi::before { content:''; flex:none; width:25px; height:14px; border-radius:9px; background:#aeb6b0;
      box-shadow:inset 0 0 0 1px rgba(0,0,0,.08); transition:.15s; }
    /* Il pomello e' ancorato alla pillola (il bottone e' il riferimento):
       a riposo 2px dal bordo sinistro, attivo 2px da quello destro. */
    .toggle-alberi::after { content:''; position:absolute; left:11px; top:50%; margin-top:-5px;
      width:10px; height:10px; border-radius:50%;
      background:white; box-shadow:0 1px 3px rgba(0,0,0,.25); transition:.15s; }
    .toggle-alberi[aria-pressed="true"] { color:#143e29; background:#dce9df; }
    .toggle-alberi[aria-pressed="true"]::before { background:#2e7049; }
    .toggle-alberi[aria-pressed="true"]::after { transform:translateX(11px); }
    /* L'occhio vive fuori dai pannelli che nasconde (sotto lo zoom, come
       controllo Leaflet): deve restare raggiungibile anche a vista pulita. */
    .tasto-occhio { width:34px; height:34px; display:flex; align-items:center; justify-content:center; padding:0;
      border:1px solid rgba(24,33,27,.2); border-radius:9px; background:rgba(251,250,246,.96);
      color:#34453a; cursor:pointer; box-shadow:0 2px 8px rgba(20,36,25,.25); }
    .tasto-occhio .occhio-chiuso { display:none; }
    .tasto-occhio[aria-pressed="true"] .occhio-aperto { display:none; }
    .tasto-occhio[aria-pressed="true"] .occhio-chiuso { display:block; }
    body.senza-legende .pannello, body.senza-legende .legenda, body.senza-legende .lettura { display:none; }
    .tasto-piu { position:absolute; z-index:1100; right:14px; bottom:152px; width:48px; height:48px;
      display:flex; align-items:center; justify-content:center; border:0; border-radius:50%;
      background:var(--green); color:#fff;
      cursor:pointer; box-shadow:0 5px 16px rgba(20,36,25,.4); transition:transform .15s, background .15s; }
    .tasto-piu[aria-pressed="true"] { background:#b3402e; transform:rotate(45deg); }
    body.modo-aggiunta .leaflet-container { cursor:crosshair; }
    .popup-ritrovamento { font-size:12px; line-height:1.45; }
    .popup-ritrovamento img { display:block; max-width:220px; border-radius:7px; margin-top:6px; }
    .popup-ritrovamento .elimina { display:block; appearance:none; border:0; border-radius:6px; margin-top:8px;
      padding:5px 9px; cursor:pointer; background:#f3ded9; color:#8c2114; font:700 11px/1 system-ui,sans-serif; }
    .modale { position:absolute; inset:0; z-index:1300; display:none; align-items:center; justify-content:center;
      background:rgba(24,33,27,.45); }
    .modale.aperta { display:flex; }
    .scheda { display:flex; flex-direction:column; gap:10px; width:min(340px,92vw); max-height:88vh; overflow:auto;
      background:var(--cream); border-radius:12px; padding:16px 18px 14px; box-shadow:0 14px 44px rgba(0,0,0,.4); }
    .scheda h2 { margin:0; font-family:Georgia,serif; font-size:17px; }
    .scheda .coordinate { margin:0; color:#526057; font-weight:650; font-size:12px; }
    .scheda label { display:flex; flex-direction:column; gap:4px; font-weight:650; color:#34453a; font-size:12px; }
    .scheda input, .scheda textarea { font:400 13px/1.4 system-ui,sans-serif; padding:7px 9px;
      border:1px solid #c6cdc7; border-radius:7px; background:#fff; }
    .scheda textarea { resize:vertical; }
    .scheda .azioni { display:flex; justify-content:flex-end; gap:8px; margin-top:2px; }
    .scheda .azioni button { appearance:none; border:0; border-radius:7px; padding:8px 13px; cursor:pointer;
      font:700 12px/1 system-ui,sans-serif; }
    .scheda .azioni .annulla { background:#e9ece6; color:#4d5850; }
    .scheda .azioni .salva { background:var(--green); color:#fff; }
    .legenda { position:absolute; z-index:1000; right:14px; bottom:23px; width:230px; padding:10px 12px;
      border-radius:10px; background:rgba(251,250,246,.94); box-shadow:0 3px 16px rgba(20,36,25,.18); font-size:11px; }
    .legenda b { display:block; margin-bottom:6px; }
    .fascia { display:flex; align-items:center; gap:7px; margin-top:4px; color:#3c463f; }
    .tacca { width:22px; height:12px; border-radius:3px; flex:none; box-shadow:inset 0 0 0 1px rgba(0,0,0,.12); }
    .lettura { position:absolute; z-index:1000; left:14px; bottom:24px; min-width:270px; padding:9px 11px;
      border-radius:9px; background:rgba(251,250,246,.94); box-shadow:0 3px 16px rgba(20,36,25,.18);
      font-size:12px; line-height:1.42; pointer-events:none; }
    .lettura .coord { font-weight:750; }
    .lettura .vuoto { color:#647068; }
    .toast { position:absolute; z-index:1200; left:50%; bottom:96px; transform:translate(-50%,8px);
      background:rgba(24,33,27,.93); color:#f2f5f1; padding:10px 16px; border-radius:9px;
      font-size:13px; font-weight:650; text-align:center; max-width:86vw;
      box-shadow:0 6px 20px rgba(0,0,0,.3); opacity:0; pointer-events:none;
      transition:opacity .25s, transform .25s; }
    .toast.visibile { opacity:1; transform:translate(-50%,0); }
    .etichetta-luogo { background:rgba(255,255,255,.87); border:0; box-shadow:0 1px 3px rgba(0,0,0,.18);
      color:#1f2922; font-size:11px; font-weight:750; padding:2px 5px; }
    .etichetta-luogo:before { display:none; }
    .leaflet-control-layers { margin-top:138px !important; }
    .leaflet-image-layer { image-rendering:auto; }
    @media (max-width:700px) {
      .pannello { top:10px; left:48px; width:calc(100vw - 58px); padding:11px; }
      .testata { margin-bottom:8px; align-items:flex-start; } h1 { font-size:18px; }
      #data-scelta { white-space:normal; text-align:right; line-height:1.25; }
      .riga { grid-template-columns:1fr; gap:8px; }
      .stato { flex-wrap:wrap; }
      .stato .nota-modello { display:none; }
      /* bersagli tattili piu' grandi: le dita non sono un puntatore */
      .specie button { padding:12px 10px; }
      .base button { padding:9px 11px; }
      .toggle-alberi { padding:9px 9px; }
      .tasto-play { width:34px; height:34px; }
      #giorno { height:30px; }
      .legenda { right:8px; bottom:20px; width:180px; font-size:10px; }
      .lettura { left:8px; bottom:84px; min-width:0; max-width:250px; font-size:11px; }
      .tasto-piu { right:10px; bottom:150px; }
      .toast { bottom:160px; }
      .leaflet-control-layers { display:none; }
    }
  </style>
</head>
<body data-giorno="0" data-specie="porcini" data-rendered="false">
  <div id="mappa"></div>
  <section class="pannello" aria-label="Controlli della previsione">
    <div class="testata"><h1>Mushitor · Marsica</h1><span id="data-scelta"></span></div>
    <div class="riga">
      <div class="specie" role="group" aria-label="Specie">
        <button id="specie-porcini" data-specie="porcini" aria-pressed="true">Porcini</button>
        <button id="specie-mazze" data-specie="mazze" aria-pressed="false">Macrolepiota</button>
      </div>
      <div class="giorni">
        <button class="tasto-play" id="tasto-play" aria-pressed="false" title="Riproduci l'evoluzione dei percentili" aria-label="Riproduci l'evoluzione dei percentili"><svg class="icona-play" viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M6 4l14 8-14 8z"/></svg><svg class="icona-pausa" viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M5 4h4v16H5zM15 4h4v16h-4z"/></svg></button>
        <input id="giorno" type="range" min="0" max="9" step="1" value="0" aria-label="Giorni avanti">
        <div class="tacche"><span>oggi</span><span>+1</span><span>+2</span><span>+3</span><span>+4</span><span>+5</span><span>+6</span><span>+7</span><span class="parziale">+8</span><span class="parziale">+9</span></div>
      </div>
    </div>
    <div class="stato">
      <div class="base" role="group" aria-label="Vista della mappa"><span>Vista</span>
        <button id="base-mappa" data-base="mappa" aria-pressed="true">Mappa</button>
        <button id="base-satellite" data-base="satellite" aria-pressed="false">Satellite</button>
      </div>
      <button class="toggle-alberi" id="toggle-punteggio" aria-pressed="true">Percentili</button>
      <button class="toggle-alberi" id="toggle-alberi" aria-pressed="false">Specie arboree</button>
      <span class="nota-modello">Pioggia pesata · picco 12–16 giorni prima</span>
      <span id="aggiornata"></span>
      <span id="riepilogo">Calcolo…</span>
    </div>
  </section>
  <div class="lettura" id="lettura"><span class="vuoto">Passa il mouse sulla superficie per coordinate e valori esatti. Un clic copia le coordinate; col tasto + segni un ritrovamento.</span></div>
  <div class="toast" id="toast" role="status" aria-live="polite"></div>
  <div class="legenda"><b>Percentile stagionale</b>
    <div class="fascia"><span class="tacca" style="background:#006837"></span>90–100 · eccezionale</div>
    <div class="fascia"><span class="tacca" style="background:#91cf60"></span>75–90 · da andarci</div>
    <div class="fascia"><span class="tacca" style="background:#fee08b"></span>50–75 · sopra la tipica</div>
    <div class="fascia"><span class="tacca" style="background:#ef6548"></span>25–50 · sotto la tipica</div>
    <div class="fascia"><span class="tacca" style="background:#a50026"></span>0–25 · da evitare</div>
  </div>
  <button class="tasto-piu" id="tasto-piu" aria-pressed="false" title="Registra un ritrovamento" aria-label="Registra un ritrovamento"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg></button>
  <div class="modale" id="modale-ritrovamento" role="dialog" aria-modal="true" aria-labelledby="titolo-scheda">
    <form class="scheda" id="scheda-ritrovamento">
      <h2 id="titolo-scheda">🍄 Nuovo ritrovamento</h2>
      <p class="coordinate" id="scheda-coordinate"></p>
      <label>Data del ritrovamento<input type="date" id="campo-data" required></label>
      <label>Descrizione<textarea id="campo-descrizione" rows="3" placeholder="Specie, quantita', note sul posto…"></textarea></label>
      <label>Foto (facoltativa)<input type="file" id="campo-foto" accept="image/*"></label>
      <div class="azioni">
        <button type="button" class="annulla" id="annulla-ritrovamento">Annulla</button>
        <button type="submit" class="salva">Salva</button>
      </div>
    </form>
  </div>

  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script>
    const dati = ''' + dati_json + r''';
    const datiForeste = ''' + foreste_json + r''';
    const immagineForesteUrl = ''' + foreste_immagine_json + r''';
    const passoLat = ''' + str(passo_lat) + r''';
    const passoLon = ''' + str(passo_lon) + r''';
    const lat = dati.lat, lon = dati.lon;
    const nomi = { porcini:'Porcini', mazze:'Macrolepiota' };
    const parametri = new URLSearchParams(location.search);
    let giornoScelto = Math.max(0, Math.min(9, Number(parametri.get('giorno')) || 0));
    let specieScelta = parametri.get('specie') === 'mazze' ? 'mazze' : 'porcini';
    let baseScelta = parametri.get('base') === 'satellite' ? 'satellite' : 'mappa';
    let alberiVisibili = parametri.get('alberi') === '1';
    let punteggioVisibile = parametri.get('punteggio') !== '0';
    let legendeNascoste = parametri.get('legende') === '0';
    let ultimoPunto = null;
    let tokenRender = 0, superficie = null;
    const cache = new Map();
    const bounds = L.latLngBounds([[lat[0] - passoLat/2, lon[0] - passoLon/2],
      [lat[lat.length-1] + passoLat/2, lon[lon.length-1] + passoLon/2]]);

    const mappa = L.map('mappa', { preferCanvas:true, zoomControl:true });
    mappa.setView([42.00, 13.48], 11);
    mappa.setMaxBounds(bounds.pad(.55));
    const baseMappa = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom:19, attribution:'&copy; OpenStreetMap contributors'
    });
    const baseSatellite = L.tileLayer(
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
        maxZoom:19,
        attribution:'Tiles &copy; Esri — Source: Esri, Maxar, Earthstar Geographics and contributors'
      });
    mappa.createPane('foreste');
    mappa.getPane('foreste').style.zIndex = 390;
    mappa.getPane('foreste').style.pointerEvents = 'none';
    const baseForeste = datiForeste ? L.imageOverlay(immagineForesteUrl, datiForeste.bounds, {
      pane:'foreste', opacity:.82, interactive:false,
      attribution:'Carta tipologico-forestale &copy; Regione Abruzzo'
    }) : null;
    const canvasForeste=document.createElement('canvas');
    const contestoForeste=canvasForeste.getContext('2d',{willReadFrequently:true});
    let forestePronte=false;
    if (datiForeste) {
      canvasForeste.width=datiForeste.larghezza; canvasForeste.height=datiForeste.altezza;
      const sorgenteForeste=new Image();
      sorgenteForeste.onload=() => {
        contestoForeste.drawImage(sorgenteForeste,0,0);
        forestePronte=true;
        if (ultimoPunto && alberiVisibili) mostraValori({latlng:ultimoPunto});
      };
      sorgenteForeste.src=immagineForesteUrl;
    }
    (baseScelta === 'satellite' ? baseSatellite : baseMappa).addTo(mappa);
    mappa.createPane('etichette');
    mappa.getPane('etichette').style.zIndex = 430;
    mappa.getPane('etichette').style.pointerEvents = 'none';
    L.tileLayer('https://{s}.basemaps.cartocdn.com/light_only_labels/{z}/{x}/{y}{r}.png', {
      pane:'etichette', maxZoom:20, opacity:.92,
      attribution:'&copy; OpenStreetMap &copy; CARTO'
    }).addTo(mappa);

    const luoghi = L.layerGroup().addTo(mappa);
    dati.riferimenti.forEach(p => L.circleMarker([p.lat,p.lon], {
      radius:4, color:'#111', fillColor:'#fff', fillOpacity:1, weight:1.5
    }).bindTooltip(p.nome, { permanent:true, direction:'right',
      className:'etichetta-luogo', offset:[6,0] }).addTo(luoghi));

    // Fasce discrete, non un gradiente: con AUC ~0.63 il modello non
    // distingue differenze piu' fini di cosi', e il colore non deve
    // suggerire il contrario. Il valore esatto resta nel riquadro di lettura.
    const fasce = [[25,'#a50026'],[50,'#ef6548'],[75,'#fee08b'],[90,'#91cf60'],[Infinity,'#006837']];
    function rgb(hex) { return [1,3,5].map(i => parseInt(hex.slice(i,i+2),16)); }
    function colore(v) {
      for (const coppia of fasce) if (v < coppia[0]) return rgb(coppia[1]);
      return rgb(fasce[fasce.length-1][1]);
    }
    function interpolato(la,lo,campo) {
      let x=(lo-lon[0])/(lon[lon.length-1]-lon[0])*(lon.length-1);
      let y=(la-lat[0])/(lat[lat.length-1]-lat[0])*(lat.length-1);
      if (!Number.isFinite(x)||!Number.isFinite(y)||x<0||y<0||x>lon.length-1||y>lat.length-1) return null;
      const x0=Math.min(lon.length-2,Math.floor(x)), y0=Math.min(lat.length-2,Math.floor(y));
      const x1=x0+1, y1=y0+1, fx=x-x0, fy=y-y0, n=lon.length;
      const a=campo[y0*n+x0], b=campo[y0*n+x1], c=campo[y1*n+x0], d=campo[y1*n+x1];
      if ([a,b,c,d].some(v => v===null || v===undefined)) return null;
      return a*(1-fx)*(1-fy)+b*fx*(1-fy)+c*(1-fx)*fy+d*fx*fy;
    }
    function campiCorrenti() {
      const g=dati.giorni[giornoScelto], b=g.bersagli[specieScelta];
      return { giorno:g, percentile:b.percentile, moltiplicatore:b.moltiplicatore,
        pioggia:g.pioggia, quota:dati.quota, statistiche:b };
    }
    function aggiornaTesti() {
      const c=campiCorrenti();
      document.getElementById('giorno').value=giornoScelto;
      document.getElementById('data-scelta').textContent=(giornoScelto===0?'Oggi · ':'+'+giornoScelto+' giorni · ')+
        new Intl.DateTimeFormat('it-IT',{weekday:'short',day:'numeric',month:'short'}).format(new Date(c.giorno.data+'T12:00:00'))+
        (c.giorno.previsione>0?' · '+c.giorno.previsione+'% previsione':'');
      const riepilogo=document.getElementById('riepilogo');
      riepilogo.textContent='max '+
        (c.statistiche.massimo===null?'n.d.':c.statistiche.massimo.toFixed(0)+'° percentile');
      riepilogo.title='Mappa aggiornata: '+new Intl.DateTimeFormat('it-IT',{
        dateStyle:'medium',timeStyle:'short'}).format(new Date(dati.generata));
      document.querySelectorAll('[data-specie]').forEach(b => b.setAttribute('aria-pressed',b.dataset.specie===specieScelta));
      document.body.dataset.giorno=String(giornoScelto);
      document.body.dataset.specie=specieScelta;
      if (ultimoPunto) mostraValori({latlng:ultimoPunto});
    }
    function applicaImmagine(url) {
      if (!superficie) {
        superficie=L.imageOverlay(url,bounds,{opacity:.70,interactive:false}).addTo(mappa);
        aggiornaStileSuperficie();
      } else superficie.setUrl(url);
      document.body.dataset.rendered='true';
    }
    function renderizza() {
      const mioToken=++tokenRender, chiave=giornoScelto+'-'+specieScelta;
      document.body.dataset.rendered='false';
      aggiornaTesti();
      if (cache.has(chiave)) { applicaImmagine(cache.get(chiave)); return; }
      const campo=campiCorrenti().percentile;
      const canvas=document.createElement('canvas'), W=900;
      const H=Math.max(620,Math.round(W*(lat[lat.length-1]-lat[0])/(lon[lon.length-1]-lon[0])));
      canvas.width=W; canvas.height=H;
      const ctx=canvas.getContext('2d'), pixels=ctx.createImageData(W,H);
      for (let py=0;py<H;py++) {
        const la=lat[lat.length-1]-(py/(H-1))*(lat[lat.length-1]-lat[0]);
        for (let px=0;px<W;px++) {
          const lo=lon[0]+(px/(W-1))*(lon[lon.length-1]-lon[0]);
          const p=interpolato(la,lo,campo), o=(py*W+px)*4;
          if (p===null) { pixels.data[o+3]=0; continue; }
          const c=colore(p); pixels.data[o]=c[0]; pixels.data[o+1]=c[1]; pixels.data[o+2]=c[2]; pixels.data[o+3]=255;
        }
      }
      ctx.putImageData(pixels,0,0);
      const url=canvas.toDataURL('image/png');
      if (mioToken!==tokenRender) return;
      cache.set(chiave,url); applicaImmagine(url);
    }
    let attesa=null;
    function programmaRender() {
      clearTimeout(attesa); document.body.dataset.rendered='false'; aggiornaTesti();
      attesa=setTimeout(renderizza,25);
    }
    function scegliGiorno(v) { giornoScelto=Math.max(0,Math.min(9,Number(v))); programmaRender(); }
    function scegliSpecie(v) { if (v!=='porcini'&&v!=='mazze') return; specieScelta=v; programmaRender(); }
    function aggiornaStileSuperficie() {
      if (!superficie?.getElement()) return;
      superficie.setOpacity(!punteggioVisibile ? 0
        : alberiVisibili ? .34 : baseScelta==='satellite' ? .56 : .70);
      superficie.getElement().style.mixBlendMode=baseScelta==='satellite' ? 'normal' : 'multiply';
    }
    function scegliBase(v) {
      if (!['mappa','satellite'].includes(v)) return;
      baseScelta=v;
      mappa.removeLayer(baseMappa); mappa.removeLayer(baseSatellite);
      if (v==='satellite') baseSatellite.addTo(mappa);
      else baseMappa.addTo(mappa);
      document.querySelectorAll('[data-base]').forEach(b => b.setAttribute('aria-pressed',b.dataset.base===baseScelta));
      document.body.dataset.base=baseScelta;
      aggiornaStileSuperficie();
    }
    function scegliAlberi(visibili) {
      alberiVisibili=Boolean(visibili) && Boolean(baseForeste);
      if (alberiVisibili) baseForeste.addTo(mappa);
      else if (baseForeste) mappa.removeLayer(baseForeste);
      document.getElementById('toggle-alberi').setAttribute('aria-pressed',String(alberiVisibili));
      document.getElementById('toggle-alberi').disabled=!baseForeste;
      document.body.dataset.alberi=String(alberiVisibili);
      aggiornaStileSuperficie();
      if (ultimoPunto) mostraValori({latlng:ultimoPunto});
    }
    // Il punteggio si spegne con un clic: sotto i colori resta la carta nuda,
    // per leggere strade e sentieri senza il velo rosso-verde.
    function scegliPunteggio(visibile) {
      punteggioVisibile=Boolean(visibile);
      document.getElementById('toggle-punteggio').setAttribute('aria-pressed',String(punteggioVisibile));
      document.body.dataset.punteggio=String(punteggioVisibile);
      aggiornaStileSuperficie();
    }
    // L'occhio spoglia la vista: via il pannello dei controlli, la legenda e
    // il riquadro di lettura, resta solo la mappa. L'occhio stesso sta fuori
    // da tutto cio' che nasconde, quindi riporta sempre indietro.
    function scegliLegende(nascoste) {
      legendeNascoste=Boolean(nascoste);
      const bottone=document.getElementById('nascondi-legende');
      if (bottone) bottone.setAttribute('aria-pressed',String(legendeNascoste));
      document.body.classList.toggle('senza-legende',legendeNascoste);
    }
    const controlloLegende=L.control({position:'topleft'});
    controlloLegende.onAdd=function() {
      const bottone=L.DomUtil.create('button','tasto-occhio');
      bottone.id='nascondi-legende'; bottone.type='button';
      bottone.title='Mostra o nascondi pannelli e legende';
      bottone.setAttribute('aria-label','Mostra o nascondi pannelli e legende');
      bottone.setAttribute('aria-pressed','false');
      bottone.innerHTML='<svg class="occhio-aperto" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/><circle cx="12" cy="12" r="3"/></svg>'+
        '<svg class="occhio-chiuso" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
      L.DomEvent.disableClickPropagation(bottone);
      bottone.addEventListener('click',() => scegliLegende(!legendeNascoste));
      return bottone;
    };
    controlloLegende.addTo(mappa);
    // Il play scorre i giorni in ciclo: si vede l'evoluzione dei percentili
    // senza trascinare il cursore. Dopo il primo giro i raster sono tutti in
    // cache, quindi l'animazione diventa fluida. Toccare il cursore a mano
    // riprende il controllo e ferma la riproduzione.
    let riproduzione=null;
    function fermaRiproduzione() {
      if (!riproduzione) return;
      clearInterval(riproduzione); riproduzione=null;
      document.getElementById('tasto-play').setAttribute('aria-pressed','false');
    }
    function avviaRiproduzione() {
      if (riproduzione) return;
      document.getElementById('tasto-play').setAttribute('aria-pressed','true');
      if (giornoScelto>=9) scegliGiorno(0);
      riproduzione=setInterval(() => scegliGiorno(giornoScelto>=9 ? 0 : giornoScelto+1),900);
    }
    document.getElementById('tasto-play').addEventListener('click',() => riproduzione ? fermaRiproduzione() : avviaRiproduzione());
    document.getElementById('giorno').addEventListener('input',e => { fermaRiproduzione(); scegliGiorno(e.target.value); });
    document.querySelectorAll('[data-specie]').forEach(b => b.addEventListener('click',() => scegliSpecie(b.dataset.specie)));
    document.querySelectorAll('[data-base]').forEach(b => b.addEventListener('click',() => scegliBase(b.dataset.base)));
    document.getElementById('toggle-alberi').addEventListener('click',() => scegliAlberi(!alberiVisibili));
    document.getElementById('toggle-punteggio').addEventListener('click',() => scegliPunteggio(!punteggioVisibile));

    function mostraValori(e) {
      if (!bounds.contains(e.latlng)) return;
      ultimoPunto=e.latlng;
      const c=campiCorrenti(), la=e.latlng.lat, lo=e.latlng.lng;
      const p=interpolato(la,lo,c.percentile), m=interpolato(la,lo,c.moltiplicatore);
      const r=interpolato(la,lo,c.pioggia), q=interpolato(la,lo,c.quota);
      const box=document.getElementById('lettura');
      if (p===null||m===null) box.innerHTML='<span class="coord">'+la.toFixed(5)+' N · '+lo.toFixed(5)+' E</span><br><span class="vuoto">Modello senza copertura in questo punto.</span>';
      else box.innerHTML='<span class="coord">'+la.toFixed(5)+' N · '+lo.toFixed(5)+' E</span><br>'+nomi[specieScelta]+
        ': <b>'+p.toFixed(0)+'° percentile</b> · '+m.toFixed(2)+'×<br>Pioggia pesata: '+(r===null?'n.d.':r.toFixed(1)+' mm')+
        ' · Quota: '+(q===null?'n.d.':q.toFixed(0)+' m');
      if (alberiVisibili) {
        const foresta=tipoForesta(e.latlng);
        box.insertAdjacentHTML('beforeend','<br><b>Specie arboree:</b> <span'+
          (foresta.attenuato?' class="vuoto"':'')+'>'+foresta.testo+'</span>');
      }
    }
    function tipoForesta(latlng) {
      if (!forestePronte) return {testo:'caricamento carta…',attenuato:true};
      const b=datiForeste.bounds;
      if (latlng.lat<b[0][0]||latlng.lat>b[1][0]||latlng.lng<b[0][1]||latlng.lng>b[1][1])
        return {testo:'fuori dalla carta disponibile',attenuato:true};
      const x=Math.round((latlng.lng-b[0][1])/(b[1][1]-b[0][1])*(datiForeste.larghezza-1));
      const mercY=6378137*Math.log(Math.tan(Math.PI/4+latlng.lat*Math.PI/360));
      const y=Math.round((datiForeste.mercator_y[1]-mercY)/
        (datiForeste.mercator_y[1]-datiForeste.mercator_y[0])*(datiForeste.altezza-1));
      const pixel=contestoForeste.getImageData(x,y,1,1).data;
      if (pixel[3]<80) return {testo:'nessuna formazione forestale censita',attenuato:true};
      let migliore=null, distanza=Infinity;
      for (const tipo of datiForeste.tipologie) {
        const d=(pixel[0]-tipo.colore[0])**2+(pixel[1]-tipo.colore[1])**2+(pixel[2]-tipo.colore[2])**2;
        if (d<distanza) { distanza=d; migliore=tipo; }
      }
      return migliore && distanza<1800 ? {testo:migliore.nome,attenuato:false}
        : {testo:'tipologia non identificata',attenuato:true};
    }
    mappa.on('mousemove click',mostraValori);

    // Sul telefono non esiste il passaggio del mouse: il tocco fa entrambe
    // le cose, mostra i valori e copia le coordinate.
    const schermoTattile=window.matchMedia('(pointer: coarse)').matches;
    const MESSAGGIO_VUOTO=schermoTattile
      ? 'Tocca la mappa per leggere i valori nel punto; il tocco copia anche le coordinate. Col tasto + segni un ritrovamento.'
      : 'Passa il mouse sulla superficie per coordinate e valori esatti. Un clic copia le coordinate; col tasto + segni un ritrovamento.';
    document.querySelector('#lettura .vuoto').textContent=MESSAGGIO_VUOTO;

    let attesaToast=null;
    function mostraToast(testo,durata) {
      const toast=document.getElementById('toast');
      toast.textContent=testo;
      toast.classList.add('visibile');
      clearTimeout(attesaToast);
      attesaToast=setTimeout(() => toast.classList.remove('visibile'),durata||3000);
    }

    // I ritrovamenti personali: salvati nel browser (localStorage), quindi
    // restano da una visita all'altra anche se la pagina viene rigenerata,
    // ma non lasciano mai il dispositivo. La foto viene ridotta prima del
    // salvataggio: lo spazio disponibile e' di pochi megabyte in tutto.
    const CHIAVE_RITROVAMENTI='mushitor_ritrovamenti';
    let ritrovamenti=[];
    try { ritrovamenti=JSON.parse(localStorage.getItem(CHIAVE_RITROVAMENTI)) || []; } catch (errore) { ritrovamenti=[]; }
    mappa.createPane('ritrovamenti');
    mappa.getPane('ritrovamenti').style.zIndex=460;
    const livelloRitrovamenti=L.layerGroup().addTo(mappa);
    let modoAggiunta=false, puntoScheda=null;

    function salvaRitrovamenti() {
      try { localStorage.setItem(CHIAVE_RITROVAMENTI,JSON.stringify(ritrovamenti)); return true; }
      catch (errore) { return false; }
    }
    function testoSicuro(testo) {
      const div=document.createElement('div'); div.textContent=testo; return div.innerHTML;
    }
    function eliminaRitrovamento(id) {
      ritrovamenti=ritrovamenti.filter(r => r.id!==id);
      salvaRitrovamenti(); disegnaRitrovamenti();
    }
    function popupRitrovamento(r) {
      const div=document.createElement('div');
      div.className='popup-ritrovamento';
      const quando=r.data ? new Intl.DateTimeFormat('it-IT',{dateStyle:'long'}).format(new Date(r.data+'T12:00:00')) : 'data non indicata';
      div.innerHTML='<b>🍄 Ritrovamento</b> · '+quando+
        '<br><span style="color:#647068">'+r.lat.toFixed(5)+' N · '+r.lon.toFixed(5)+' E</span>'+
        (r.descrizione ? '<br>'+testoSicuro(r.descrizione) : '')+
        (r.foto ? '<img src="'+r.foto+'" alt="foto del ritrovamento">' : '');
      const elimina=document.createElement('button');
      elimina.className='elimina'; elimina.type='button'; elimina.textContent='Elimina questo ritrovamento';
      elimina.addEventListener('click',() => {
        eliminaRitrovamento(r.id); mappa.closePopup();
        mostraToast('Ritrovamento eliminato');
      });
      div.appendChild(elimina);
      return div;
    }
    function disegnaRitrovamenti() {
      livelloRitrovamenti.clearLayers();
      ritrovamenti.forEach(r => L.circleMarker([r.lat,r.lon],{
        pane:'ritrovamenti', radius:7, color:'#7a1410', weight:2,
        fillColor:'#d92b1f', fillOpacity:.95
      }).bindPopup(() => popupRitrovamento(r),{maxWidth:250}).addTo(livelloRitrovamenti));
      document.body.dataset.ritrovamenti=String(ritrovamenti.length);
    }
    function comprimiFoto(file) {
      return new Promise((risolvi,fallisci) => {
        const lettore=new FileReader();
        lettore.onerror=() => fallisci(new Error('foto non leggibile'));
        lettore.onload=() => {
          const immagine=new Image();
          immagine.onload=() => {
            const scala=Math.min(1,900/Math.max(immagine.width,immagine.height));
            const canvas=document.createElement('canvas');
            canvas.width=Math.max(1,Math.round(immagine.width*scala));
            canvas.height=Math.max(1,Math.round(immagine.height*scala));
            canvas.getContext('2d').drawImage(immagine,0,0,canvas.width,canvas.height);
            risolvi(canvas.toDataURL('image/jpeg',.78));
          };
          immagine.onerror=() => fallisci(new Error('foto non leggibile'));
          immagine.src=lettore.result;
        };
        lettore.readAsDataURL(file);
      });
    }
    function dataLocale() {
      const adesso=new Date();
      return adesso.getFullYear()+'-'+String(adesso.getMonth()+1).padStart(2,'0')+'-'+String(adesso.getDate()).padStart(2,'0');
    }
    function apriScheda(latlng) {
      puntoScheda=latlng;
      document.getElementById('scheda-coordinate').textContent=latlng.lat.toFixed(5)+' N · '+latlng.lng.toFixed(5)+' E';
      document.getElementById('campo-data').value=dataLocale();
      document.getElementById('campo-descrizione').value='';
      document.getElementById('campo-foto').value='';
      document.getElementById('modale-ritrovamento').classList.add('aperta');
      document.getElementById('campo-descrizione').focus();
    }
    function chiudiScheda() {
      puntoScheda=null;
      document.getElementById('modale-ritrovamento').classList.remove('aperta');
    }
    function attivaModoAggiunta(attivo) {
      modoAggiunta=Boolean(attivo);
      document.getElementById('tasto-piu').setAttribute('aria-pressed',String(modoAggiunta));
      document.body.classList.toggle('modo-aggiunta',modoAggiunta);
      if (modoAggiunta) mostraToast('Tocca il punto esatto del ritrovamento sulla mappa',4000);
    }
    document.getElementById('tasto-piu').addEventListener('click',() => attivaModoAggiunta(!modoAggiunta));
    document.getElementById('annulla-ritrovamento').addEventListener('click',chiudiScheda);
    document.getElementById('modale-ritrovamento').addEventListener('click',e => {
      if (e.target===e.currentTarget) chiudiScheda();
    });
    document.addEventListener('keydown',e => {
      if (e.key!=='Escape') return;
      chiudiScheda(); attivaModoAggiunta(false);
    });
    document.getElementById('scheda-ritrovamento').addEventListener('submit',async e => {
      e.preventDefault();
      if (!puntoScheda) { chiudiScheda(); return; }
      const nuovo={
        id:Date.now()+'-'+Math.random().toString(36).slice(2,8),
        lat:puntoScheda.lat, lon:puntoScheda.lng,
        data:document.getElementById('campo-data').value || dataLocale(),
        descrizione:document.getElementById('campo-descrizione').value.trim(),
        foto:null,
      };
      const file=document.getElementById('campo-foto').files[0];
      if (file) {
        try { nuovo.foto=await comprimiFoto(file); }
        catch (errore) { mostraToast('Foto non leggibile: salvo senza foto',4000); }
      }
      ritrovamenti.push(nuovo);
      let messaggio='🍄 Ritrovamento segnato sulla mappa';
      if (!salvaRitrovamenti()) {
        if (nuovo.foto) {
          nuovo.foto=null;
          if (salvaRitrovamenti()) messaggio='Spazio del browser pieno: salvato senza foto';
          else { ritrovamenti.pop(); messaggio='Salvataggio non riuscito: spazio del browser esaurito'; }
        } else { ritrovamenti.pop(); messaggio='Salvataggio non riuscito: spazio del browser esaurito'; }
      }
      disegnaRitrovamenti();
      chiudiScheda();
      mostraToast(messaggio,4000);
    });

    // Un clic (o un tocco) copia le coordinate del punto, pronte da
    // incollare in un navigatore; la finestrella conferma per qualche
    // secondo. Se il browser nega gli appunti, le coordinate restano
    // leggibili nella finestrella piu' a lungo, da copiare a mano.
    mappa.on('click',e => {
      if (!bounds.contains(e.latlng)) return;
      if (modoAggiunta) { attivaModoAggiunta(false); apriScheda(e.latlng); return; }
      const testo=e.latlng.lat.toFixed(5)+', '+e.latlng.lng.toFixed(5);
      if (navigator.clipboard && navigator.clipboard.writeText)
        navigator.clipboard.writeText(testo).then(
          () => mostraToast('📋 Coordinate salvate negli appunti: '+testo),
          () => mostraToast('Copia non riuscita — coordinate: '+testo,6000));
      else mostraToast('Copia non disponibile — coordinate: '+testo,6000);
    });
    mappa.on('mouseout',() => { ultimoPunto=null; document.getElementById('lettura').innerHTML='<span class="vuoto"></span>'; document.querySelector('#lettura .vuoto').textContent=MESSAGGIO_VUOTO; });
    L.control.scale({imperial:false,position:'bottomright'}).addTo(mappa);

    // La data di generazione resta visibile: se gli aggiornamenti automatici
    // si fermano, chi guarda la pagina deve poterlo capire al volo.
    document.getElementById('aggiornata').textContent='agg. '+
      new Intl.DateTimeFormat('it-IT',{day:'numeric',month:'short',
        hour:'2-digit',minute:'2-digit'}).format(new Date(dati.generata));

    window.__funghiMap={
      scegliGiorno, scegliSpecie, scegliBase, scegliAlberi, scegliPunteggio,
      scegliLegende, tipoForesta, apriScheda, eliminaRitrovamento,
      ritrovamenti:() => ritrovamenti.slice(),
      stato:() => ({giorno:giornoScelto,specie:specieScelta,rendered:document.body.dataset.rendered,
        base:baseScelta,alberi:alberiVisibili,punteggio:punteggioVisibile,legendeNascoste,
        riproduzione:Boolean(riproduzione),
        ritrovamenti:ritrovamenti.length,data:dati.giorni[giornoScelto].data,cache:cache.size}),
      campione:(la,lo) => { const c=campiCorrenti(); return {percentile:interpolato(la,lo,c.percentile),
        moltiplicatore:interpolato(la,lo,c.moltiplicatore),pioggia:interpolato(la,lo,c.pioggia),quota:interpolato(la,lo,c.quota)}; }
    };
    scegliBase(baseScelta); scegliAlberi(alberiVisibili); scegliPunteggio(punteggioVisibile);
    scegliLegende(legendeNascoste); disegnaRitrovamenti(); aggiornaTesti(); renderizza();

    // Modalita' usata dal test headless: aziona proprio i controlli della
    // pagina, aspetta ogni nuovo raster e lascia il risultato nel DOM.
    async function eseguiAutotest() {
      const risultato=document.createElement('output');
      risultato.id='autotest'; risultato.hidden=true; document.body.appendChild(risultato);
      const aspetta=ms => new Promise(resolve => setTimeout(resolve,ms));
      const aspettaRender=async () => {
        for (let i=0;i<300 && document.body.dataset.rendered!=='true';i++) await aspetta(20);
        if (document.body.dataset.rendered!=='true') throw new Error('render scaduto');
      };
      try {
        let viste=0;
        for (const specie of ['porcini','mazze']) {
          document.querySelector('#specie-'+specie).click();
          for (let giorno=0;giorno<=9;giorno++) {
            const cursore=document.querySelector('#giorno');
            cursore.value=String(giorno);
            cursore.dispatchEvent(new Event('input',{bubbles:true}));
            await aspettaRender();
            const s=window.__funghiMap.stato(), c=window.__funghiMap.campione(42.03,13.43);
            if (s.giorno!==giorno || s.specie!==specie ||
                ![c.percentile,c.moltiplicatore,c.pioggia].every(Number.isFinite) ||
                !document.querySelector('.leaflet-image-layer')) throw new Error(specie+' +'+giorno);
            viste++;
          }
        }
        // i controlli nuovi: punteggio spegnibile, legende nascondibili,
        // un ritrovamento salvato e poi eliminato (localStorage pulito)
        document.querySelector('#toggle-punteggio').click();
        if (window.__funghiMap.stato().punteggio!==false) throw new Error('toggle punteggio');
        document.querySelector('#toggle-punteggio').click();
        document.querySelector('#nascondi-legende').click();
        if (!document.body.classList.contains('senza-legende') ||
            getComputedStyle(document.querySelector('.pannello')).display!=='none') throw new Error('nascondi legende');
        document.querySelector('#nascondi-legende').click();
        const giornoPartenza=window.__funghiMap.stato().giorno;
        document.querySelector('#tasto-play').click();
        if (!window.__funghiMap.stato().riproduzione) throw new Error('play non avviato');
        for (let i=0;i<100 && window.__funghiMap.stato().giorno===giornoPartenza;i++) await aspetta(50);
        if (window.__funghiMap.stato().giorno===giornoPartenza) throw new Error('play non avanza');
        document.querySelector('#tasto-play').click();
        if (window.__funghiMap.stato().riproduzione) throw new Error('play non fermato');
        const contatorePrima=window.__funghiMap.stato().ritrovamenti;
        window.__funghiMap.apriScheda(L.latLng(42.03,13.43));
        document.querySelector('#campo-descrizione').value='autotest';
        document.querySelector('#scheda-ritrovamento').dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));
        for (let i=0;i<100 && window.__funghiMap.stato().ritrovamenti!==contatorePrima+1;i++) await aspetta(20);
        const aggiunto=window.__funghiMap.ritrovamenti().find(r => r.descrizione==='autotest');
        if (!aggiunto || window.__funghiMap.stato().ritrovamenti!==contatorePrima+1)
          throw new Error('ritrovamento non salvato');
        window.__funghiMap.eliminaRitrovamento(aggiunto.id);
        if (window.__funghiMap.stato().ritrovamenti!==contatorePrima) throw new Error('ritrovamento non eliminato');
        risultato.dataset.status='pass'; risultato.dataset.viste=String(viste);
        risultato.textContent='PASS '+viste+' viste';
      } catch (errore) {
        risultato.dataset.status='fail'; risultato.textContent='FAIL '+errore.message;
      }
      document.title=risultato.textContent;
      setTimeout(() => window.close(),100);
    }
    if (parametri.get('autotest')==='1') eseguiAutotest();
  </script>
</body>
</html>
'''
    with open(percorso, "w", encoding="utf-8") as file_uscita:
        file_uscita.write(pagina)
    print(f"  salvata {percorso}")


def disegna(lat, lon, moltiplicatore, percentile, pioggia, quota, bersaglio,
            giorno, percorso, quantili):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from matplotlib.colors import TwoSlopeNorm

    def in_matrice(mappa):
        return np.array([[mappa[(la, lo)] if mappa.get((la, lo)) is not None
                          else np.nan for lo in lon] for la in lat])

    Z = in_matrice(moltiplicatore)
    C = in_matrice(percentile)
    P = np.array([[pioggia.get((la, lo), np.nan) for lo in lon] for la in lat])
    Q = np.array([[quota.get((la, lo), np.nan) for lo in lon] for la in lat])

    figura, assi = plt.subplots(1, 3, figsize=(19, 6.2))

    estensione = [lon[0], lon[-1], lat[0], lat[-1]]
    massimo = np.nanmax(Z) if np.isfinite(Z).any() else 2.0
    norma = TwoSlopeNorm(vmin=0, vcenter=1.0, vmax=max(massimo, 1.5))

    immagine = assi[0].imshow(Z, origin="lower", extent=estensione, cmap="BrBG",
                              norm=norma, aspect="auto", interpolation="bilinear")
    # le montagne, per capire dove si e'
    if np.isfinite(Q).any():
        contorni = assi[0].contour(lon, lat, Q, levels=[800, 1200, 1600, 2000],
                                   colors="black", linewidths=0.45, alpha=0.3)
        assi[0].clabel(contorni, fmt="%d m", fontsize=6, inline=True)

    for nome, la, lo in RIFERIMENTI:
        if lat[0] <= la <= lat[-1] and lon[0] <= lo <= lon[-1]:
            assi[0].plot(lo, la, "o", color="black", markersize=3.5)
            assi[0].annotate(nome, (lo, la), fontsize=7.5,
                             xytext=(4, 3), textcoords="offset points")

    assi[0].set_title(f"{bersaglio.capitalize()}  ·  "
                      f"{giorno.day} {MESI[giorno.month]} {giorno.year}\n"
                      f"quante volte piu' probabile di una giornata qualsiasi",
                      fontsize=11)
    assi[0].set_xlabel("longitudine", fontsize=9)
    assi[0].set_ylabel("latitudine", fontsize=9)
    barra = figura.colorbar(immagine, ax=assi[0], pad=0.015)
    barra.set_label("moltiplicatore", fontsize=9)

    # il percentile: quante giornate di stagione questa batte
    immagine2 = assi[1].imshow(C, origin="lower", extent=estensione, cmap="RdYlGn",
                               vmin=0, vmax=100, aspect="auto",
                               interpolation="bilinear")
    if np.isfinite(C).any():
        livelli = [l for l in (25, 50, 75, 90) if np.nanmin(C) < l < np.nanmax(C)]
        if livelli:
            cont = assi[1].contour(lon, lat, C, levels=livelli, colors="black",
                                   linewidths=0.6, alpha=0.5)
            assi[1].clabel(cont, fmt="%d%%", fontsize=7, inline=True)
    for nome, la, lo in RIFERIMENTI:
        if lat[0] <= la <= lat[-1] and lon[0] <= lo <= lon[-1]:
            assi[1].plot(lo, la, "o", color="black", markersize=3.5)
            assi[1].annotate(nome, (lo, la), fontsize=7.5,
                             xytext=(4, 3), textcoords="offset points")
    mediana = quantili[len(quantili) // 2] if quantili else float("nan")
    assi[1].set_title(f"percentile: meglio di quante giornate di stagione\n"
                      f"(50% = la giornata tipica, {mediana:.2f}x)", fontsize=11)
    assi[1].set_xlabel("longitudine", fontsize=9)
    barra2 = figura.colorbar(immagine2, ax=assi[1], pad=0.015)
    barra2.set_label("percentile delle giornate di stagione", fontsize=9)

    immagine3 = assi[2].imshow(P, origin="lower", extent=estensione, cmap="YlGnBu",
                               aspect="auto", interpolation="bilinear")
    for nome, la, lo in RIFERIMENTI:
        if lat[0] <= la <= lat[-1] and lon[0] <= lo <= lon[-1]:
            assi[2].plot(lo, la, "o", color="black", markersize=3.5)
            assi[2].annotate(nome, (lo, la), fontsize=7.5,
                             xytext=(4, 3), textcoords="offset points")
    assi[2].set_title("pioggia pesata sulle tre settimane prima (mm)",
                      fontsize=11)
    assi[2].set_xlabel("longitudine", fontsize=9)
    barra3 = figura.colorbar(immagine3, ax=assi[2], pad=0.015)
    barra3.set_label("mm", fontsize=9)

    figura.tight_layout()
    figura.savefig(percorso, dpi=165)
    plt.close(figura)
    print(f"  salvata {percorso}")


def main():
    lettore = argparse.ArgumentParser()
    lettore.add_argument("--giorno", help="AAAA-MM-GG (predefinito: oggi)")
    lettore.add_argument("--passo", type=float, default=PASSO)
    lettore.add_argument("--bersaglio", default="entrambi",
                         choices=["porcini", "mazze", "entrambi"])
    lettore.add_argument("--hd", action="store_true",
                         help="griglia fitta e un solo pannello, il percentile, "
                              "grande e ad alta risoluzione")
    lettore.add_argument("--interattiva", action="store_true",
                         help="un solo HTML con giorni 0-7 e le due specie")
    lettore.add_argument("--dpi", type=int, default=165)
    lettore.add_argument("--senza-sfondo", action="store_true",
                         help="niente strade e paesi, solo il colore")
    lettore.add_argument("--solo-foreste", action="store_true",
                         help="reincorpora la carta forestale nell'HTML senza "
                              "riscaricare il meteo")
    argomenti = lettore.parse_args()

    if argomenti.solo_foreste:
        riincorpora_foreste(os.path.join(CARTELLA, "index.html"))
        return 0

    if not os.path.exists(SUPERFICIE):
        print(f"manca {SUPERFICIE}: va generato con superficie.py")
        return 1
    with open(SUPERFICIE, encoding="utf-8") as f:
        superficie = json.load(f)
    pesi = superficie["pesi_pioggia"]
    ritardo_massimo = max(i for i, p in enumerate(pesi) if p > 0)

    if argomenti.giorno:
        giorno = datetime.date.fromisoformat(argomenti.giorno)
    else:
        giorno = oggi_locale()

    oggi = oggi_locale()
    ultimo_giorno = (giorno + datetime.timedelta(days=9)
                     if argomenti.interattiva else giorno)
    if ultimo_giorno > oggi + datetime.timedelta(days=9):
        print("oltre nove giorni avanti piu' del 15% della finestra verrebbe")
        print("da previsioni invece che da pioggia misurata: troppo, mi fermo")
        return 1
    # Quanto storico serve davvero: dal giorno da valutare, indietro fino
    # all'inizio della finestra, piu' un piccolo margine. Chiedere piu' del
    # necessario non aggiunge niente e fa scattare prima il limite di traffico.
    avanti = (giorno - oggi).days
    giorni_passati = max(ritardo_massimo + 1 - avanti + 4, 10)

    passo = argomenti.passo
    dpi = argomenti.dpi
    if argomenti.interattiva:
        # La vecchia versione interrogava anche il grande bordo esterno che
        # poi non mostrava mai. La griglia copre esattamente la carta ed e'
        # coerente con la risoluzione meteorologica sottostante: chiedere
        # coordinate piu' fitte sovracampionerebbe gli stessi pixel meteo.
        if passo == PASSO:
            passo = 0.05          # circa 5,5 km; 176 punti in una richiesta
    elif argomenti.hd:
        # non tocco il passo se e' stato chiesto esplicitamente
        if passo == PASSO:
            passo = 0.02          # circa 2 km invece di 6
        if dpi == 165:
            dpi = 300

    if argomenti.interattiva:
        lat, lon = griglia(passo, MAP_LAT_MIN, MAP_LAT_MAX,
                           MAP_LON_MIN, MAP_LON_MAX)
    else:
        lat, lon = griglia(passo)
    punti = [(la, lo) for la in lat for lo in lon]
    print(f"griglia di {len(lat)}x{len(lon)} = {len(punti)} punti, "
          f"passo {passo} gradi (~{passo * 111:.1f} km)")
    print(f"giorno: {giorno.isoformat()}")

    pioggia = {}
    giornaliere = {}
    quota = {}
    falliti = []
    for inizio in range(0, len(punti), PUNTI_PER_RICHIESTA):
        blocco = punti[inizio:inizio + PUNTI_PER_RICHIESTA]
        try:
            risposte = chiedi_blocco(blocco, giorni_passati)
        except Exception as errore:
            print(f"  blocco {inizio}: FALLITO ({errore})")
            falliti.append(inizio)
            continue
        for (la, lo), risposta in zip(blocco, risposte):
            giornaliere[(la, lo)] = in_date(risposta)
            if "elevation" in risposta:
                quota[(la, lo)] = risposta["elevation"]
        print(f"  {min(inizio + PUNTI_PER_RICHIESTA, len(punti))}/{len(punti)} punti",
              flush=True)
        if inizio + PUNTI_PER_RICHIESTA < len(punti):
            time.sleep(1.5)      # non tempestare il servizio

    # Le previsioni riempiono le date future della finestra: la pioggia
    # misurata (archivio) resta l'unica fonte per oggi e il passato, la
    # prevista copre da domani a +15. Nessuna coda della finestra tagliata.
    print("  scarico le previsioni per le date future della finestra")
    for inizio in range(0, len(punti), PUNTI_PER_RICHIESTA):
        blocco = punti[inizio:inizio + PUNTI_PER_RICHIESTA]
        try:
            risposte = chiedi_blocco(blocco, giorni_passati, previsione=True)
        except Exception as errore:
            print(f"  previsioni, blocco {inizio}: FALLITO ({errore})")
            falliti.append(inizio)
            continue
        for (la, lo), risposta in zip(blocco, risposte):
            if (la, lo) not in giornaliere:
                continue
            giornaliera = giornaliere[(la, lo)]
            for data, valore in in_date(risposta).items():
                if data > oggi and data not in giornaliera:
                    giornaliera[data] = valore
        if inizio + PUNTI_PER_RICHIESTA < len(punti):
            time.sleep(1.5)

    if not giornaliere:
        print("nessun dato ricevuto")
        return 1
    if falliti:
        print(f"\nATTENZIONE: {len(falliti)} blocchi non scaricati. "
              "Non scrivo mappe parziali: rilancia fra qualche minuto per "
              "averla completa.")
        return 1
    else:
        print(f"  tutti i {len(punti)} punti scaricati, con le previsioni")

    for chiave, giornaliera in giornaliere.items():
        valore = somma_pesata(giornaliera, giorno, pesi)
        if valore is not None:
            pioggia[chiave] = valore

    if argomenti.interattiva:
        lat_mappa = [v for v in lat if MAP_LAT_MIN <= v <= MAP_LAT_MAX]
        lon_mappa = [v for v in lon if MAP_LON_MIN <= v <= MAP_LON_MAX]
        nome_html = os.path.join(CARTELLA, "index.html")
        print("\npreparo 10 giorni × 2 specie nella mappa interattiva")
        disegna_html_interattivo(lat_mappa, lon_mappa, giornaliere, quota,
                                 superficie, giorno, nome_html)
        return 0

    giorno_anno = giorno.timetuple().tm_yday
    bersagli = (["porcini", "mazze"] if argomenti.bersaglio == "entrambi"
                else [argomenti.bersaglio])

    for bersaglio in bersagli:
        moltiplicatore = {}
        for chiave in pioggia:
            moltiplicatore[chiave] = leggi_superficie(
                superficie, bersaglio, giorno_anno, pioggia[chiave])

        quantili = superficie["bersagli"][bersaglio].get("quantili_stagione", [])
        percentile = {c: percentile_di(moltiplicatore[c], quantili)
                      for c in moltiplicatore}

        valori = [v for v in moltiplicatore.values() if v is not None]
        if not valori:
            print(f"{bersaglio}: la superficie non copre queste condizioni")
            continue

        migliore = max(moltiplicatore, key=lambda k: (moltiplicatore[k] is not None,
                                                      moltiplicatore[k] or -1))
        print(f"\n{bersaglio}: da {min(valori):.2f}x a {max(valori):.2f}x "
              f"sul territorio")
        print(f"  pioggia da {min(pioggia.values()):.0f} a "
              f"{max(pioggia.values()):.0f} mm")
        percentili = [v for v in percentile.values() if v is not None]
        if percentili:
            print(f"  percentile: da {min(percentili):.0f}% a "
                  f"{max(percentili):.0f}% delle giornate di stagione")
        print(f"  punto migliore: {migliore[0]:.2f} N, {migliore[1]:.2f} E  "
              f"({moltiplicatore[migliore]:.2f}x con "
              f"{pioggia[migliore]:.0f} mm"
              + (f", {percentile[migliore]:.0f}esimo percentile)"
                 if percentile.get(migliore) is not None else ")"))

        if argomenti.hd:
            lat_mappa = [v for v in lat if MAP_LAT_MIN <= v <= MAP_LAT_MAX]
            lon_mappa = [v for v in lon if MAP_LON_MIN <= v <= MAP_LON_MAX]
            sfondo = None
            if not argomenti.senza_sfondo:
                try:
                    import osm_sfondo
                    sfondo = osm_sfondo.carica(MAP_LAT_MIN, MAP_LAT_MAX,
                                                MAP_LON_MIN, MAP_LON_MAX)
                except Exception as errore:
                    print(f"  sfondo geografico non disponibile ({errore}): "
                          f"disegno senza")
            nome_file = os.path.join(
                CARTELLA, f"percentile_{bersaglio}_{giorno.isoformat()}_hd.png")
            disegna_percentile(lat_mappa, lon_mappa, percentile, moltiplicatore, quota,
                               bersaglio, giorno, nome_file, quantili, dpi,
                               sfondo)
            nome_html = os.path.join(
                CARTELLA, f"percentile_{bersaglio}_{giorno.isoformat()}_hd.html")
            disegna_html(lat_mappa, lon_mappa, percentile, moltiplicatore,
                         pioggia, quota, bersaglio, giorno, nome_html, quantili)
        else:
            nome_file = os.path.join(
                CARTELLA, f"mappa_{bersaglio}_{giorno.isoformat()}.png")
            disegna(lat, lon, moltiplicatore, percentile, pioggia, quota,
                    bersaglio, giorno, nome_file, quantili)

    return 0


if __name__ == "__main__":
    sys.exit(main())
