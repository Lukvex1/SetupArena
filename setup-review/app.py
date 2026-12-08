import os, secrets, time, hmac, hashlib, html, json, shutil, subprocess, tempfile
import httpx
import asyncio
import re
from urllib.parse import urlsplit
from starlette.concurrency import run_in_threadpool
from pathlib import Path
from fastapi import FastAPI, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

ROOT=Path(__file__).resolve().parent
BRAND=os.environ.get('SETUP_BRAND','SetupArena')
SECURE=os.environ.get('SETUP_HTTPS','1')=='1'
UPLOADS_ENABLED=os.environ.get('SETUP_UPLOADS_ENABLED','0')=='1'
MAX_IMAGE=10_000_000; MAX_VIDEO=50_000_000; MAX_BODY=152_000_000
Image.MAX_IMAGE_PIXELS=40_000_000
SUPABASE_URL=os.environ.get('SUPABASE_URL','').strip().rstrip('/')
SUPABASE_KEY=os.environ.get('SUPABASE_SECRET_KEY','').strip()
PASSWORD=os.environ.get('SETUP_ADMIN_PASSWORD','')
if not SUPABASE_URL.startswith('https://') or not SUPABASE_KEY.startswith('sb_secret_') or not PASSWORD:
    raise RuntimeError('Set SUPABASE_URL, SUPABASE_SECRET_KEY and SETUP_ADMIN_PASSWORD in the server environment.')
# Stable session signing across restarts without writing a local secret file.
SECRET=hmac.new(SUPABASE_KEY.encode(),('setup-arena-session-v1:'+PASSWORD).encode(),hashlib.sha256).digest()
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
client=httpx.Client(base_url=SUPABASE_URL,headers={'apikey':SUPABASE_KEY},timeout=httpx.Timeout(90,connect=15),follow_redirects=False)

def api(method,path,**kwargs):
    res=client.request(method,path,**kwargs)
    if not res.is_success:
        print('Supabase error:',method,path.split('?')[0],res.status_code,flush=True)
        raise RuntimeError('Supabase request failed')
    return res.json() if res.content else None

def setups(**params):
    return api('GET','/rest/v1/arena_setups',params=params) or []

def bucket(kind): return 'videos' if kind=='video' else 'images'
def upload_media(kind,name,path):
    with path.open('rb') as f:
        api('POST',f'/storage/v1/object/{bucket(kind)}/{name}',content=f,headers={'Content-Type':'video/mp4' if kind=='video' else 'image/webp','Content-Length':str(path.stat().st_size),'x-upsert':'false'})
def delete_media(kind,names):
    if names: api('DELETE',f'/storage/v1/object/{bucket(kind)}',json={'prefixes':names})
def remove_media(ms):
    for kind in ('image','video'):
        delete_media(kind,[m['filename'] for m in ms if m['kind']==kind])

def esc(s): return html.escape(str(s or ''),quote=True)
def sign(s): return hmac.new(SECRET,s.encode(),hashlib.sha256).hexdigest()
def session(r):
    raw=r.cookies.get('setup_session',''); parts=raw.split('.')
    try:
        return len(parts)==3 and int(parts[0])>time.time() and hmac.compare_digest(sign('.'.join(parts[:2])),parts[2])
    except ValueError: return False

def csrf(r): return sign('csrf:'+r.cookies.get('setup_session',''))
def hidden(r): return f'<input type="hidden" name="csrf" value="{csrf(r)}">'
def allowed(r, f): return session(r) and hmac.compare_digest(str(f.get('csrf','')),csrf(r))
def go(path): return RedirectResponse(path,status_code=303)
def rate(key,count,window):
    key=sign('rate:'+key)
    return api('POST','/rest/v1/rpc/arena_rate',json={'p_key':key,'p_count':count,'p_window':window}) is True

def page(title,body,admin=False):
    return HTMLResponse(f'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)} · {esc(BRAND)}</title><link rel="stylesheet" href="/static/style.css"><script src="/static/app.js" defer></script></head><body><header><a class="brand" href="/">{esc(BRAND)}</a><nav><a href="/">Einsenden</a><a href="/admin">Admin</a></nav></header><main>{body}</main><footer>Community Setup Review · <a href="/privacy">Datenschutz & Hinweise</a></footer></body></html>''')
def error(msg,status=400):
    p=page('Hinweis',f'<section class="panel"><h1>Das hat nicht geklappt.</h1><p>{esc(msg)}</p><a class="btn" href="/">Zurück</a></section>'); p.status_code=status; return p

