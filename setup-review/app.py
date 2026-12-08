import os, secrets, sqlite3, time, hmac, hashlib, html, json, shutil, subprocess, tempfile
from pathlib import Path
from contextlib import contextmanager
from fastapi import FastAPI, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get('SETUP_DATA', str(ROOT/'data'))).resolve(); DATA.mkdir(parents=True,exist_ok=True)
MEDIA=DATA/'media'; MEDIA.mkdir(exist_ok=True)
BRAND=os.environ.get('SETUP_BRAND','SETUP REVIEW'); SECURE=os.environ.get('SETUP_HTTPS','0')=='1'
MAX_IMAGE=10*1024**2; MAX_VIDEO=100*1024**2; MAX_BODY=255*1024**2
Image.MAX_IMAGE_PIXELS=40_000_000

def persistent(name, n):
    p=DATA/name
    if not p.exists():
        p.write_text(secrets.token_urlsafe(n)); p.chmod(0o600)
    return p.read_text().strip()
SECRET=persistent('session.key',32).encode()
PASSWORD=os.environ.get('SETUP_ADMIN_PASSWORD') or persistent('admin-password.txt',18)
if not os.environ.get('SETUP_ADMIN_PASSWORD'): print('Admin-Passwort: '+str(DATA/'admin-password.txt'),flush=True)
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
@contextmanager
def db():
    conn=sqlite3.connect(DATA/'setups.sqlite3'); conn.row_factory=sqlite3.Row; conn.execute('PRAGMA foreign_keys=ON')
    try:
        yield conn; conn.commit()
    finally: conn.close()
with db() as c:
    c.executescript('''CREATE TABLE IF NOT EXISTS setups(id TEXT PRIMARY KEY, name TEXT NOT NULL, hardware TEXT, description TEXT, value TEXT, consent INTEGER, created INTEGER, status TEXT DEFAULT 'pending', rating INTEGER, note TEXT DEFAULT ''); CREATE TABLE IF NOT EXISTS media(id TEXT PRIMARY KEY, setup_id TEXT REFERENCES setups(id) ON DELETE CASCADE, kind TEXT, filename TEXT); CREATE TABLE IF NOT EXISTS attempts(key TEXT, stamp INTEGER);''')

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
def rate(key, count, window):
    now=int(time.time())
    with db() as c:
        c.execute('DELETE FROM attempts WHERE stamp<?',(now-86400,))
        if c.execute('SELECT count(*) FROM attempts WHERE key=? AND stamp>?',(key,now-window)).fetchone()[0]>=count: return False
        c.execute('INSERT INTO attempts VALUES (?,?)',(key,now)); return True

def page(title,body,admin=False):
    return HTMLResponse(f'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)} · {esc(BRAND)}</title><link rel="stylesheet" href="/static/style.css"><script src="/static/app.js" defer></script></head><body><header><a class="brand" href="/">{esc(BRAND)}</a><nav><a href="/">Einsenden</a><a href="/admin">Admin</a></nav></header><main>{body}</main><footer>Community Setup Review · <a href="/privacy">Datenschutz & Hinweise</a></footer></body></html>''')
def error(msg,status=400):
    p=page('Hinweis',f'<section class="panel"><h1>Das hat nicht geklappt.</h1><p>{esc(msg)}</p><a class="btn" href="/">Zurück</a></section>'); p.status_code=status; return p

@app.middleware('http')
async def guards(r,call_next):
    if r.method=='POST':
        try: length=int(r.headers.get('content-length','0'))
        except ValueError: return PlainTextResponse('Ungültige Anfrage',400)
        if length>MAX_BODY: return error('Die Einsendung ist zu groß.',413)
        origin=r.headers.get('origin')
        if origin and origin.rstrip('/') != str(r.base_url).rstrip('/'):
            # With a reverse proxy, configure trusted forwarded headers and HTTPS.
            return error('Anfrage von fremder Website blockiert.',403)
    res=await call_next(r)
    res.headers['X-Content-Type-Options']='nosniff'; res.headers['Referrer-Policy']='no-referrer'; res.headers['X-Frame-Options']='DENY'
    res.headers['Content-Security-Policy']="default-src 'self'; img-src 'self' blob:; media-src 'self' blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    if r.url.path.startswith(('/admin','/media','/stream')): res.headers['Cache-Control']='no-store'
    return res

