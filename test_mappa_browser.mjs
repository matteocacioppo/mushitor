import { spawn } from 'node:child_process';
import crypto from 'node:crypto';
import { writeFile, mkdtemp, rm, stat } from 'node:fs/promises';
import http from 'node:http';
import net from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

// Qualsiasi Chromium va bene: BROWSER_BIN permette di indicarne un altro
// (es. Chrome o Edge su Windows) senza toccare il file.
const brave = process.env.BROWSER_BIN || '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser';
const pagina = resolve(process.argv[2] || 'index.html');
const indirizzoPagina = pathToFileURL(pagina).href;
const screenshotOggi = resolve(process.argv[3] || 'test_mappa_oggi_porcini.png');
const screenshotSette = resolve(process.argv[4] || 'test_mappa_7gg_macrolepiota.png');
const screenshotForeste = resolve(process.argv[5] || 'test_mappa_foreste.png');
const profilo = await mkdtemp(join(tmpdir(), 'funghi-cdp-'));
const porta = 9300 + Math.floor(Math.random() * 300);
const pausa = ms => new Promise(resolvePromise => setTimeout(resolvePromise, ms));

function getJson(percorso) {
  return new Promise((resolvePromise, reject) => {
    const richiesta = http.get({ hostname:'127.0.0.1', port:porta, path:percorso }, risposta => {
      let testo = '';
      risposta.setEncoding('utf8');
      risposta.on('data', parte => testo += parte);
      risposta.on('end', () => {
        try { resolvePromise(JSON.parse(testo)); } catch (errore) { reject(errore); }
      });
    });
    richiesta.on('error', reject);
    richiesta.setTimeout(1000, () => richiesta.destroy(new Error('timeout')));
  });
}

class Cdp {
  constructor(socket, iniziale) {
    this.socket = socket;
    this.buffer = iniziale || Buffer.alloc(0);
    this.id = 0;
    this.attese = new Map();
    this.frammenti = [];
    socket.on('data', dati => { this.buffer = Buffer.concat([this.buffer, dati]); this.leggi(); });
  }
  static collega(indirizzo) {
    const u = new URL(indirizzo);
    return new Promise((resolvePromise, reject) => {
      const socket = net.createConnection(Number(u.port), u.hostname);
      const chiave = crypto.randomBytes(16).toString('base64');
      let risposta = Buffer.alloc(0);
      const errore = err => reject(err);
      socket.once('error', errore);
      socket.on('connect', () => socket.write(
        `GET ${u.pathname}${u.search} HTTP/1.1\r\nHost: ${u.host}\r\nUpgrade: websocket\r\n` +
        `Connection: Upgrade\r\nSec-WebSocket-Key: ${chiave}\r\nSec-WebSocket-Version: 13\r\n\r\n`));
      const handshake = dati => {
        risposta = Buffer.concat([risposta, dati]);
        const fine = risposta.indexOf('\r\n\r\n');
        if (fine < 0) return;
        socket.off('data', handshake);
        socket.off('error', errore);
        const intestazione = risposta.subarray(0, fine).toString('utf8');
        if (!intestazione.startsWith('HTTP/1.1 101')) return reject(new Error(intestazione));
        resolvePromise(new Cdp(socket, risposta.subarray(fine + 4)));
      };
      socket.on('data', handshake);
    });
  }
  inviaFrame(testo, opcode=1) {
    const corpo = Buffer.from(testo);
    let intestazione;
    if (corpo.length < 126) {
      intestazione = Buffer.alloc(2); intestazione[1] = 0x80 | corpo.length;
    } else if (corpo.length < 65536) {
      intestazione = Buffer.alloc(4); intestazione[1] = 0x80 | 126;
      intestazione.writeUInt16BE(corpo.length, 2);
    } else {
      intestazione = Buffer.alloc(10); intestazione[1] = 0x80 | 127;
      intestazione.writeBigUInt64BE(BigInt(corpo.length), 2);
    }
    intestazione[0] = 0x80 | opcode;
    const maschera = crypto.randomBytes(4);
    const cifrato = Buffer.alloc(corpo.length);
    for (let i=0; i<corpo.length; i++) cifrato[i] = corpo[i] ^ maschera[i % 4];
    this.socket.write(Buffer.concat([intestazione, maschera, cifrato]));
  }
  leggi() {
    while (this.buffer.length >= 2) {
      const primo=this.buffer[0], secondo=this.buffer[1];
      let lunghezza=secondo & 0x7f, posizione=2;
      if (lunghezza === 126) {
        if (this.buffer.length < 4) return;
        lunghezza=this.buffer.readUInt16BE(2); posizione=4;
      } else if (lunghezza === 127) {
        if (this.buffer.length < 10) return;
        lunghezza=Number(this.buffer.readBigUInt64BE(2)); posizione=10;
      }
      const mascherato=Boolean(secondo & 0x80);
      if (mascherato) posizione += 4;
      if (this.buffer.length < posizione + lunghezza) return;
      let corpo=this.buffer.subarray(posizione, posizione+lunghezza);
      if (mascherato) {
        const mask=this.buffer.subarray(posizione-4,posizione);
        corpo=Buffer.from(corpo); for (let i=0;i<corpo.length;i++) corpo[i]^=mask[i%4];
      }
      this.buffer=this.buffer.subarray(posizione+lunghezza);
      const opcode=primo & 0x0f, fine=Boolean(primo & 0x80);
      if (opcode===9) { this.inviaFrame(corpo,10); continue; }
      if (opcode===8) return;
      if (opcode===1 || opcode===0) this.frammenti.push(corpo);
      if (fine && this.frammenti.length) {
        const testo=Buffer.concat(this.frammenti).toString('utf8'); this.frammenti=[];
        let messaggio; try { messaggio=JSON.parse(testo); } catch { continue; }
        if (messaggio.id && this.attese.has(messaggio.id)) {
          const attesa=this.attese.get(messaggio.id); this.attese.delete(messaggio.id);
          messaggio.error ? attesa.reject(new Error(`${attesa.method}: ${messaggio.error.message}`)) : attesa.resolve(messaggio.result);
        }
      }
    }
  }
  chiama(method, params={}) {
    const id=++this.id;
    this.inviaFrame(JSON.stringify({id,method,params}));
    return new Promise((resolvePromise,reject) => this.attese.set(id,{resolve:resolvePromise,reject,method}));
  }
  chiudi() { try { this.inviaFrame('',8); } catch {} this.socket.destroy(); }
}

