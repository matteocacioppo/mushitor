"""Cifra la pagina della mappa con una password prima della pubblicazione.

    PAGINA_PASSWORD='...' python3 proteggi_pagina.py index.html _site/index.html

Il file pubblicato contiene solo una schermata di accesso e il contenuto
cifrato (AES-256-GCM, chiave derivata dalla password con PBKDF2). Chi apre
la pagina senza password vede soltanto la schermata di accesso; il browser
decifra in locale con la Web Crypto API, senza nessun server di autenticazione.

La password arriva SOLO dalla variabile d'ambiente PAGINA_PASSWORD (mai da
riga di comando: gli argomenti finirebbero nei log dei processi). Nel workflow
e' un segreto del repository, che GitHub maschera automaticamente nei log.

Richiede il pacchetto `cryptography` (nel workflow: pip install cryptography).
"""

import base64
import os
import sys

# Gli stessi parametri sono scritti nel JavaScript della schermata di accesso:
# se cambi uno dei due, cambia anche l'altro.
ITERAZIONI_PBKDF2 = 600_000


def cifra(testo_html, password):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes

    sale = os.urandom(16)
    nonce = os.urandom(12)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=sale,
                     iterations=ITERAZIONI_PBKDF2)
    chiave = kdf.derive(password.encode("utf-8"))
    cifrato = AESGCM(chiave).encrypt(nonce, testo_html.encode("utf-8"), None)
    return base64.b64encode(sale + nonce + cifrato).decode("ascii")


PAGINA_ACCESSO = """<!doctype html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Accesso</title>
  <style>
    html, body { height:100%; margin:0; }
    body { display:flex; align-items:center; justify-content:center;
      background:#f4f1eb; font-family:system-ui,-apple-system,sans-serif; color:#18211b; }
    form { background:#fbfaf6; padding:26px 30px; border-radius:12px;
      border:1px solid rgba(24,33,27,.13); box-shadow:0 7px 24px rgba(21,38,27,.18);
      display:flex; flex-direction:column; gap:12px; width:min(320px, 86vw); }
    h1 { margin:0; font-size:17px; font-weight:650; }
    input { font-size:15px; padding:9px 11px; border:1px solid #c6cdc7;
      border-radius:8px; background:white; }
    button { font-size:14px; font-weight:700; padding:10px; border:0;
      border-radius:8px; background:#245a3c; color:white; cursor:pointer; }
    button:disabled { opacity:.6; cursor:wait; }
    .errore { color:#a03123; font-size:13px; min-height:17px; margin:0; }
  </style>
</head>
<body>
  <form id="modulo">
    <h1>Pagina riservata</h1>
    <input id="password" type="password" autocomplete="current-password"
           placeholder="Password" autofocus>
    <p class="errore" id="errore"></p>
    <button id="invia" type="submit">Entra</button>
  </form>
  <script>
    const PAYLOAD = '__PAYLOAD__';
    const ITERAZIONI = __ITERAZIONI__;
    const RICORDO = 'pagina-password';

    async function decifra(password) {
      const grezzo = Uint8Array.from(atob(PAYLOAD), c => c.charCodeAt(0));
      const sale = grezzo.slice(0, 16);
      const nonce = grezzo.slice(16, 28);
      const dati = grezzo.slice(28);
      const codifica = new TextEncoder();
      const base = await crypto.subtle.importKey(
        'raw', codifica.encode(password), 'PBKDF2', false, ['deriveKey']);
      const chiave = await crypto.subtle.deriveKey(
        { name:'PBKDF2', salt:sale, iterations:ITERAZIONI, hash:'SHA-256' },
        base, { name:'AES-GCM', length:256 }, false, ['decrypt']);
      const chiaro = await crypto.subtle.decrypt(
        { name:'AES-GCM', iv:nonce }, chiave, dati);
      return new TextDecoder().decode(chiaro);
    }

    async function prova(password, daModulo) {
      const bottone = document.getElementById('invia');
      bottone.disabled = true;
      try {
        const pagina = await decifra(password);
        try { localStorage.setItem(RICORDO, password); } catch (e) {}
        document.open();
        document.write(pagina);
        document.close();
      } catch (errore) {
        bottone.disabled = false;
        try { localStorage.removeItem(RICORDO); } catch (e) {}
        if (daModulo) {
          document.getElementById('errore').textContent = 'Password sbagliata.';
          document.getElementById('password').select();
        }
      }
    }

    document.getElementById('modulo').addEventListener('submit', evento => {
      evento.preventDefault();
      document.getElementById('errore').textContent = '';
      prova(document.getElementById('password').value, true);
    });

    // Se la password giusta e' gia' stata inserita su questo dispositivo,
    // la pagina si apre da sola.
    try {
      const salvata = localStorage.getItem(RICORDO);
      if (salvata) prova(salvata, false);
    } catch (e) {}
  </script>
</body>
</html>
"""


def main():
    if len(sys.argv) != 3:
        print("uso: PAGINA_PASSWORD='...' python3 proteggi_pagina.py "
              "<pagina.html> <uscita.html>")
        return 4
    password = os.environ.get("PAGINA_PASSWORD", "")
    if len(password) < 8:
        print("PAGINA_PASSWORD mancante o piu' corta di 8 caratteri: "
              "non pubblico una pagina senza protezione")
        return 1

    with open(sys.argv[1], encoding="utf-8") as sorgente:
        testo = sorgente.read()
    payload = cifra(testo, password)
    pagina = (PAGINA_ACCESSO
              .replace("__PAYLOAD__", payload)
              .replace("__ITERAZIONI__", str(ITERAZIONI_PBKDF2)))

    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[2])), exist_ok=True)
    with open(sys.argv[2], "w", encoding="utf-8") as uscita:
        uscita.write(pagina)
    print(f"pagina protetta scritta in {sys.argv[2]} "
          f"({len(payload)} byte di contenuto cifrato)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