@app.get('/')
def home():
    return page('Setup einschicken','''<section class="hero"><span class="eyebrow">COMMUNITY EVENT / SETUP CHECK</span><h1>Dein Setup.<br><em>Deine Bühne.</em></h1><p>Zeig uns deinen Gaming-Platz – vom gemütlichen Schreibtisch bis zum ultimativen Gaming-Room. Vielleicht bist du beim nächsten Setup Review live dabei!</p><div class="chips"><span>▧ Bis zu 5 Fotos</span><span>▶ Bis zu 2 Videos</span><span>✓ Private Einsendung</span></div></section><form class="panel" method="post" action="/submit" enctype="multipart/form-data" id="submit-form"><h2>Setup einschicken</h2><p class="muted">* Pflichtfelder</p><label>Twitch-Name *<input name="name" required maxlength="25" pattern="[A-Za-z0-9_]{2,25}" placeholder="Dein Twitch-Name"></label><label class="upload" for="files"><span class="upload-icon">＋</span><strong>Bilder und Videos auswählen *</strong><small>JPG, PNG, WEBP · MP4, MOV, WEBM<br>Fotos bis 10 MB, Videos bis 100 MB und 60 Sekunden</small></label><input id="files" class="file-input" name="files" type="file" multiple required accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm,.mov,.mp4,.webm"><div id="previews" class="previews"></div><p id="file-error" class="error" role="alert"></p><label>Hardware<textarea name="hardware" maxlength="1800" rows="3" placeholder="CPU, GPU, Monitore, Peripherie ..."></textarea></label><label>Was macht dein Setup besonders?<textarea name="description" maxlength="1800" rows="3" placeholder="Erzähl uns etwas darüber ..."></textarea></label><label>Geschätzter Gesamtwert (€) – freiwillig<input type="number" name="value" min="0" max="1000000" step="1" placeholder="z. B. 2500"></label><label class="trap">Website<input name="website" tabindex="-1" autocomplete="off"></label><label class="check"><input type="checkbox" name="consent" required value="yes"><span>Ich bin mit der Verarbeitung meiner Einsendung und der möglichen öffentlichen Präsentation meines Twitch-Namens, der Angaben und Medien im Livestream sowie in daraus entstehenden Aufzeichnungen und Clips einverstanden. Ich habe die <a href="/privacy">Hinweise</a> gelesen und besitze die notwendigen Rechte. *</span></label><button class="primary" id="send">Setup einschicken →</button><p class="muted center" id="upload-status">Deine Einsendung wird vor einer Veröffentlichung geprüft.</p></form>''')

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
        return mid,'image',target
    if not shutil.which('ffprobe') or not shutil.which('ffmpeg'): raise ValueError('Video-Uploads erfordern FFmpeg auf dem Server. Bitte den Admin kontaktieren.')
    try:
        p=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration,format_name:stream=codec_type,width,height','-of','json',str(raw)],capture_output=True,timeout=20,check=True)
        info=json.loads(p.stdout); duration=float(info['format']['duration']); kinds=info['format']['format_name'].split(',')
        if not (0<duration<=60.05) or not any(k in kinds for k in ('mov','mp4','webm')) or not any(s.get('codec_type')=='video' for s in info['streams']): raise ValueError('Video ungültig oder länger als 60 Sekunden.')
        if any(s.get('width',0)*s.get('height',0)>4096*2304 for s in info['streams']): raise ValueError('Videoauflösung zu groß (maximal etwa 4K).')
        target=tmp/(mid+'-clean.mp4')
        subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(raw),'-map','0:v:0','-map','0:a:0?','-map_metadata','-1','-map_chapters','-1','-t','60','-vf',"scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",'-c:v','libx264','-preset','veryfast','-crf','23','-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-movflags','+faststart',str(target)],capture_output=True,check=True,timeout=240)
        return mid,'video',target
    except (subprocess.SubprocessError, KeyError, TypeError, json.JSONDecodeError) as e: raise ValueError('Video konnte nicht verarbeitet werden.') from e