@app.middleware('http')
async def guards(r,call_next):
    if r.method=='POST':
        try: length=int(r.headers.get('content-length','0'))
        except ValueError: return PlainTextResponse('Ungültige Anfrage',400)
        if not r.headers.get('content-length'): return error('Dateigröße fehlt.',411)
        if length<0 or length>MAX_BODY: return error('Die Einsendung ist zu groß.',413)
        origin=r.headers.get('origin')
        # Render publishes the trusted external HTTPS URL independently of proxy headers.
        public_url=os.environ.get('RENDER_EXTERNAL_URL','').strip() or str(r.base_url)
        expected=urlsplit(public_url)
        if origin:
            try:
                actual=urlsplit(origin)
                if (actual.scheme.lower(),actual.netloc.lower()) != (expected.scheme.lower(),expected.netloc.lower()):
                    return error('Anfrage von fremder Website blockiert.',403)
            except ValueError:
                return error('Anfrage von fremder Website blockiert.',403)
    res=await call_next(r)
    res.headers['X-Content-Type-Options']='nosniff'; res.headers['Referrer-Policy']='same-origin'; res.headers['X-Frame-Options']='DENY'
    res.headers['Content-Security-Policy']="default-src 'self'; img-src 'self' blob:; media-src 'self' blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    if r.url.path.startswith(('/admin','/media','/stream')): res.headers['Cache-Control']='no-store'
    return res

@app.get('/')
def home(r:Request):
    response=page('Setup einschicken','''<section class="hero"><span class="eyebrow">COMMUNITY EVENT / SETUP CHECK</span><h1>Dein Setup.<br><em>Deine Bühne.</em></h1><p>Zeig uns deinen Gaming-Platz – vom gemütlichen Schreibtisch bis zum ultimativen Gaming-Room. Vielleicht bist du beim nächsten Setup Review live dabei!</p><div class="chips"><span>▧ Bis zu 5 Fotos</span><span>▶ Bis zu 2 Videos</span><span>✓ Private Einsendung</span></div></section><form class="panel" method="post" action="/submit" enctype="multipart/form-data" id="submit-form"><h2>Setup einschicken</h2><p class="muted">* Pflichtfelder</p><label>Twitch-Name *<input name="name" required maxlength="25" pattern="[A-Za-z0-9_]{2,25}" placeholder="Dein Twitch-Name"></label><label class="upload" for="files"><span class="upload-icon">＋</span><strong>Bilder und Videos auswählen *</strong><small>JPG, PNG, WEBP · MP4, MOV, WEBM<br>Fotos bis 10 MB, Videos bis 50 MB und 60 Sekunden</small></label><input id="files" class="file-input" name="files" type="file" multiple required accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm,.mov,.mp4,.webm"><div id="previews" class="previews"></div><p id="file-error" class="error" role="alert"></p><label>Hardware<textarea name="hardware" maxlength="1800" rows="3" placeholder="CPU, GPU, Monitore, Peripherie ..."></textarea></label><label>Was macht dein Setup besonders?<textarea name="description" maxlength="1800" rows="3" placeholder="Erzähl uns etwas darüber ..."></textarea></label><label>Geschätzter Gesamtwert (€) – freiwillig<input type="number" name="value" min="0" max="1000000" step="1" placeholder="z. B. 2500"></label><label class="trap">Website<input name="website" tabindex="-1" autocomplete="off"></label><label class="check"><input type="checkbox" name="consent" required value="yes"><span>Ich bin mit der Verarbeitung meiner Einsendung und der möglichen öffentlichen Präsentation meines Twitch-Namens, der Angaben und Medien im Livestream sowie in daraus entstehenden Aufzeichnungen und Clips einverstanden. Ich habe die <a href="/privacy">Hinweise</a> gelesen und besitze die notwendigen Rechte. *</span></label><button class="primary" id="send">Setup einschicken →</button><p class="muted center" id="upload-status">Deine Einsendung wird vor einer Veröffentlichung geprüft.</p></form>''')

    if not UPLOADS_ENABLED and not session(r):
        response.body=response.body.replace(b'<button class="primary" id="send">',b'<button class="primary" id="send" data-locked="1" disabled>')
        response.body=response.body.replace(b'Deine Einsendung wird vor einer Ver',b'Testversion: Uploads sind nur nach Admin-Anmeldung m\xc3\xb6glich. Deine Einsendung wird vor einer Ver')
        response.headers['content-length']=str(len(response.body))
    response.headers['Cache-Control']='no-store'
    return response

