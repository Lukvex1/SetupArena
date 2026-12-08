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
    try { if (document.fullscreenElement) await document.exitFullscreen(); else await document.documentElement.requestFullscreen(); } catch { /* browser may disallow fullscreen */ }
  });
  const root = $('arena-live');
  if (!root) return;
  const host = root.dataset.host === '1';
  let state = null, busy = false, fetching = false, stageKey = '', detailsKey = '', rankKey = '';
  const status = $('live-status'), error = $('live-error'), stage = $('live-stage'), details = $('live-details'), ballot = $('live-ballot'), result = $('live-result'), ranking = $('live-ranking'), scores = $('live-scores'), control = $('live-controls');
  const fmt = n => new Intl.NumberFormat('de-DE',{maximumFractionDigits:2,minimumFractionDigits:1}).format(n);
  function el(tag, text, cls) { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n; }
  function btn(label, action, extra = {}, disabled = false) { const b = el('button',label,'btn'); b.type='button'; b.disabled=disabled; b.addEventListener('click',()=>send(action,extra)); return b; }
  function render(s) {
    state=s;
    const active = s.phase === 'voting' || s.phase === 'result';
    const setup = active ? s.setup : null;
    status.textContent = s.phase==='idle'?'Noch keine Live-Runde gestartet.':s.phase==='finished'?'Live-Runde beendet.':`Setup ${s.position} von ${s.count} · ${s.phase==='voting'?'Abstimmung geöffnet':'Abstimmung abgeschlossen'}`;
    const medium=setup?.media?.[s.medium];
    const key=JSON.stringify([s.event,s.sid,medium?.url,Boolean(setup),s.phase==='finished']);
    if(key!==stageKey){
      stageKey=key; stage.replaceChildren();
      if(setup){
        stage.append(el('h2',setup.name));
        const box=el('div',undefined,'arena-stage');
        if(medium){ const media=el(medium.kind==='video'?'video':'img'); media.src=medium.url; if(medium.kind==='video'){media.controls=true;media.playsInline=true;media.preload='metadata';}else media.alt='Gaming-Setup'; box.append(media); }
        else box.append(el('p','Keine Medien vorhanden.'));
        stage.append(box,el('p',`Medium ${setup.media.length?s.medium+1:0} / ${setup.media.length}`,'muted'));
      } else stage.append(el('p',active?'Dieses Setup ist nicht mehr verfügbar.':'Sobald die Live-Runde beginnt, erscheint hier das aktuelle Setup.','panel'));
    }
    const dk=JSON.stringify(setup&&[setup.name,setup.hardware,setup.description,setup.value]);
    if(dk!==detailsKey){detailsKey=dk;details.replaceChildren();details.hidden=!setup;if(setup){details.append(el('h2','Hardware & Setup-Details'));if(setup.hardware)details.append(el('h3','Hardware'),el('p',setup.hardware,'arena-pre'));if(setup.value!==null&&setup.value!==undefined&&setup.value!=='')details.append(el('h3','Gesamtwert'),el('p',`${Number(setup.value).toLocaleString('de-DE')} €`,'arena-value'));if(setup.description)details.append(el('h3','Beschreibung'),el('p',setup.description,'arena-pre'));}}
    ballot.hidden=!(setup&&s.phase==='voting');
    scores.replaceChildren();
    if(!ballot.hidden){for(let i=1;i<=10;i++)scores.append(btn(String(i),'vote',{score:i},busy||s.voted));$('live-vote-info').textContent=s.voted?'Deine Stimme wurde gespeichert. Das Ergebnis erscheint nach Abschluss.':'Wähle 1 bis 10 Punkte. Jede Stimme zählt gleich viel.';}
    result.hidden=!(s.phase==='result'&&s.result);
    if(!result.hidden){result.replaceChildren(el('h2','Ergebnis'),el('div',`${fmt(s.result.average)} / 10`,'arena-result-score'),el('p',`${s.result.votes} Stimmen · Platz ${s.ranking.findIndex(x=>x.sid===s.sid)+1}`));}
    const rk=JSON.stringify(s.ranking);
    if(rk!==rankKey){rankKey=rk;ranking.replaceChildren();ranking.hidden=!s.ranking.length;if(s.ranking.length){ranking.append(el('h2',s.phase==='finished'?'Finale Rangliste':'Aktuelle Rangliste'));s.ranking.forEach((r,i)=>{const row=el('div',undefined,'entry');row.append(el('strong',`#${i+1} · ${r.name}`),el('span',`${fmt(r.average)} / 10 · ${r.votes} Stimmen`));ranking.append(row);});}}
    if(s.phase==='finished'&&s.ranking.length)ranking.querySelector('h2').textContent='Finale Rangliste';
    if(s.phase==='voting')ranking.hidden=true;
    else ranking.hidden=!s.ranking.length;
    control.replaceChildren();
    if(host){
      if(!active)control.append(btn('Live-Runde starten','start',{},busy));
      else {
        control.append(btn('‹ Medium','medium',{medium:Math.max(0,s.medium-1)},busy||!setup||s.medium<=0),btn('Medium ›','medium',{medium:s.medium+1},busy||!setup||s.medium>=setup.media.length-1));
        if(s.phase==='voting')control.append(btn('Abstimmung abschließen','close',{},busy||!s.voted||!setup));
        if(s.phase==='result')control.append(btn(s.position>=s.count?'Rangliste abschließen':'Nächstes Setup','next',{},busy));
        const stop=btn('Live-Runde beenden','stop',{},busy);stop.addEventListener('click',()=>{}, {once:true});control.append(stop);
      }
    }
  }
  async function refresh(){
    if(fetching||busy)return;fetching=true;
    try{const r=await fetch('/live/state',{cache:'no-store'});if(!r.ok)throw Error();const s=await r.json();render(s);}
    catch{status.textContent='Verbindung unterbrochen. Erneuter Verbindungsversuch …';}
    finally{fetching=false;}
  }
  async function send(action,extra){
    if(busy||!state)return;
    if(action==='stop'&&!confirm('Live-Runde beenden? Bereits veröffentlichte Ergebnisse bleiben bis zum nächsten Start erhalten.'))return;
    if(action==='start'&&state.phase==='finished'&&!confirm('Neue Live-Runde starten? Die vorherige Live-Rangliste wird ersetzt.'))return;
    busy=true;error.textContent='';render(state);
    try{const r=await fetch('/live/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,event:state.event,sid:state.sid,token:root.dataset.token,...extra})});const d=await r.json();if(!r.ok||d.error)throw Error(d.error||'Aktion fehlgeschlagen.');}
    catch(e){error.textContent=e.message||'Aktion fehlgeschlagen.';}
    finally{busy=false;await refresh();}
  }
  refresh();setInterval(refresh,2000);
})();