@app.post('/submit')
async def submit(r:Request):
    import re
    key='submit:'+(r.client.host if r.client else 'unknown')
    if not rate(key,5,3600): return error('Zu viele Einsendungen. Bitte später erneut versuchen.',429)
    try:
        async with r.form(max_files=7,max_fields=12) as f:
            name=str(f.get('name','')).strip(); hardware=str(f.get('hardware','')).strip(); desc=str(f.get('description','')).strip(); value=str(f.get('value','')).strip(); uploads=[x for x in f.getlist('files') if getattr(x,'filename',None)]
            if not re.fullmatch(r'[A-Za-z0-9_]{2,25}',name) or f.get('consent')!='yes' or f.get('website') or not uploads or len(hardware)>1800 or len(desc)>1800 or (value and (not value.isdecimal() or int(value)>1000000)): return error('Bitte prüfe die Pflichtfelder und Angaben.')
            images=sum(Path(x.filename).suffix.lower() in ('.jpg','.jpeg','.png','.webp') for x in uploads)
            if images>5 or len(uploads)-images>2: return error('Maximal 5 Bilder und 2 Videos.')
            sid=secrets.token_hex(12); moved=[]
            with tempfile.TemporaryDirectory(dir=DATA) as d:
                results=[await save_upload(x,Path(d)) for x in uploads]
                try:
                    with db() as c:
                        c.execute('INSERT INTO setups(id,name,hardware,description,value,consent,created) VALUES(?,?,?,?,?,?,?)',(sid,name,hardware,desc,value,1,int(time.time())))
                        for mid,kind,path in results:
                            dest=MEDIA/(mid+path.suffix); shutil.move(path,dest); moved.append(dest); c.execute('INSERT INTO media VALUES(?,?,?,?)',(mid,sid,kind,dest.name))
                except Exception:
                    for p in moved: p.unlink(missing_ok=True)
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
    with db() as c:
        counts={x['status']:x['n'] for x in c.execute('SELECT status,count(*) n FROM setups GROUP BY status')}; rows=c.execute('SELECT s.*,(SELECT count(*) FROM media m WHERE m.setup_id=s.id) n FROM setups s '+('' if status=='all' else 'WHERE status=? ')+'ORDER BY created DESC',() if status=='all' else (status,)).fetchall()
    tabs=''.join(f'<a class="tab {"active" if k==status else ""}" href="/admin?status={k}">{v} · {sum(counts.values()) if k=="all" else counts.get(k,0)}</a>' for k,v in labels.items())
    items=''.join(f'<a class="entry" href="/admin/setup/{s["id"]}"><div><strong>{esc(s["name"])}</strong><small>{s["n"]} Medien · {labels[s["status"]]}</small></div><b>{str(s["rating"])+"/10" if s["rating"] is not None else "→"}</b></a>' for s in rows) or '<p class="muted">Hier gibt es noch keine Einsendungen.</p>'
    return page('Admin',f'<section class="hero compact"><span class="eyebrow">CONTROL ROOM</span><h1>Setup-Übersicht</h1><div class="actions"><a class="btn" href="/stream" target="_blank">Stream-Modus ↗</a><a class="btn" href="/admin/ranking">Rangliste</a><form method="post" action="/admin/logout">{hidden(r)}<button class="btn">Abmelden</button></form></div></section><section class="panel"><div class="tabs">{tabs}</div>{items}</section>')

@app.post('/admin/login')
async def login(r:Request):
    if not rate('login:'+(r.client.host if r.client else 'unknown'),8,900): return error('Zu viele Login-Versuche.',429)
    async with r.form() as f:
        if not hmac.compare_digest(str(f.get('password','')).encode(),PASSWORD.encode()): return error('Falsches Passwort.',403)
    token=f'{int(time.time())+43200}.{secrets.token_hex(16)}'; res=go('/admin'); res.set_cookie('setup_session',token+'.'+sign(token),httponly=True,secure=SECURE,samesite='strict',max_age=43200); return res
@app.post('/admin/logout')
async def logout(r:Request):
    async with r.form() as f:
        if not allowed(r,f): return error('Nicht erlaubt.',403)
    res=go('/admin'); res.delete_cookie('setup_session'); return res

def get_setup(sid):
    with db() as c: return c.execute('SELECT * FROM setups WHERE id=?',(sid,)).fetchone(),c.execute('SELECT * FROM media WHERE setup_id=?',(sid,)).fetchall()
def media_html(m):
    url='/media/'+m['id']; return f'<video controls preload="metadata" playsinline src="{url}"></video>' if m['kind']=='video' else f'<img src="{url}" alt="Gaming-Setup" loading="lazy">'
def details(s):
    return ''.join(f'<div><span class="eyebrow">{label}</span><p>{esc(s[k])}{" €" if k=="value" else ""}</p></div>' for k,label in [('hardware','HARDWARE'),('description','BESCHREIBUNG'),('value','GESAMTWERT')] if s[k])
@app.get('/admin/setup/{sid}')
def detail(r:Request,sid:str):
    if not session(r): return go('/admin')
    s,ms=get_setup(sid)
    if not s: return error('Einsendung nicht gefunden.',404)
    opts=''.join(f'<option value="{v}" {"selected" if s["status"]==v else ""}>{l}</option>' for v,l in [('pending','Neu / nicht freigegeben'),('approved','Freigegeben'),('rated','Bewertet'),('archived','Archiviert')])
    score=''.join(f'<option value="{i}" {"selected" if s["rating"]==i else ""}>{i}/10</option>' for i in range(1,11))
    return page('Einsendung',f'<a href="/admin">← Übersicht</a><section class="panel"><h1>{esc(s["name"])}</h1><p class="muted">Einwilligung erteilt · {time.strftime("%d.%m.%Y %H:%M",time.localtime(s["created"]))}</p><div class="gallery">{"".join(media_html(m) for m in ms)}</div><div class="details">{details(s)}</div></section><form class="panel" method="post" action="/admin/setup/{sid}">{hidden(r)}<h2>Verwaltung</h2><label>Status<select name="status">{opts}</select></label><label>Bewertung<select name="rating"><option value="">Noch nicht bewertet</option>{score}</select></label><label>Private Notiz<textarea name="note" maxlength="2000">{esc(s["note"])}</textarea></label><button class="primary">Speichern</button></form><form method="post" action="/admin/delete/{sid}" class="panel" data-confirm="Einsendung und alle Medien endgültig löschen?">{hidden(r)}<button class="danger">Einsendung endgültig löschen</button></form>')