@app.get('/privacy')
def privacy():
    return page('Hinweise','''<section class="panel"><h1>Datenschutz & Hinweise</h1><p>Diese Vorlage ist noch nicht für die öffentliche Nutzung freigegeben. Der Betreiber muss vor Veröffentlichung seine vollständigen Kontakt- und Datenschutzangaben ergänzen, insbesondere Verantwortlicher, Rechtsgrundlage, Speicherdauer, Empfänger/Hosting, Betroffenenrechte und Widerrufsmöglichkeit.</p><p>Erfasst werden Twitch-Name, freiwillige Setup-Angaben, hochgeladene Medien, Zeitpunkt und Einwilligung. Die Einsendungen sind nur für den Admin sichtbar. Freigegebene Einsendungen können in Livestreams, Aufzeichnungen und Clips öffentlich erscheinen.</p><p>Bitte keine Adressen, privaten Dokumente, fremden Personen ohne Erlaubnis oder vertraulichen Informationen zeigen. Keine urheberrechtlich geschützte Musik ohne Erlaubnis verwenden.</p><a class="btn" href="/">Zurück</a></section>''')

async def save_upload(f, tmp):
    ext=Path(f.filename or '').suffix.lower(); is_image=ext in ('.jpg','.jpeg','.png','.webp'); is_video=ext in ('.mp4','.mov','.webm')
    if not (is_image or is_video): raise ValueError('Nicht unterstütztes Dateiformat.')
    limit=MAX_IMAGE if is_image else MAX_VIDEO; mid=secrets.token_hex(16); raw=tmp/(mid+ext); total=0
    with raw.open('wb') as out:
        while chunk:=await f.read(1024*1024):
            total+=len(chunk)
            if total>limit: raise ValueError('Eine Datei überschreitet die erlaubte Größe.')
            out.write(chunk)
    if not total: raise ValueError('Leere Datei.')
    if is_image:
        target=tmp/(mid+'.webp')
        # Avoid overwriting source when it already is WebP.
        target=tmp/(mid+'-clean.webp')
        try:
            with Image.open(raw) as im:
                if im.format not in ('JPEG','PNG','WEBP') or getattr(im,'is_animated',False): raise ValueError('Ungültiges oder animiertes Bild.')
                im=ImageOps.exif_transpose(im); im.thumbnail((3840,3840)); im.convert('RGB').save(target,'WEBP',quality=90)
        except Exception as e: raise ValueError('Bild konnte nicht gelesen werden.') from e
        if target.stat().st_size>MAX_IMAGE: raise ValueError('Verarbeitetes Bild ist zu groß.')
        return mid,'image',target
    if not shutil.which('ffprobe') or not shutil.which('ffmpeg'): raise ValueError('Video-Uploads erfordern FFmpeg auf dem Server. Bitte den Admin kontaktieren.')
    try:
        p=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration,format_name:stream=codec_type,width,height','-of','json',str(raw)],capture_output=True,timeout=20,check=True)
        info=json.loads(p.stdout); duration=float(info['format']['duration']); kinds=info['format']['format_name'].split(',')
        if not (0<duration<=60.05) or not any(k in kinds for k in ('mov','mp4','webm')) or not any(s.get('codec_type')=='video' for s in info['streams']): raise ValueError('Video ungültig oder länger als 60 Sekunden.')
        if any(s.get('width',0)*s.get('height',0)>4096*2304 for s in info['streams']): raise ValueError('Videoauflösung zu groß (maximal etwa 4K).')
        target=tmp/(mid+'-clean.mp4')
        subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(raw),'-map','0:v:0','-map','0:a:0?','-map_metadata','-1','-map_chapters','-1','-t','60','-vf',"scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",'-threads','2','-c:v','libx264','-preset','veryfast','-crf','23','-maxrate','4500k','-bufsize','9000k','-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-movflags','+faststart',str(target)],capture_output=True,check=True,timeout=240)
        if target.stat().st_size>MAX_VIDEO: raise ValueError('Verarbeitetes Video ist zu groß.')
        return mid,'video',target
    except (subprocess.SubprocessError, KeyError, TypeError, json.JSONDecodeError) as e: raise ValueError('Video konnte nicht verarbeitet werden.') from e

