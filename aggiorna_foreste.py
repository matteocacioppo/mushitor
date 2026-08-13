"""Scarica una copia HTTPS-ready della carta tipologico-forestale abruzzese.

Il servizio ufficiale della Regione Abruzzo espone solo HTTP. I browser
bloccano quel servizio quando la pagina e' pubblicata su GitHub Pages (HTTPS),
quindi salvo nel sito un'immagine in Web Mercator e la legenda cromatica del
layer. Il browser identifica la tipologia sotto il mouse leggendo il colore
del pixel: nessuna chiamata al server regionale e nessun mixed content.
"""

import argparse
import json
import math
import os
import urllib.parse
import urllib.request

CARTELLA = os.path.dirname(os.path.abspath(__file__))
CARTELLA_ASSET = os.path.join(CARTELLA, "assets")
IMMAGINE = os.path.join(CARTELLA_ASSET, "foreste_marsica.png")
METADATI = os.path.join(CARTELLA_ASSET, "foreste_marsica.json")

SERVIZIO = (
    "http://catasto.regione.abruzzo.it:6080/arcgis/rest/services/"
    "Agricoltura_Uso_Suolo/Categorie_e_Tipologie_Forestali/MapServer"
)
# Gli stessi confini del rettangolo colorato dei punteggi: la griglia dei
# nodi (41.75-42.25, 13.10-13.85) allargata di mezzo passo (0.025 gradi) per
# lato, perche' l'overlay della mappa si estende oltre i nodi estremi di
# passo/2. Cosi' i due rettangoli coincidono esattamente.
LAT_MIN, LAT_MAX = 41.725, 42.275
LON_MIN, LON_MAX = 13.075, 13.875
# Col riquadro allargato, a 5000 px la scala effettiva (che il servizio
# calcola a 96 dpi) supera di un soffio il minScale 1:50.000 del layer e
# torna un PNG interamente trasparente. A 5400 px si sta a ~1:46.300.
LARGHEZZA = 5400


def mercatore(latitudine, longitudine):
    raggio = 6378137.0
    x = raggio * math.radians(longitudine)
    y = raggio * math.log(math.tan(math.pi / 4 + math.radians(latitudine) / 2))
    return x, y


def scarica_json(indirizzo):
    richiesta = urllib.request.Request(
        indirizzo, headers={"User-Agent": "mappa-funghi/1.0"})
    with urllib.request.urlopen(richiesta, timeout=180) as risposta:
        return json.loads(risposta.read().decode("utf-8"))


def scarica_file(indirizzo, percorso):
    richiesta = urllib.request.Request(
        indirizzo, headers={"User-Agent": "mappa-funghi/1.0"})
    with urllib.request.urlopen(richiesta, timeout=300) as risposta:
        contenuto = risposta.read()
    if not contenuto.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("il servizio forestale non ha restituito un PNG")
    with open(percorso, "wb") as uscita:
        uscita.write(contenuto)
    return len(contenuto)


def main():
    lettore = argparse.ArgumentParser()
    lettore.add_argument("--se-manca", action="store_true",
                         help="non riscaricare se gli asset esistono gia'")
    argomenti = lettore.parse_args()
    if (argomenti.se_manca and os.path.exists(IMMAGINE)
            and os.path.exists(METADATI)):
        print("asset forestali gia' presenti")
        return 0

    os.makedirs(CARTELLA_ASSET, exist_ok=True)
    descrizione = scarica_json(SERVIZIO + "/1?f=pjson")
    valori = descrizione["drawingInfo"]["renderer"]["uniqueValueInfos"]
    tipologie = [{
        "nome": voce["value"],
        "colore": voce["symbol"]["color"][:3],
    } for voce in valori]

    x_min, y_min = mercatore(LAT_MIN, LON_MIN)
    x_max, y_max = mercatore(LAT_MAX, LON_MAX)
    altezza = round(LARGHEZZA * (y_max - y_min) / (x_max - x_min))
    parametri = {
        "bbox": f"{x_min},{y_min},{x_max},{y_max}",
        "bboxSR": "3857",
        "imageSR": "3857",
        "size": f"{LARGHEZZA},{altezza}",
        "format": "png32",
        "transparent": "true",
        "layers": "show:1",
        # Il layer regionale ha minScale 1:50.000. Con 96 dpi l'intero
        # riquadro a 5000 px risulta appena oltre soglia e ArcGIS restituisce
        # un PNG perfettamente valido ma interamente trasparente. A 72 dpi la
        # scala effettiva e' ~1:42.500 e il layer viene disegnato.
        "dpi": "72",
        "f": "image",
    }
    indirizzo = SERVIZIO + "/export?" + urllib.parse.urlencode(parametri)
    byte = scarica_file(indirizzo, IMMAGINE)

    metadati = {
        "immagine": "assets/foreste_marsica.png",
        "bounds": [[LAT_MIN, LON_MIN], [LAT_MAX, LON_MAX]],
        "mercator_y": [y_min, y_max],
        "larghezza": LARGHEZZA,
        "altezza": altezza,
        "tipologie": tipologie,
        "fonte": "Regione Abruzzo",
        "rilevamento": 2006,
        "edizione": 2009,
    }
    with open(METADATI, "w", encoding="utf-8") as uscita:
        json.dump(metadati, uscita, ensure_ascii=False, separators=(",", ":"))
    print(f"salvata {IMMAGINE} ({byte / 1024:.0f} KiB, "
          f"{LARGHEZZA}x{altezza})")
    print(f"salvato {METADATI} ({len(tipologie)} tipologie)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
