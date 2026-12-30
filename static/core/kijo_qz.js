/* A single local QZ Tray printing client for orders, sales and test receipts. */
(() => {
  'use strict';
  const config = document.getElementById('kijo-qz-config');
  if (!config) return;
  const en = document.documentElement.lang === 'en';
  const msg = (sw, english) => en ? english : sw;
  const storageKey = 'kijo.qz.printer';
  let initialized = false, connecting = null, busy = false, lastError = '';
  const messages = new Map();
  function savedPrinter() {
    try { return localStorage.getItem(storageKey) || config.dataset.printer || ''; }
    catch (_) { return config.dataset.printer || ''; }
  }
  function savePrinter(name) {
    try {
      if (name) localStorage.setItem(storageKey, name);
      else localStorage.removeItem(storageKey);
    } catch (_) { throw new Error(msg('Haiwezekani kuhifadhi printer kwenye browser.', 'This browser cannot save the printer.')); }
  }
  async function fetchText(url, opts = {}) {
    const res = await fetch(url, {cache:'no-store', credentials:'same-origin', ...opts});
    const text = await res.text();
    if (!res.ok || res.redirected) throw new Error(msg('Angalia mipangilio ya certificate na private key.', 'Check the certificate and private key in printer setup.'));
    return text.trim();
  }
  function setup() {
    if (initialized) return;
    if (!window.qz) throw new Error(msg('QZ Tray haipatikani.', 'QZ Tray library was not loaded.'));
    if (!window.crypto?.subtle) throw new Error(msg('Tumia localhost au HTTPS.', 'Use localhost or HTTPS.'));
    qz.security.setSignatureAlgorithm('SHA512');
    qz.security.setCertificatePromise((resolve, reject) => {
      fetchText(config.dataset.cert).then(cert => {
        if (!cert.includes('BEGIN CERTIFICATE')) throw new Error(msg('Certificate si sahihi.', 'Invalid certificate.'));
        resolve(cert);
      }).catch(e => { lastError=e.message; reject(e); });
    }, {rejectOnFailure:true});
    // Retain the exact original message so the server can inspect it before signing its hash.
    qz.api.setSha256Type(async raw => {
      const hash = [...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw)))].map(x => x.toString(16).padStart(2,'0')).join('');
      messages.set(hash, raw);
      if (messages.size > 25) messages.delete(messages.keys().next().value);
      return hash;
    });
    qz.security.setSignaturePromise(hash => (resolve, reject) => {
      const raw = messages.get(hash);
      messages.delete(hash);
      if (!raw) { reject(new Error('Missing QZ request')); return; }
      const csrf = document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';
      fetchText(config.dataset.sign, {method:'POST', headers:{'Content-Type':'application/json','X-CSRFToken':csrf,'X-Requested-With':'XMLHttpRequest'},body:raw})
        .then(resolve).catch(e=>{lastError=e.message;reject(e);});
    });
    initialized = true;
  }
  async function connect() {
    setup();
    if (connecting) return connecting;
    if (qz.websocket.isActive()) return;
    lastError='';
    connecting = qz.websocket.connect({retries:1,delay:1}).finally(()=>connecting=null);
    try { await connecting; }
    catch(e) { if(qz.websocket.isActive()){try{await qz.websocket.disconnect();}catch(_){}} throw new Error(lastError || msg('Fungua QZ Tray, kisha jaribu tena.', 'Open QZ Tray, then try again.')); }
  }
  async function printers() {
    await connect();
    lastError='';
    try {
      const found = await qz.printers.find();
      return (Array.isArray(found) ? found : [found]).filter(x => typeof x === 'string' && x.trim());
    } catch (e) { throw new Error(lastError || msg('Imeshindwa kupata printer.', 'Could not list printers.')); }
  }
  async function findPrinter() {
    const list=await printers();
    const saved=savedPrinter();
    if (saved) {
      if (!list.includes(saved)) throw new Error(msg('Printer iliyohifadhiwa haipo. Chagua printer tena.', 'Saved printer not found. Select a printer again.'));
      return saved;
    }
    const thermal=list.filter(name=>/x.?printer|\bxp[- ]|thermal|receipt|\bpos\b/i.test(name));
    if (thermal.length===1) return thermal[0];
    throw new Error(msg('Chagua printer kwenye mipangilio ya printer.', 'Choose your printer in printer settings.'));
  }
  async function send(payload, printer) {
    await connect();
    lastError='';
    const part=(flavor,data)=>({type:'raw',format:'command',flavor,data});
    const data=[part('hex','1B40'),part('hex','1B7410'),part('hex','1B2100'),
      part('base64',payload),part('hex','1B6403'),part('hex','1D5600')];
    try {
      await qz.print(qz.configs.create(printer,{encoding:'windows-1252',copies:1,margins:0,rasterize:false}),data);
    } catch(e) { throw new Error(lastError || msg('Haijatumwa kwa printer. Angalia QZ Tray na printer.', 'Print job not confirmed. Check QZ Tray and the printer.')); }
  }
  const status=document.getElementById('kijo-print-status');
  function setStatus(text, state='') {
    if (!status) return;
    status.textContent=text;
    status.dataset.state=state;
    status.hidden=!text;
  }
  const buttons=[...document.querySelectorAll('[data-kijo-print]')];
  async function printTicket() {
    if (busy) return;
    busy=true; buttons.forEach(b=>b.disabled=true);
    setStatus(msg('Inaunganisha QZ Tray…','Connecting to QZ Tray…'));
    try {
      const data=JSON.parse(document.getElementById('kijo-receipt-data').textContent);
      const printer=await findPrinter();
      setStatus(msg('Inatuma kwa printer…','Sending to printer…'));
      await send(data.base64,printer);
      setStatus(msg('Imetumwa kwa printer: ','Sent to printer: ')+printer,'ok');
    } catch(e) {
      setStatus(e.message || msg('Jaribu kuchapisha tena.','Try printing again.'),'error');
    } finally {
      busy=false; buttons.forEach(b=>b.disabled=false);
    }
  }
  buttons.forEach(b=>b.addEventListener('click',printTicket));
  // Print once on the redirect after creating an order or paying it, not after refresh or language change.
  if (config.dataset.auto==='1' && buttons.length) {
    const u=new URL(location.href); u.searchParams.delete('print');
    history.replaceState(null,'',u.pathname+u.search+u.hash);
    window.addEventListener('load',printTicket,{once:true});
  }
  const select=document.getElementById('kijo-printer-list');
  if (select) {
    const search=document.getElementById('kijo-printer-search'), save=document.getElementById('kijo-printer-save'), test=document.getElementById('kijo-printer-test');
    const current=document.getElementById('kijo-saved-printer');
    const show=()=>current.textContent=savedPrinter() || msg('Bado hujachagua','Not selected');
    show();
    search.addEventListener('click',async()=>{
      search.disabled=true; save.disabled=true; test.disabled=true;
      setStatus(msg('Inatafuta printer…','Finding printers…'));
      try {
        const list=await printers();
        select.replaceChildren(new Option(msg('Chagua printer','Choose printer'),''));
        list.forEach(name=>select.add(new Option(name,name)));
        if (list.includes(savedPrinter())) select.value=savedPrinter();
        select.disabled=!list.length;
        save.disabled=!select.value; test.disabled=!select.value;
        setStatus(list.length?msg('Chagua printer ya risiti.','Choose the receipt printer.'):msg('Hakuna printer iliyopatikana.','No printers found.'),list.length?'ok':'error');
      } catch(e){setStatus(e.message,'error');}
      finally{search.disabled=false;}
    });
    select.addEventListener('change',()=>{save.disabled=test.disabled=!select.value;});
    save.addEventListener('click',()=>{try{savePrinter(select.value);show();setStatus(msg('Printer imehifadhiwa.','Printer saved.'),'ok');}catch(e){setStatus(e.message,'error');}});
    test.addEventListener('click',async()=>{
      if (busy || !select.value) return;
      busy=true; search.disabled=save.disabled=test.disabled=select.disabled=true;
      setStatus(msg('Inatuma jaribio…','Sending test…'));
      try{await send(test.dataset.payload,select.value);setStatus(msg('Jaribio limetumwa kwa printer.','Test sent to printer.'),'ok');}
      catch(e){setStatus(e.message,'error');}
      finally{busy=false;search.disabled=save.disabled=test.disabled=select.disabled=false;}
    });
  }
  window.KijoPrinter={printers,printTicket};
})();