upload_lock=asyncio.Lock()
@app.post('/submit')
async def submit(r:Request):
    if upload_lock.locked(): return error('Ein anderer Upload wird verarbeitet. Bitte erneut versuchen.',429)
    async with upload_lock: return await process_submit(r)

async def process_submit(r:Request):
    import re
    if not UPLOADS_ENABLED and not session(r): return error('Uploads sind derzeit nur für angemeldete Admins freigegeben.',403)
    key='submit:'+(r.client.host if r.client else 'unknown')
    if not await run_in_threadpool(rate,key,5,3600): return error('Zu viele Einsendungen. Bitte später erneut versuchen.',429)
    try:
        async with r.form(max_files=7,max_fields=12) as f:
            name=str(f.get('name','')).strip(); hardware=str(f.get('hardware','')).strip(); desc=str(f.get('description','')).strip(); value=str(f.get('value','')).strip(); uploads=[x for x in f.getlist('files') if getattr(x,'filename',None)]
            if not re.fullmatch(r'[A-Za-z0-9_]{2,25}',name) or f.get('consent')!='yes' or f.get('website') or not uploads or len(hardware)>1800 or len(desc)>1800 or (value and (not value.isdecimal() or int(value)>1000000)): return error('Bitte prüfe die Pflichtfelder und Angaben.')
            images=sum(Path(x.filename).suffix.lower() in ('.jpg','.jpeg','.png','.webp') for x in uploads)
            if images>5 or len(uploads)-images>2: return error('Maximal 5 Bilder und 2 Videos.')
            sid=secrets.token_hex(12); moved=[]
            with tempfile.TemporaryDirectory() as d:
                results=[await save_upload(x,Path(d)) for x in uploads]
                try:
                    for mid,kind,path in results:
                        filename=mid+path.suffix
                        await run_in_threadpool(upload_media,kind,filename,path)
                        moved.append({'id':mid,'kind':kind,'filename':filename})
                    await run_in_threadpool(api,'POST','/rest/v1/arena_setups',json={'id':sid,'name':name,'hardware':hardware,'description':desc,'value':value,'consent':1,'created':int(time.time()),'media':moved})
                except Exception:
                    # If the insert outcome is uncertain, preserve the media rather than delete valid submissions.
                    try:
                        if not await run_in_threadpool(setups,id='eq.'+sid,select='id'):
                            await run_in_threadpool(remove_media,moved)
                    except Exception: print('Upload cleanup requires review:',sid,flush=True)
                    raise
    except ValueError as e: return error(str(e))
    except Exception as e:
        print('Upload error:',type(e).__name__,flush=True); return error('Einsendung konnte nicht verarbeitet werden. Bitte Dateigröße und Formate prüfen.',400)
    return page('Eingesendet','<section class="panel center"><div class="success">✓</div><h1>Setup angekommen!</h1><p>Danke fürs Mitmachen. Deine Einsendung wird vor dem Stream geprüft.</p><a class="btn" href="/">Zurück zur Startseite</a></section>')

@app.get('/admin')
def admin(r:Request, status:str='pending'):
    if not session(r): return page('Admin Login','<form method="post" action="/admin/login" class="panel narrow"><span class="eyebrow">PRIVATE AREA</span><h1>Admin Login</h1><label>Passwort<input type="password" name="password" required autocomplete="current-password"></label><button class="primary">Anmelden</button></form>')
    if status not in ('pending','approved','rated','archived','all'): status='pending'
    labels={'pending':'Neu','approved':'Freigegeben','rated':'Bewertet','archived':'Archiviert','all':'Alle'}
    all_rows=setups(select='*',order='created.desc,id.desc',limit=1000)
    counts={}
    for x in all_rows: counts[x['status']]=counts.get(x['status'],0)+1
    rows=[dict(x,n=len(x['media'])) for x in all_rows if status=='all' or x['status']==status]
    tabs=''.join(f'<a class="tab {"active" if k==status else ""}" href="/admin?status={k}">{v} · {sum(counts.values()) if k=="all" else counts.get(k,0)}</a>' for k,v in labels.items())
    items=''.join(f'<a class="entry" href="/admin/setup/{s["id"]}"><div><strong>{esc(s["name"])}</strong><small>{s["n"]} Medien · {labels[s["status"]]}</small></div><b>{str(s["rating"])+"/10" if s["rating"] is not None else "→"}</b></a>' for s in rows) or '<p class="muted">Hier gibt es noch keine Einsendungen.</p>'
    return page('Admin',f'<section class="hero compact"><span class="eyebrow">CONTROL ROOM</span><h1>Setup-Übersicht</h1><div class="actions"><a class="btn" href="/stream" target="_blank">Stream-Modus ↗</a><a class="btn" href="/admin/ranking">Rangliste</a><form method="post" action="/admin/logout">{hidden(r)}<button class="btn">Abmelden</button></form></div></section><section class="panel"><div class="tabs">{tabs}</div>{items}</section>')

