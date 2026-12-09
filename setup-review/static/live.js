/* SetupArena – Animationen v5: Admin/Stream aktiv, Zuschauer nach Systemeinstellung. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const hide = $('arena-hide'), restore = $('arena-restore');
  const dock = $('arena-dock') || document.querySelector('.stream-controls');
  function toggleDock(hidden) {
    if (!dock || !restore) return;
    dock.classList.toggle('arena-hidden', hidden);
    restore.hidden = !hidden;
    if (hidden) restore.focus(); else if (hide) hide.focus();
  }
  hide?.addEventListener('click', () => toggleDock(true));
  restore?.addEventListener('click', () => toggleDock(false));
  $('live-fullscreen')?.addEventListener('click', async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch { /* browser may disallow fullscreen */ }
  });

  function el(tag, text, cls) {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  }
  // The host and the private stream are presentation views. Their effects
  // are intentional even when the OS asks to reduce motion. Public viewers
  // keep their own accessibility preference.
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  function motionAllowed() {
    return document.body.classList.contains('stream') ||
      $('arena-live')?.dataset.host === '1' || !reducedMotion.matches;
  }
  const animations = new WeakMap();
  function settle(box) { animations.get(box)?.(); }
  function slideTo(box, node, direction = 1) {
    // Finish the previous transition before reusing a cached media element.
    settle(box);
    const old = box.querySelector('.arena-current');
    if (old === node) return;
    node.classList.add('arena-slide', 'arena-current');
    if (!old || !motionAllowed() || typeof node.animate !== 'function') {
      if (old?.tagName === 'VIDEO') old.pause();
      box.replaceChildren(node);
      return;
    }
    if (old.tagName === 'VIDEO') old.pause();
    old.classList.remove('arena-current');
    box.append(node);
    // Animate the individual translate property, not transform (which the
    // existing stylesheet deliberately resets). No layout or image resizing.
    const offset = direction < 0 ? -100 : 100;
    const options = {duration: 380, easing: 'cubic-bezier(.25,.65,.25,1)', fill: 'both'};
    let outgoing, incoming, done = false;
    function finish() {
      if (done) return;
      done = true;
      old.remove();
      outgoing?.cancel(); incoming?.cancel();
      animations.delete(box);
    }
    try {
      outgoing = old.animate([{translate:'0px 0px'}, {translate:`${-offset}% 0px`}], options);
      incoming = node.animate([{translate:`${offset}% 0px`}, {translate:'0px 0px'}], options);
      // A shared start time keeps the two edges together throughout the slide.
      const start = document.timeline.currentTime;
      if (start !== null) { outgoing.startTime = start; incoming.startTime = start; }
      animations.set(box, finish);
      incoming.finished.then(finish, finish);
    } catch { finish(); }
  }

  // Load the actual element offscreen, then reuse it. This also works when
  // media responses are marked no-store by the server.
  function loadMedia(kind, url) {
    const video = kind === 'video';
    const node = el(video ? 'video' : 'img');
    if (video) { node.controls = true; node.playsInline = true; node.preload = 'auto'; }
    else { node.alt = 'Gaming-Setup'; node.decoding = 'async'; }
    return new Promise((resolve, reject) => {
      let done = false, fallback;
      const timeout = setTimeout(() => finish(false), 20000);
      function finish(ok) {
        if (done) return;
        done = true;
        clearTimeout(timeout); clearTimeout(fallback);
        node.onload = node.onerror = node.onloadeddata = node.onloadedmetadata = null;
        if (ok) resolve(node); else { node.removeAttribute('src'); reject(Error('Medium konnte nicht geladen werden.')); }
      }
      node.onerror = () => finish(false);
      if (video) {
        node.onloadeddata = () => finish(true);
        // Some mobile browsers do not buffer video frames before user interaction.
        node.onloadedmetadata = () => { fallback = setTimeout(() => finish(true), 2500); };
      } else {
        node.onload = async () => {
          try { if (node.decode) await node.decode(); } catch { /* load already succeeded */ }
          finish(node.naturalWidth > 0);
        };
      }
      node.src = url;
    });
  }
  function addSwipe(box, move) {
    let start = null;
    box.addEventListener('touchstart', e => {
      start = e.touches.length === 1 && e.target.tagName !== 'VIDEO'
        ? [e.touches[0].clientX, e.touches[0].clientY] : null;
    }, {passive:true});
    box.addEventListener('touchcancel', () => { start = null; }, {passive:true});
    box.addEventListener('touchend', e => {
      if (!start || !e.changedTouches.length) { start = null; return; }
      const dx = e.changedTouches[0].clientX - start[0];
      const dy = e.changedTouches[0].clientY - start[1];
      start = null;
      if (Math.abs(dx) >= 55 && Math.abs(dx) > Math.abs(dy)*1.5) move(dx < 0 ? 1 : -1);
    }, {passive:true});
  }

  // Normal, private Stream-Modus (/stream): intercept only media links.
  // Setup navigation remains the existing server-side navigation.
  function initStream() {
    const box = document.querySelector('.stream .stage');
    const prev = $('prev-media'), next = $('next-media');
    const meta = document.querySelector('.stream-meta');
    if (!box || !prev || !next || !meta) return;
    box.classList.add('arena-carousel');
    const first = box.querySelector('img,video');
    if (first) {
      first.classList.add('arena-slide','arena-current');
      if (first.tagName === 'IMG') first.loading = 'eager';
    }
    const notice = el('p', '', 'arena-media-notice');
    notice.setAttribute('role','status'); notice.hidden = true;
    box.after(notice);
    const cache = new Map();
    let changing = false;
    const absolute = url => new URL(url, location.href).href;
    function index(url) { return Number(new URL(url, location.href).searchParams.get('m') || 0); }
    function validLink(link) { return index(link.href) !== index(location.href); }
    function getPage(url) {
      const key = absolute(url);
      if (!cache.has(key)) {
        const task = fetch(key, {cache:'no-store', credentials:'same-origin'}).then(async response => {
          if (!response.ok || response.redirected) throw Error('Seite konnte nicht geladen werden.');
          const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
          const media = doc.querySelector('.stream .stage img, .stream .stage video');
          if (!media || !doc.querySelector('.stream-meta') || !doc.getElementById('prev-media') || !doc.getElementById('next-media')) throw Error('Medium nicht verfügbar.');
          return {doc, kind:media.tagName === 'VIDEO' ? 'video' : 'image', url:absolute(media.getAttribute('src')), loaded:null};
        });
        cache.set(key, task);
        task.catch(() => { if (cache.get(key) === task) cache.delete(key); });
      }
      return cache.get(key);
    }
    function ensureMedia(page) {
      if (!page.loaded) {
        page.loaded = loadMedia(page.kind, page.url);
        page.loaded.catch(() => { page.loaded = null; });
      }
      return page.loaded;
    }
    function prefetch() {
      for (const link of [prev,next]) if (validLink(link)) {
        getPage(link.href).then(page => page.kind === 'image' ? ensureMedia(page) : null).catch(() => {});
      }
    }
    async function move(link, direction) {
      if (changing || !validLink(link)) return;
      changing = true;
      const url = link.href;
      notice.textContent = 'Medium wird geladen …'; notice.hidden = false;
      try {
        const page = await getPage(url);
        const node = await ensureMedia(page);
        slideTo(box, node, direction);
        const newMeta = page.doc.querySelector('.stream-meta');
        const label = meta.querySelector('div > .muted');
        const updatedLabel = newMeta.querySelector('div > .muted');
        if (label && updatedLabel) label.textContent = updatedLabel.textContent;
        const mediaInput = meta.querySelector('.stream-rate input[name="m"]');
        if (mediaInput) mediaInput.value = String(index(url));
        for (const id of ['prev-media','next-media','prev-setup','next-setup']) {
          const updated = page.doc.getElementById(id);
          if (updated && $(id)) $(id).setAttribute('href', updated.getAttribute('href'));
        }
        // Do not retain video downloads after leaving them.
        if (page.kind === 'video') page.loaded = null;
        history.pushState({arenaMedia:true}, '', url);
        notice.hidden = true;
        prefetch();
      } catch {
        notice.textContent = 'Medium konnte nicht geladen werden. Bitte erneut versuchen.';
      } finally { changing = false; }
    }
    for (const [link, direction] of [[prev,-1],[next,1]]) {
      link.addEventListener('click', e => {
        if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        e.preventDefault(); move(link,direction);
      });
    }
    addSwipe(box, direction => move(direction < 0 ? prev : next, direction));
    window.addEventListener('popstate', () => location.reload());
    prefetch();
  }
  initStream();

  // Public live page and admin host page: retain the existing synchronized vote logic.
  const root = $('arena-live');
  if (!root) return;
  const host = root.dataset.host === '1';
  let state = null, busy = false, fetching = false, stageKey = '', detailsKey = '', rankKey = '';
  const status = $('live-status'), error = $('live-error'), stage = $('live-stage'), details = $('live-details'), ballot = $('live-ballot'), result = $('live-result'), ranking = $('live-ranking'), scores = $('live-scores'), control = $('live-controls');
  const fmt = n => new Intl.NumberFormat('de-DE',{maximumFractionDigits:2,minimumFractionDigits:1}).format(n);
  function btn(label, action, extra = {}, disabled = false) { const b = el('button',label,'btn'); b.type='button'; b.disabled=disabled; b.addEventListener('click',()=>send(action,extra)); return b; }
  let stageBox = null, stageCaption = null, setupKey = '', shownIndex = 0, mediaGeneration = 0;
  let imageCache = new Map();
  function getLiveMedia(m) {
    if (m.kind === 'video') return loadMedia(m.kind,m.url);
    if (!imageCache.has(m.url)) {
      const cache = imageCache;
      const pending = loadMedia(m.kind,m.url);
      cache.set(m.url,pending);
      pending.catch(() => { if (cache.get(m.url) === pending) cache.delete(m.url); });
    }
    return imageCache.get(m.url);
  }
  function prefetchLive(setup, i) {
    for (const neighbor of [setup.media[i-1],setup.media[i+1]]) {
      if (neighbor?.kind === 'image') getLiveMedia(neighbor).catch(() => {});
    }
  }
  function renderStage(s, setup, active) {
    const currentSetup = JSON.stringify([s.event,s.sid,Boolean(setup)]);
    const medium = setup?.media?.[s.medium];
    const key = JSON.stringify([currentSetup,s.medium,medium?.url,s.phase==='finished']);
    if (key === stageKey) return;
    stageKey = key;
    const generation = ++mediaGeneration;
    if (!setup || currentSetup !== setupKey) {
      if (stageBox) { settle(stageBox); stageBox.querySelector('video')?.pause(); }
      stage.replaceChildren(); stageBox = stageCaption = null;
      imageCache = new Map(); setupKey = currentSetup; shownIndex = s.medium;
      if (!setup) {
        stage.append(el('p',active?'Dieses Setup ist nicht mehr verfügbar.':'Sobald die Live-Runde beginnt, erscheint hier das aktuelle Setup.','panel'));
        return;
      }
      stageBox = el('div',undefined,'arena-stage arena-carousel');
      stageCaption = el('p','','muted');
      stage.append(el('h2',setup.name),stageBox,stageCaption);
      if (host) addSwipe(stageBox, direction => {
        const i = state.medium + direction;
        if (state.setup && i >= 0 && i < state.setup.media.length) send('medium',{medium:i});
      });
    }
    if (!medium) {
      settle(stageBox); stageBox.replaceChildren(el('p','Keine Medien vorhanden.'));
      stageCaption.textContent = 'Keine Medien'; return;
    }
    const box = stageBox, caption = stageCaption;
    const label = `Medium ${s.medium+1} / ${setup.media.length}`;
    caption.textContent = `${label} · wird geladen …`;
    if (!box.querySelector('.arena-current')) box.replaceChildren(el('p','Medium wird geladen …'));
    getLiveMedia(medium).then(node => {
      if (generation !== mediaGeneration || box !== stageBox) { if (node.tagName === 'VIDEO') node.pause(); return; }
      if (!box.querySelector('.arena-current')) box.replaceChildren();
      slideTo(box,node,s.medium < shownIndex ? -1 : 1);
      shownIndex = s.medium;
      caption.textContent = label;
      prefetchLive(setup,s.medium);
    }).catch(() => {
      if (generation !== mediaGeneration || box !== stageBox) return;
      caption.textContent = `${label} · Laden fehlgeschlagen. Neuer Versuch …`;
      if (!box.querySelector('.arena-current')) box.replaceChildren(el('p','Medium konnte nicht geladen werden.'));
      stageKey = ''; // Retry on the next state poll.
    });
  }
  let resultKey = '', resultFrame = 0, revealing = false;
  function renderResult(s) {
    const visible = s.phase === 'result' && !!s.result;
    result.hidden = !visible;
    if (!visible) {
      cancelAnimationFrame(resultFrame); resultKey = ''; revealing = false; return;
    }
    const key = JSON.stringify([s.event,s.sid,s.result.average,s.result.votes]);
    if (key === resultKey) return;
    cancelAnimationFrame(resultFrame);
    resultKey = key;
    const target = Number(s.result.average);
    const number = el('div','0 / 10','arena-result-score');
    const progress = el('progress',undefined,'arena-result-progress');
    progress.max = 10; progress.value = 0;
    progress.setAttribute('aria-label','Bewertung von 10 Punkten');
    const info = el('p','Ergebnis wird angezeigt …');
    result.replaceChildren(el('h2','Ergebnis'),number,progress,info);
    revealing = true;
    let start = null;
    function finish() {
      number.textContent = `${fmt(target)} / 10`;
      progress.value = target;
      info.textContent = `${s.result.votes} Stimmen · Platz ${s.ranking.findIndex(x=>x.sid===s.sid)+1}`;
      revealing = false;
      ranking.hidden = !state.ranking.length || state.phase === 'voting';
    }
    if (!motionAllowed()) { finish(); return; }
    function tick(now) {
      if (resultKey !== key) return;
      if (start === null) start = now;
      const p = Math.min(1,Math.max(0,(now-start)/1800));
      const value = target * (1-Math.pow(1-p,3));
      number.textContent = `${fmt(value)} / 10`; progress.value = value;
      if (p < 1) resultFrame = requestAnimationFrame(tick); else finish();
    }
    resultFrame = requestAnimationFrame(tick);
  }
  let ballotKey = '', controlsKey = '';
  function render(s) {
    state=s;
    const active = s.phase === 'voting' || s.phase === 'result';
    const setup = active ? s.setup : null;
    status.textContent = s.phase==='idle'?'Noch keine Live-Runde gestartet.':s.phase==='finished'?'Live-Runde beendet.':`Setup ${s.position} von ${s.count} · ${s.phase==='voting'?'Abstimmung geöffnet':'Abstimmung abgeschlossen'}`;
    renderStage(s,setup,active);
    const dk=JSON.stringify(setup&&[setup.name,setup.hardware,setup.description,setup.value]);
    if(dk!==detailsKey){detailsKey=dk;details.replaceChildren();details.hidden=!setup;if(setup){details.append(el('h2','Hardware & Setup-Details'));if(setup.hardware)details.append(el('h3','Hardware'),el('p',setup.hardware,'arena-pre'));if(setup.value!==null&&setup.value!==undefined&&setup.value!=='')details.append(el('h3','Gesamtwert'),el('p',`${Number(setup.value).toLocaleString('de-DE')} €`,'arena-value'));if(setup.description)details.append(el('h3','Beschreibung'),el('p',setup.description,'arena-pre'));}}
    ballot.hidden=!(setup&&s.phase==='voting');
    const bk = JSON.stringify([ballot.hidden, s.event, s.sid, busy, s.voted]);
    if (bk !== ballotKey) {
      ballotKey = bk;
      scores.replaceChildren();
      if(!ballot.hidden){for(let i=1;i<=10;i++)scores.append(btn(String(i),'vote',{score:i},busy||s.voted));$('live-vote-info').textContent=s.voted?'Deine Stimme wurde gespeichert. Das Ergebnis erscheint nach Abschluss.':'Wähle 1 bis 10 Punkte. Jede Stimme zählt gleich viel.';}
    }
    renderResult(s);
    const rk=JSON.stringify(s.ranking);
    if(rk!==rankKey){rankKey=rk;ranking.replaceChildren();ranking.hidden=!s.ranking.length;if(s.ranking.length){ranking.append(el('h2',s.phase==='finished'?'Finale Rangliste':'Aktuelle Rangliste'));s.ranking.forEach((r,i)=>{const row=el('div',undefined,'entry');row.append(el('strong',`#${i+1} · ${r.name}`),el('span',`${fmt(r.average)} / 10 · ${r.votes} Stimmen`));ranking.append(row);});}}
    if(s.phase==='finished'&&s.ranking.length)ranking.querySelector('h2').textContent='Finale Rangliste';
    ranking.hidden=s.phase==='voting'||!s.ranking.length||revealing;
    const ck = JSON.stringify([s.event,s.sid,s.phase,s.medium,s.position,s.count,setup?.media?.length,busy,s.voted]);
    if (ck === controlsKey) return;
    controlsKey = ck;
    control.replaceChildren();
    if(host){
      if(!active)control.append(btn('Live-Runde starten','start',{},busy));
      else {
        control.append(btn('‹ Medium','medium',{medium:Math.max(0,s.medium-1)},busy||!setup||s.medium<=0),btn('Medium ›','medium',{medium:s.medium+1},busy||!setup||s.medium>=setup.media.length-1));
        if(s.phase==='voting')control.append(btn('Abstimmung abschließen','close',{},busy||!s.voted||!setup));
        if(s.phase==='result')control.append(btn(s.position>=s.count?'Rangliste abschließen':'Nächstes Setup','next',{},busy));
        control.append(btn('Live-Runde beenden','stop',{},busy));
      }
    }
  }
  let actionVersion = 0, refreshVersion = 0;
  async function refresh(force = false){
    if((fetching&&!force)||busy)return;fetching=true;
    const version=actionVersion, request=++refreshVersion;
    try{const r=await fetch('/live/state',{cache:'no-store'});if(!r.ok)throw Error();const s=await r.json();if(version===actionVersion&&request===refreshVersion&&!busy)render(s);}
    catch{if(version===actionVersion&&request===refreshVersion&&!busy){if(state)render(state);status.textContent='Verbindung unterbrochen. Erneuter Verbindungsversuch …';}}
    finally{if(request===refreshVersion)fetching=false;}
  }
  async function send(action,extra){
    if(busy||!state)return;
    if(action==='stop'&&!confirm('Live-Runde beenden? Bereits veröffentlichte Ergebnisse bleiben bis zum nächsten Start erhalten.'))return;
    if(action==='start'&&state.phase==='finished'&&!confirm('Neue Live-Runde starten? Die vorherige Live-Rangliste wird ersetzt.'))return;
    busy=true;actionVersion++;error.textContent='';render(state);
    try{const r=await fetch('/live/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,event:state.event,sid:state.sid,token:root.dataset.token,...extra})});const d=await r.json();if(!r.ok||d.error)throw Error(d.error||'Aktion fehlgeschlagen.');}
    catch(e){error.textContent=e.message||'Aktion fehlgeschlagen.';}
    finally{busy=false;await refresh(true);}
  }
  refresh();setInterval(refresh,2000);
})();