@app.post('/admin/setup/{sid}')
async def update(r:Request,sid:str):
    async with r.form() as f:
        if not allowed(r,f): return error('Nicht erlaubt.',403)
        status=str(f.get('status','')); rating=str(f.get('rating','')); note=str(f.get('note',''))
        if status not in ('pending','approved','rated','archived') or rating not in ['']+[str(i) for i in range(1,11)] or len(note)>2000: return error('Ungültige Angaben.')
        if status=='rated' and not rating: return error('Bitte eine Bewertung auswählen.')
        with db() as c: c.execute('UPDATE setups SET status=?,rating=?,note=? WHERE id=?',(status,int(rating) if rating else None,note,sid))
    return go('/admin/setup/'+sid)
@app.post('/admin/delete/{sid}')
async def delete(r:Request,sid:str):
    async with r.form() as f:
        if not allowed(r,f): return error('Nicht erlaubt.',403)
    with db() as c:
        ms=c.execute('SELECT filename FROM media WHERE setup_id=?',(sid,)).fetchall(); c.execute('DELETE FROM setups WHERE id=?',(sid,))
    for m in ms: (MEDIA/m['filename']).unlink(missing_ok=True)
    return go('/admin')
@app.get('/media/{mid}')
def media(r:Request,mid:str):
    if not session(r): return PlainTextResponse('Nicht erlaubt',403)
    with db() as c: m=c.execute('SELECT * FROM media WHERE id=?',(mid,)).fetchone()
    if not m or not (MEDIA/m['filename']).is_file(): return PlainTextResponse('Nicht gefunden',404)
    return FileResponse(MEDIA/m['filename'],media_type='video/mp4' if m['kind']=='video' else 'image/webp')
@app.get('/admin/ranking')
def ranking(r:Request):
    if not session(r): return go('/admin')
    with db() as c: rows=c.execute("SELECT name,rating FROM setups WHERE status IN ('approved','rated','archived') AND rating IS NOT NULL ORDER BY rating DESC,created ASC").fetchall()
    content=''.join(f'<div class="entry"><strong>#{i} · {esc(s["name"])}</strong><b>{s["rating"]}/10</b></div>' for i,s in enumerate(rows,1)) or '<p>Keine Bewertungen vorhanden.</p>'
    return page('Rangliste',f'<a href="/admin">← Übersicht</a><section class="panel"><h1>Rangliste</h1>{content}</section>')
@app.get('/stream')
def stream(r:Request, i:int=0, m:int=0):
    if not session(r): return go('/admin')
    with db() as c: rows=c.execute("SELECT * FROM setups WHERE status IN ('approved','rated') ORDER BY created ASC,id ASC").fetchall()
    if not rows: return page('Stream','<section class="panel center"><h1>Keine freigegebenen Setups</h1><a href="/admin">Zum Adminbereich</a></section>')
    i=max(0,min(i,len(rows)-1)); s=rows[i]; _,ms=get_setup(s['id']); m=max(0,min(m,len(ms)-1)); media=media_html(ms[m]) if ms else '<p>Keine Medien</p>'
    score=f'<span class="score">{s["rating"]}/10</span>' if s['rating'] else ''
    return HTMLResponse(f'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Stream · {esc(BRAND)}</title><link rel="stylesheet" href="/static/style.css"><script src="/static/app.js" defer></script></head><body class="stream"><div class="stream-head"><span class="brand">{esc(BRAND)}</span><span class="eyebrow">SETUP {i+1:02d} / {len(rows):02d}</span></div><div class="stage">{media}</div><div class="stream-meta"><div><h1>{esc(s['name'])}</h1><span class="muted">Community Setup · Medium {m+1}/{len(ms)}</span></div>{score}<div class="stream-details">{details(s)}</div></div><div class="stream-controls"><a id="prev-setup" class="btn" href="/stream?i={max(0,i-1)}">‹ Setup</a><a id="prev-media" class="btn" href="/stream?i={i}&amp;m={max(0,m-1)}">‹ Medium</a><a id="next-media" class="btn" href="/stream?i={i}&amp;m={min(len(ms)-1,m+1)}">Medium ›</a><a id="next-setup" class="btn" href="/stream?i={min(len(rows)-1,i+1)}">Setup ›</a><button class="btn" id="fullscreen">Vollbild</button><button class="btn" id="hide-controls">Leiste ausblenden</button></div></body></html>''')