@app.post('/admin/login')
async def login(r:Request):
    if not await run_in_threadpool(rate,'login:'+(r.client.host if r.client else 'unknown'),8,900): return error('Zu viele Login-Versuche.',429)
    async with r.form() as f:
        if not hmac.compare_digest(str(f.get('password','')).encode(),PASSWORD.encode()): return error('Falsches Passwort.',403)
    token=f'{int(time.time())+43200}.{secrets.token_hex(16)}'; res=go('/admin'); res.set_cookie('setup_session',token+'.'+sign(token),httponly=True,secure=SECURE,samesite='strict',max_age=43200); return res
@app.post('/admin/logout')
async def logout(r:Request):
    async with r.form() as f:
        if not allowed(r,f): return error('Nicht erlaubt.',403)
    res=go('/admin'); res.delete_cookie('setup_session'); return res

def get_setup(sid):
    if not re.fullmatch(r'[0-9a-f]{24}',sid): return None,[]
    rows=setups(id='eq.'+sid,limit=1)
    return (rows[0],rows[0]['media']) if rows else (None,[])
def media_html(m,sid):
    url='/media/'+sid+'/'+m['id']; return f'<video controls preload="metadata" playsinline src="{url}"></video>' if m['kind']=='video' else f'<img src="{url}" alt="Gaming-Setup" loading="lazy">'
def details(s):
    return ''.join(f'<div><span class="eyebrow">{label}</span><p>{esc(s[k])}{" €" if k=="value" else ""}</p></div>' for k,label in [('hardware','HARDWARE'),('description','BESCHREIBUNG'),('value','GESAMTWERT')] if s[k])
@app.get('/admin/setup/{sid}')
def detail(r:Request,sid:str):
    if not session(r): return go('/admin')
    s,ms=get_setup(sid)
    if not s: return error('Einsendung nicht gefunden.',404)
    opts=''.join(f'<option value="{v}" {"selected" if s["status"]==v else ""}>{l}</option>' for v,l in [('pending','Neu / nicht freigegeben'),('approved','Freigegeben'),('rated','Bewertet'),('archived','Archiviert')])
    score=''.join(f'<option value="{i}" {"selected" if s["rating"]==i else ""}>{i}/10</option>' for i in range(1,11))
    return page('Einsendung',f'<a href="/admin">← Übersicht</a><section class="panel"><h1>{esc(s["name"])}</h1><p class="muted">Einwilligung erteilt · {time.strftime("%d.%m.%Y %H:%M",time.localtime(s["created"]))}</p><div class="gallery">{"".join(media_html(m,sid) for m in ms)}</div><div class="details">{details(s)}</div></section><form class="panel" method="post" action="/admin/setup/{sid}">{hidden(r)}<h2>Verwaltung</h2><label>Status<select name="status">{opts}</select></label><label>Bewertung<select name="rating"><option value="">Noch nicht bewertet</option>{score}</select></label><label>Private Notiz<textarea name="note" maxlength="2000">{esc(s["note"])}</textarea></label><button class="primary">Speichern</button></form><form method="post" action="/admin/delete/{sid}" class="panel" data-confirm="Einsendung und alle Medien endgültig löschen?">{hidden(r)}<button class="danger">Einsendung endgültig löschen</button></form>')
@app.post('/admin/setup/{sid}')
async def update(r:Request,sid:str):
    if not re.fullmatch(r'[0-9a-f]{24}',sid): return error('Nicht gefunden.',404)
    async with r.form() as f:
        if not allowed(r,f): return error('Nicht erlaubt.',403)
        status=str(f.get('status','')); rating=str(f.get('rating','')); note=str(f.get('note',''))
        if status not in ('pending','approved','rated','archived') or rating not in ['']+[str(i) for i in range(1,11)] or len(note)>2000: return error('Ungültige Angaben.')
        if status=='rated' and not rating: return error('Bitte eine Bewertung auswählen.')
        await run_in_threadpool(api,'PATCH','/rest/v1/arena_setups',params={'id':'eq.'+sid},json={'status':status,'rating':int(rating) if rating else None,'note':note})
    return go('/admin/setup/'+sid)
