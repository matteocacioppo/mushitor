"""Controlli strutturali sull'HTML prima della pubblicazione."""

import base64
import datetime
import json
import pathlib
import sys
from zoneinfo import ZoneInfo


def estrai(testo, inizio, fine):
    posizione = testo.index(inizio) + len(inizio)
    termine = testo.index(fine, posizione)
    return json.loads(testo[posizione:termine])


def main():
    percorso = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "index.html")
    testo = percorso.read_text(encoding="utf-8")
    dati = estrai(testo, "    const dati = ", ";\n    const datiForeste")
    foreste = estrai(
        testo, "    const datiForeste = ", ";\n    const immagineForesteUrl")
    immagine = estrai(
        testo, "    const immagineForesteUrl = ", ";\n    const passoLat")

    assert len(dati["giorni"]) == 10, "devono esserci oggi e i nove giorni avanti"
    oggi = datetime.datetime.now(ZoneInfo("Europe/Rome")).date()
    assert dati["giorni"][0]["data"] == oggi.isoformat(), "giorno zero non e' oggi"
    numero_celle = len(dati["lat"]) * len(dati["lon"])
    assert numero_celle >= 150, "griglia meteorologica troppo rada"

    for avanti, giorno in enumerate(dati["giorni"]):
        data_attesa = oggi + datetime.timedelta(days=avanti)
        assert giorno["avanti"] == avanti
        assert giorno["data"] == data_attesa.isoformat()
        assert 0 <= giorno["previsione"] <= 15, (
            f"quota di previsione fuori soglia a +{avanti}: la finestra non "
            "deve mai dipendere dalle previsioni per piu' del 15%")
        assert len(giorno["pioggia"]) == numero_celle
        assert all(valore is not None for valore in giorno["pioggia"]), (
            f"meteo incompleto a +{avanti}")
        for specie in ("porcini", "mazze"):
            previsione = giorno["bersagli"][specie]
            for campo in ("percentile", "moltiplicatore"):
                assert len(previsione[campo]) == numero_celle
            validi = sum(v is not None for v in previsione["percentile"])
            assert validi == previsione["validi"] and validi > 0

    assert foreste and len(foreste["tipologie"]) >= 30
    assert foreste["larghezza"] >= 1000 and foreste["altezza"] >= 1000
    prefisso = "data:image/png;base64,"
    assert immagine.startswith(prefisso), "carta forestale non incorporata"
    png = base64.b64decode(immagine[len(prefisso):])
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png) > 500_000, "carta forestale sospettosamente vuota"
    assert "http://catasto." not in testo, "la pagina contiene mixed content HTTP"
    assert "World_Imagery" in testo and "openstreetmap.org" in testo

    print(
        f"OK: {numero_celle} celle, 10 giorni, 2 specie, "
        f"{len(foreste['tipologie'])} tipologie forestali, dati del {oggi}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