async function attendiPagina() {
  for (let i=0;i<120;i++) {
    try {
      const pagine=await getJson('/json');
      const target=pagine.find(p => p.type==='page' && p.url.startsWith(indirizzoPagina));
      if (target) return target.webSocketDebuggerUrl;
    } catch {}
    await pausa(100);
  }
  throw new Error('Pagina Brave non raggiungibile');
}
async function valuta(cdp, expression) {
  const r=await cdp.chiama('Runtime.evaluate',{expression:`JSON.stringify(${expression})`,awaitPromise:true,returnByValue:true});
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value === undefined ? undefined : JSON.parse(r.result.value);
}
async function valutaDiretta(cdp, expression) {
  const r=await cdp.chiama('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
}
async function attendiRender(cdp,giorno,specie) {
  for (let i=0;i<180;i++) {
    const s=await valuta(cdp,'window.__funghiMap && window.__funghiMap.stato()');
    if (s?.giorno===giorno && s?.specie===specie && s?.rendered==='true') return s;
    await pausa(50);
  }
  throw new Error(`Render scaduto: ${specie} +${giorno}`);
}
async function screenshot(cdp,percorso) {
  await pausa(1400);
  const r=await cdp.chiama('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});
  await writeFile(percorso,Buffer.from(r.data,'base64'));
  const info=await stat(percorso);
  if (info.size<100000) throw new Error(`Screenshot sospetto: ${info.size} byte`);
  return info.size;
}

const browser=spawn(brave,[
  '--headless=new','--disable-gpu','--hide-scrollbars','--no-first-run','--disable-default-apps',
  `--user-data-dir=${profilo}`,`--remote-debugging-port=${porta}`,'--window-size=1440,1000',
  indirizzoPagina,
],{stdio:['ignore','ignore','ignore']});
let cdp;
try {
  cdp=await Cdp.collega(await attendiPagina());
  await cdp.chiama('Page.enable'); await cdp.chiama('Runtime.enable');
  await attendiRender(cdp,0,'porcini');
  for (let i=0;i<80;i++) {
    const pronto=await valuta(cdp,"document.querySelectorAll('.leaflet-tile-loaded').length > 0");
    if (pronto) break; await pausa(100);
  }
  const iniziale=await valuta(cdp,`({
    slider:document.querySelector('#giorno').value,
    porcini:document.querySelector('#specie-porcini').getAttribute('aria-pressed'),
    raster:document.querySelector('.leaflet-image-layer')?.naturalWidth || 0,
    tiles:document.querySelectorAll('.leaflet-tile-loaded').length,
    labels:document.querySelectorAll('.etichetta-luogo').length,
    sample:window.__funghiMap.campione(42.03,13.43)
  })`);
  if (iniziale.slider!=='0'||iniziale.porcini!=='true'||iniziale.raster<800||iniziale.tiles<1||iniziale.labels<1)
    throw new Error('Vista iniziale non valida: '+JSON.stringify(iniziale));
  await valuta(cdp,"(mappa.fire('mousemove',{latlng:L.latLng(42.03,13.43)}),true)");
  const hover=await valuta(cdp,"document.querySelector('#lettura').textContent");
  if (!hover.includes('42.03000 N')||!hover.includes('Percentile')&&!hover.includes('percentile'))
    throw new Error('Hover non valido: '+hover);
  const sizeOggi=await screenshot(cdp,screenshotOggi);

  await valuta(cdp,"(document.querySelector('#base-satellite').click(),true)");
  for (let i=0;i<100;i++) {
    const satellitePronto=await valuta(cdp,`({
      stato:window.__funghiMap.stato().base,
      premuto:document.querySelector('#base-satellite').getAttribute('aria-pressed'),
      esri:[...document.querySelectorAll('.leaflet-tile')].some(img => img.src.includes('World_Imagery') && img.complete && img.naturalWidth>0)
    })`);
    if (satellitePronto.stato==='satellite'&&satellitePronto.premuto==='true'&&satellitePronto.esri) break;
    if (i===99) throw new Error('Vista satellite non caricata: '+JSON.stringify(satellitePronto));
    await pausa(100);
  }

  await valuta(cdp,"(document.querySelector('#toggle-alberi').click(),mappa.setView([42.05,13.20],14),true)");
  for (let i=0;i<120;i++) {
    const forestePronte=await valuta(cdp,`({
      stato:window.__funghiMap.stato().alberi,
      premuto:document.querySelector('#toggle-alberi').getAttribute('aria-pressed'),
      senzaLegenda:document.querySelector('#legenda-foreste')===null,
      rasterForestale:[...document.querySelectorAll('.leaflet-image-layer')].some(img =>
        img.src.startsWith('data:image/png;base64,') && img.complete && img.naturalWidth>1000),
      tipo:window.__funghiMap.tipoForesta(L.latLng(42.05,13.20)).testo
    })`);
    if (forestePronte.stato===true&&forestePronte.premuto==='true'&&forestePronte.senzaLegenda&&
        forestePronte.rasterForestale&&forestePronte.tipo.includes('Faggeta montana')) break;
    if (i===119) throw new Error('Vista forestale non caricata: '+JSON.stringify(forestePronte));
    await pausa(100);
  }
  const tipoForesta=await valuta(cdp,`window.__funghiMap.tipoForesta(L.latLng(42.05,13.20))`);
  if (!tipoForesta?.testo?.includes('Faggeta montana')) throw new Error('Identify forestale non valido: '+JSON.stringify(tipoForesta));
  const richiesteInsicure=await valuta(cdp,`performance.getEntriesByType('resource')
    .map(r=>r.name).filter(url=>url.startsWith('http://catasto.'))`);
  if (richiesteInsicure.length) throw new Error('Richieste forestali HTTP: '+JSON.stringify(richiesteInsicure));
  await valuta(cdp,"(mappa.fire('mousemove',{latlng:L.latLng(42.05,13.20)}),true)");
  let hoverForesta='';
  for (let i=0;i<100;i++) {
    hoverForesta=await valuta(cdp,"document.querySelector('#lettura').textContent");
    if (hoverForesta.includes('Faggeta montana')) break;
    if (i===99) throw new Error('Hover forestale non valido: '+hoverForesta);
    await pausa(100);
  }
  const sizeForeste=await screenshot(cdp,screenshotForeste);
  await valuta(cdp,"(document.querySelector('#base-mappa').click(),mappa.setView([42.00,13.48],11),true)");

  const viste=[];
  for (const specie of ['porcini','mazze']) {
    await valuta(cdp,`(document.querySelector('#specie-${specie}').click(),true)`);
    for (let giorno=0;giorno<=9;giorno++) {
      await valuta(cdp,`(() => { const e=document.querySelector('#giorno'); e.value='${giorno}'; e.dispatchEvent(new Event('input',{bubbles:true})); return true; })()`);
      const stato=await attendiRender(cdp,giorno,specie);
      const campione=await valuta(cdp,'window.__funghiMap.campione(42.03,13.43)');
      if (![campione.percentile,campione.moltiplicatore,campione.pioggia].every(Number.isFinite))
        throw new Error(`Valori non validi ${specie} +${giorno}: ${JSON.stringify(campione)}`);
      viste.push({specie,giorno,data:stato.data,percentile:Number(campione.percentile.toFixed(2))});
    }
  }
  const finale=await valuta(cdp,`({
    slider:document.querySelector('#giorno').value,
    mazze:document.querySelector('#specie-mazze').getAttribute('aria-pressed'),
    giorno:document.body.dataset.giorno,specie:document.body.dataset.specie,
    rendered:document.body.dataset.rendered,raster:document.querySelector('.leaflet-image-layer')?.naturalWidth || 0,
    data:document.querySelector('#data-scelta').textContent
  })`);
  if (finale.slider!=='9'||finale.mazze!=='true'||finale.giorno!=='9'||finale.specie!=='mazze'||finale.rendered!=='true'||finale.raster<800)
    throw new Error('Vista finale non valida: '+JSON.stringify(finale));
  const hoverFinale=await valuta(cdp,"document.querySelector('#lettura').textContent");
  if (!hoverFinale.includes('Macrolepiota') || hoverFinale.includes('Porcini:'))
    throw new Error('Hover non aggiornato dopo il cambio specie: '+hoverFinale);

  // le funzioni aggiunte: punteggio spegnibile con un clic, legende
  // nascondibili con la casella, un ritrovamento salvato con la scheda,
  // disegnato come puntino rosso e poi eliminato (localStorage ripulito)
  const funzioniNuove=await valutaDiretta(cdp,`(async () => {
    const attesa=ms => new Promise(r => setTimeout(r,ms));
    const f=window.__funghiMap;
    document.querySelector('#toggle-punteggio').click();
    const punteggioSpento=f.stato().punteggio===false &&
      [...document.querySelectorAll('.leaflet-image-layer')].some(img => img.style.opacity==='0');
    document.querySelector('#toggle-punteggio').click();
    const punteggioRiacceso=f.stato().punteggio===true;
    document.querySelector('#nascondi-legende').click();
    const legendeNascoste=document.body.classList.contains('senza-legende') &&
      getComputedStyle(document.querySelector('.legenda')).display==='none' &&
      getComputedStyle(document.querySelector('.pannello')).display==='none' &&
      getComputedStyle(document.querySelector('#nascondi-legende')).display!=='none';
    document.querySelector('#nascondi-legende').click();
    const giornoPartenza=f.stato().giorno;
    document.querySelector('#tasto-play').click();
    const playAvviato=f.stato().riproduzione===true &&
      document.querySelector('#tasto-play').getAttribute('aria-pressed')==='true';
    for (let i=0;i<100 && f.stato().giorno===giornoPartenza;i++) await attesa(50);
    const playAvanza=f.stato().giorno!==giornoPartenza;
    document.querySelector('#tasto-play').click();
    const playFermato=f.stato().riproduzione===false;
    f.scegliGiorno(9);
    for (let i=0;i<100 && document.body.dataset.rendered!=='true';i++) await attesa(50);
    const prima=f.stato().ritrovamenti;
    f.apriScheda(L.latLng(42.03,13.43));
    const modaleAperta=document.querySelector('#modale-ritrovamento').classList.contains('aperta');
    document.querySelector('#campo-descrizione').value='test-browser';
    document.querySelector('#scheda-ritrovamento').dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));
    for (let i=0;i<100 && f.stato().ritrovamenti!==prima+1;i++) await attesa(20);
    const salvato=f.stato().ritrovamenti===prima+1;
    const pannelloRitrovamenti=Boolean(document.querySelector('.leaflet-ritrovamenti-pane canvas'));
    const registrato=f.ritrovamenti().find(r => r.descrizione==='test-browser');
    if (registrato) f.eliminaRitrovamento(registrato.id);
    const ripulito=f.stato().ritrovamenti===prima;
    return {punteggioSpento,punteggioRiacceso,legendeNascoste,playAvviato,playAvanza,playFermato,modaleAperta,salvato,pannelloRitrovamenti,ripulito};
  })()`);
  if (!Object.values(funzioniNuove).every(Boolean))
    throw new Error('Funzioni nuove non valide: '+JSON.stringify(funzioniNuove));

  const sizeSette=await screenshot(cdp,screenshotSette);
  console.log(JSON.stringify({ok:true,visteVerificate:viste.length,hover,iniziale,tipoForesta:tipoForesta.testo,finale,
    hoverFinale,hoverForesta,funzioniNuove,screenshots:{oggi:sizeOggi,macrolepiotaSette:sizeSette,foreste:sizeForeste},viste},null,2));
} finally {
  if (cdp) cdp.chiudi();
  browser.kill('SIGTERM');
  await pausa(800);
  if (!browser.killed) browser.kill('SIGKILL');
  try { await rm(profilo,{recursive:true,force:true,maxRetries:8,retryDelay:200}); } catch {}
}