@app.post('/admin/delete/{sid}')
async def delete(r:Request,sid:str):
    async with r.form() as f:
        if not allowed(r,f): return error('Nicht erlaubt.',403)
    s,ms=await run_in_threadpool(get_setup,sid)
    if s:
        await run_in_threadpool(remove_media,ms)
        await run_in_threadpool(api,'DELETE','/rest/v1/arena_setups',params={'id':'eq.'+sid})
    return go('/admin')
@app.get('/media/{sid}/{mid}')
def media(r:Request,sid:str,mid:str):
    if not session(r): return PlainTextResponse('Nicht erlaubt',403)
    s,ms=get_setup(sid)
    m=next((x for x in ms if x['id']==mid),None)
    if not m: return PlainTextResponse('Nicht gefunden',404)
    headers={'Accept-Encoding':'identity'}
    if r.headers.get('range'): headers['Range']=r.headers['range']
    upstream=client.send(client.build_request('GET',f"/storage/v1/object/authenticated/{bucket(m['kind'])}/{m['filename']}",headers=headers),stream=True)
    if upstream.status_code not in (200,206,416):
        upstream.close(); return PlainTextResponse('Medium nicht verfügbar',404)
    out={k:v for k,v in upstream.headers.items() if k.lower() in ('content-length','content-range','accept-ranges')}
    def chunks():
        try: yield from upstream.iter_raw()
        finally: upstream.close()
    return StreamingResponse(chunks(),status_code=upstream.status_code,headers=out,media_type='video/mp4' if m['kind']=='video' else 'image/webp')
@app.get('/admin/ranking')
def ranking(r:Request):
    if not session(r): return go('/admin')
    rows=setups(select='name,rating',status='in.(approved,rated,archived)',rating='not.is.null',order='rating.desc,created.asc',limit=1000)
    content=''.join(f'<div class="entry"><strong>#{i} · {esc(s["name"])}</strong><b>{s["rating"]}/10</b></div>' for i,s in enumerate(rows,1)) or '<p>Keine Bewertungen vorhanden.</p>'
    return page('Rangliste',f'<a href="/admin">← Übersicht</a><section class="panel"><h1>Rangliste</h1>{content}</section>')
@app.get('/stream')
def stream(r:Request, i:int=0, m:int=0):
    if not session(r): return go('/admin')
    rows=setups(status='in.(approved,rated)',order='created.asc,id.asc',limit=1000)
    if not rows: return page('Stream','<section class="panel center"><h1>Keine freigegebenen Setups</h1><a href="/admin">Zum Adminbereich</a></section>')
    i=max(0,min(i,len(rows)-1)); s=rows[i]; _,ms=get_setup(s['id']); m=max(0,min(m,len(ms)-1)); media=media_html(ms[m],s['id']) if ms else '<p>Keine Medien</p>'
    score=f'<span class="score">{s["rating"]}/10</span>' if s['rating'] else ''
    return HTMLResponse(f'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Stream · {esc(BRAND)}</title><link rel="stylesheet" href="/static/style.css"><script src="/static/app.js" defer></script></head><body class="stream"><div class="stream-head"><span class="brand">{esc(BRAND)}</span><span class="eyebrow">SETUP {i+1:02d} / {len(rows):02d}</span></div><div class="stage">{media}</div><div class="stream-meta"><div><h1>{esc(s['name'])}</h1><span class="muted">Community Setup · Medium {m+1}/{len(ms)}</span></div>{score}<div class="stream-details">{details(s)}</div></div><div class="stream-controls"><a id="prev-setup" class="btn" href="/stream?i={max(0,i-1)}">‹ Setup</a><a id="prev-media" class="btn" href="/stream?i={i}&amp;m={max(0,m-1)}">‹ Medium</a><a id="next-media" class="btn" href="/stream?i={i}&amp;m={min(len(ms)-1,m+1)}">Medium ›</a><a id="next-setup" class="btn" href="/stream?i={min(len(rows)-1,i+1)}">Setup ›</a><button class="btn" id="fullscreen">Vollbild</button><button class="btn" id="hide-controls">Leiste ausblenden</button></div></body></html>''')
