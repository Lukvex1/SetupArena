import os, secrets, time, hmac, hashlib, html, json, shutil, subprocess, tempfile
import httpx
import asyncio
import re
from urllib.parse import urlsplit
from starlette.concurrency import run_in_threadpool
from pathlib import Path
from fastapi import FastAPI, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, PlainTextResponse, JSONResponse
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
        print('Supabase error:', method, path.split('?')[0], res.status_code, res.text[:1000] if path == '/rest/v1/rpc/arena_live_action' else '', flush=True)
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
    return HTMLResponse(f'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)} · {esc(BRAND)}</title><link rel="stylesheet" href="/static/style.css"><link rel="stylesheet" href="/static/live.css?v=4"><script src="/static/app.js" defer></script><script src="/static/live.js?v=5" defer></script></head><body><header><a class="brand" href="/">{esc(BRAND)}</a><nav><a href="/">Einsenden</a><a href="/live">Live-Bewertung</a><a href="/admin">Admin</a></nav></header><main>{body}</main><footer>Community Setup Review · <a href="/privacy">Datenschutz & Hinweise</a> · <a href="https://mein.online-impressum.de/lukvex/">Impressum</a></footer></body></html>''')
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
    if r.url.path.startswith(('/admin','/media','/stream','/live')): res.headers['Cache-Control']='no-store'
    return res

@app.get('/')
def home(r:Request):
    response=page('Setup einschicken','''<section class="hero"><span class="eyebrow">COMMUNITY EVENT / SETUP CHECK</span><h1>Dein Setup.<br><em>Deine Bühne.</em></h1><p>Zeig uns deinen Gaming-Platz – vom gemütlichen Schreibtisch bis zum ultimativen Gaming-Room. Vielleicht bist du beim nächsten Setup Review live dabei!</p><div class="chips"><span>▧ Bis zu 5 Fotos</span><span>▶ Bis zu 2 Videos</span><span>✓ Private Einsendung</span></div></section><form class="panel" method="post" action="/submit" enctype="multipart/form-data" id="submit-form"><h2>Setup einschicken</h2><p class="muted">* Pflichtfelder</p><label>Twitch-Name *<input name="name" required maxlength="25" pattern="[A-Za-z0-9_]{2,25}" placeholder="Dein Twitch-Name"></label><label class="upload" for="files"><span class="upload-icon">＋</span><strong>Bilder und Videos auswählen *</strong><small>JPG, PNG, WEBP · MP4, MOV, WEBM<br>Fotos bis 10 MB, Videos bis 50 MB und 60 Sekunden</small></label><input id="files" class="file-input" name="files" type="file" multiple required accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm,.mov,.mp4,.webm"><div id="previews" class="previews"></div><p id="file-error" class="error" role="alert"></p><fieldset class="arena-fields"><legend>Hardware (freiwillig)</legend><label>Prozessor<input name="hw_cpu" maxlength="200"></label><label>Grafikkarte<input name="hw_gpu" maxlength="200"></label><label>Arbeitsspeicher<input name="hw_ram" maxlength="200"></label><label>Mainboard<input name="hw_board" maxlength="200"></label><label>Speicher<input name="hw_storage" maxlength="200"></label><label>Monitore<input name="hw_monitors" maxlength="200"></label><label>Peripherie<input name="hw_peripherals" maxlength="200"></label><label>Sonstige Hardware<input name="hw_other" maxlength="200"></label></fieldset><label>Was macht dein Setup besonders?<textarea name="description" maxlength="1800" rows="3" placeholder="Erzähl uns etwas darüber ..."></textarea></label><label>Geschätzter Gesamtwert (€) – freiwillig<input type="number" name="value" min="0" max="1000000" step="1" placeholder="z. B. 2500"></label><label class="trap">Website<input name="website" tabindex="-1" autocomplete="off"></label><label class="check"><input type="checkbox" name="consent" required value="yes"><span>Ich bin mit der Verarbeitung meiner Einsendung und der möglichen öffentlichen Präsentation meines Twitch-Namens, der Angaben und Medien im Livestream sowie in daraus entstehenden Aufzeichnungen und Clips einverstanden. Ich habe die <a href="/privacy">Hinweise</a> gelesen und besitze die notwendigen Rechte. *</span></label><label class="check"><input type="checkbox" name="live_consent" value="yes"><span>Ich erlaube zusätzlich die öffentliche Anzeige meines Twitch-Namens, meiner Angaben, Bilder und Videos auf der SetupArena-Live-Abstimmungsseite sowie die Veröffentlichung meines Abstimmungsergebnisses dort. Freiwillig.</span></label><label class="check"><input type="checkbox" name="age_consent" required value="yes"><span>Ich bin mindestens 16 Jahre alt oder meine Erziehungsberechtigten haben der Datenverarbeitung zugestimmt. Weitere erforderliche Zustimmungen zur Teilnahme liegen vor. *</span></label><button class="primary" id="send">Setup einschicken →</button><p class="muted center" id="upload-status">Deine Einsendung wird vor einer Veröffentlichung geprüft.</p></form>''')

    if not UPLOADS_ENABLED and not session(r):
        response.body=response.body.replace(b'<button class="primary" id="send">',b'<button class="primary" id="send" data-locked="1" disabled>')
        response.body=response.body.replace(b'Deine Einsendung wird vor einer Ver',b'Testversion: Uploads sind nur nach Admin-Anmeldung m\xc3\xb6glich. Deine Einsendung wird vor einer Ver')
        response.headers['content-length']=str(len(response.body))
    response.headers['Cache-Control']='no-store'
    return response

@app.get('/privacy')
def privacy():
    return page('Datenschutz & Hinweise','''<section class="panel"><h1>Datenschutz & Hinweise</h1>
<h2>1. Verantwortlicher und Kontakt</h2><p>SetupArena wird von Lukvex betrieben. Name und Anschrift des Verantwortlichen findest du im <a href="https://mein.online-impressum.de/lukvex/">Impressum</a>. Kontakt für Datenschutzanfragen und Widerrufe: <a href="mailto:lukvex@mail.online-impressum.de">lukvex@mail.online-impressum.de</a>.</p>
<h2>2. Besuch der Website und Sicherheit</h2><p>Beim Abruf werden technisch notwendige Verbindungsdaten wie IP-Adresse, Zeitpunkt und angeforderte Ressourcen verarbeitet. Zur Begrenzung missbräuchlicher Anfragen werden insbesondere aus IP-Adressen abgeleitete, kryptografisch geschützte Kennungen und Anfragezähler verwendet. Zweck ist der sichere und zuverlässige Betrieb der Website. Rechtsgrundlage hierfür ist Art. 6 Abs. 1 lit. f DSGVO (berechtigtes Interesse an Betrieb und Schutz der Website).</p>
<h2>3. Setup-Einsendungen und Veröffentlichung</h2><p>Wir verarbeiten deinen Twitch-Namen, hochgeladene Bilder und Videos, freiwillige Hardware-Angaben, Beschreibung, geschätzten Wert, Zeitpunkt, Einwilligungen und gegebenenfalls Bewertungen. Die Verarbeitung dient der Durchführung der Setup-Bewertung. Rechtsgrundlage für die einwilligungsbasierte Verarbeitung und Veröffentlichung ist Art. 6 Abs. 1 lit. a DSGVO. Einsendungen sind zunächst nur für den Betreiber sichtbar und werden vor einer Veröffentlichung geprüft. Mit deiner Einwilligung können deine Angaben und Medien im Twitch-Livestream sowie in Aufzeichnungen und Clips öffentlich erscheinen. Mit einer zusätzlichen freiwilligen Einwilligung können sie zusammen mit deinem Ergebnis auf der öffentlichen SetupArena-Live-Abstimmungsseite erscheinen. Ohne die erforderlichen Pflichtangaben und Einwilligungen ist eine Einsendung nicht möglich; die zusätzlichen Angaben und die Live-Einwilligung sind freiwillig. Ohne Live-Einwilligung ist keine Teilnahme an der öffentlichen Online-Abstimmung über dein Setup möglich.</p>
<p>Öffentlich gezeigte Inhalte können von Zuschauern weltweit gesehen und von Dritten kopiert werden. Twitch verarbeitet Daten in eigener Verantwortung; siehe <a href="https://www.twitch.tv/p/de-de/legal/privacy-notice/">Twitch-Datenschutzhinweise</a>.</p>
<h2>4. Live-Abstimmung und Cookies</h2><p>Für die Live-Abstimmung wird eine zufällige signierte Browser-Kennung (arena_voter, Laufzeit 30 Tage) gespeichert, um Mehrfachstimmen zu begrenzen. Auf dem Server werden eine daraus abgeleitete Kennung und die Punktzahl verarbeitet. Ergebnisse werden als Durchschnitt und Rangliste veröffentlicht. Für den geschützten Adminbereich wird ein Sitzungscookie (setup_session, Laufzeit 12 Stunden) verwendet. Die Verarbeitung zur Durchführung und Absicherung der Abstimmung und Anmeldung beruht auf Art. 6 Abs. 1 lit. f DSGVO. Soweit Cookies für einen ausdrücklich gewünschten Dienst unbedingt erforderlich sind, erfolgt ihre Speicherung nach § 25 Abs. 2 Nr. 2 TDDDG; andernfalls ist eine Einwilligung erforderlich. Die Anwendung enthält keine eigenen Werbe- oder Analyse-Cookies. Cookies können in den Browsereinstellungen gelöscht werden; ohne die Abstimmungskennung ist eine Stimmabgabe nicht möglich.</p>
<h2>5. Hosting und Empfänger</h2><p>Die Website und Upload-Verarbeitung werden bei Render (gewählte Region Frankfurt, Deutschland) betrieben. Datenbank und Medien werden bei Supabase (gewählte Region Irland, eu-west-1) gespeichert. Beide Anbieter und ihre Unterauftragnehmer können im Rahmen der Leistungserbringung auch außerhalb des EWR Daten verarbeiten. Für solche Übermittlungen sind die jeweils anwendbaren Garantien nach Art. 44 ff. DSGVO erforderlich, insbesondere Angemessenheitsbeschlüsse oder Standardvertragsklauseln. Informationen zu den vorgesehenen Garantien und den Auftragsverarbeitungsbedingungen: <a href="https://render.com/dpa">Render</a> und <a href="https://supabase.com/legal/customer-resources/data-processing-addendum">Supabase</a>. Weitere Informationen oder eine Kopie der einschlägigen Garantien kannst du über die Kontaktadresse anfragen.</p>
<h2>6. Speicherdauer</h2><p>Die Einsendungen einschließlich der gespeicherten Medien und zugehörigen Bewertungen sollen spätestens 30 Tage nach Abschluss des jeweiligen Events aus der aktiven Anwendung gelöscht werden. Bei einem wirksamen Widerruf erfolgt die Löschung früher, soweit keine andere Rechtsgrundlage oder Aufbewahrungspflicht besteht. Live-Abstimmungsdaten werden beim Start einer neuen Runde zurückgesetzt und unterliegen ebenfalls dem Löschkonzept. Technische Sicherheitsdaten werden nur so lange aufbewahrt, wie sie für den jeweiligen Sicherheitszweck erforderlich sind. Bereits veröffentlichte Aufzeichnungen und Clips sowie Sicherungskopien sind gesondert zu berücksichtigen; eine vollständige Löschung fremder Kopien kann nicht garantiert werden.</p>
<h2>7. Minderjährige und Rechte an Medien</h2><p>Es gibt keine pauschale Altersgrenze von 18 Jahren. Wenn du unter 16 bist, ist für die einwilligungsbasierte Verarbeitung im Rahmen dieses Online-Dienstes grundsätzlich die Zustimmung deiner Erziehungsberechtigten erforderlich. Soweit für Minderjährige darüber hinaus eine Zustimmung erforderlich ist, hole sie vor der Teilnahme ein. Bitte lade keine privaten Dokumente, Adressen, vertraulichen Informationen oder Aufnahmen anderer Personen ohne deren Erlaubnis hoch. Verwende keine fremden urheberrechtlich geschützten Inhalte ohne die erforderlichen Rechte.</p>
<h2>8. Deine Datenschutzrechte</h2><p>Du kannst nach Maßgabe der DSGVO Auskunft (Art. 15), Berichtigung (Art. 16), Löschung (Art. 17), Einschränkung (Art. 18) und Datenübertragbarkeit (Art. 20) verlangen. Du kannst einer Verarbeitung auf Grundlage berechtigter Interessen unter den Voraussetzungen des Art. 21 DSGVO widersprechen. Eine Einwilligung kannst du jederzeit mit Wirkung für die Zukunft widerrufen (Art. 7 Abs. 3 DSGVO); die Rechtmäßigkeit der vorherigen Verarbeitung bleibt unberührt. Wende dich hierzu an die oben genannte Kontaktadresse. Du hast außerdem ein Beschwerderecht bei einer Datenschutzaufsichtsbehörde (Art. 77 DSGVO), beispielsweise beim <a href="https://www.lda.bayern.de/">Bayerischen Landesamt für Datenschutzaufsicht</a>.</p>
<a class="btn" href="/">Zurück</a></section>''')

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
        async with r.form(max_files=7,max_fields=24) as f:
            name=str(f.get('name','')).strip(); hardware='\n'.join(label+': '+str(f.get('hw_'+key,'')).strip() for key,label in [('cpu', 'Prozessor'), ('gpu', 'Grafikkarte'), ('ram', 'Arbeitsspeicher'), ('board', 'Mainboard'), ('storage', 'Speicher'), ('monitors', 'Monitore'), ('peripherals', 'Peripherie'), ('other', 'Sonstige Hardware')] if str(f.get('hw_'+key,'')).strip()) or str(f.get('hardware','')).strip(); desc=str(f.get('description','')).strip(); value=str(f.get('value','')).strip(); uploads=[x for x in f.getlist('files') if getattr(x,'filename',None)]
            if not re.fullmatch(r'[A-Za-z0-9_]{2,25}',name) or f.get('consent')!='yes' or f.get('age_consent')!='yes' or f.get('website') or not uploads or len(hardware)>1800 or len(desc)>1800 or (value and (not value.isdecimal() or int(value)>1000000)): return error('Bitte prüfe die Pflichtfelder und Angaben.')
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
                    await run_in_threadpool(api,'POST','/rest/v1/arena_setups',json={'id':sid,'name':name,'hardware':hardware,'description':desc,'value':value,'consent':1,'live_consent':f.get('live_consent')=='yes','created':int(time.time()),'media':moved})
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
    return page('Admin',f'<section class="hero compact"><span class="eyebrow">CONTROL ROOM</span><h1>Setup-Übersicht</h1><div class="actions"><a class="btn" href="/stream">Stream-Modus</a><a class="btn primary" href="/admin/live">Live-Modus</a><a class="btn" href="/admin/ranking">Rangliste</a><form method="post" action="/admin/logout">{hidden(r)}<button class="btn">Abmelden</button></form></div></section><section class="panel"><div class="tabs">{tabs}</div>{items}</section>')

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
def live_revoke_html(r,s):
    return '<label class="check"><input type="checkbox" name="revoke_live" value="yes"> Live-Einwilligung widerrufen</label>' if s.get("live_consent") else ""
def details(s):
    return ''.join(f'<div><span class="eyebrow">{label}</span><p>{esc(s[k])}{" €" if k=="value" else ""}</p></div>' for k,label in [('hardware','HARDWARE'),('description','BESCHREIBUNG'),('value','GESAMTWERT')] if s[k])
@app.get('/admin/setup/{sid}')
def detail(r:Request,sid:str):
    if not session(r): return go('/admin')
    s,ms=get_setup(sid)
    if not s: return error('Einsendung nicht gefunden.',404)
    opts=''.join(f'<option value="{v}" {"selected" if s["status"]==v else ""}>{l}</option>' for v,l in [('pending','Neu / nicht freigegeben'),('approved','Freigegeben'),('rated','Bewertet'),('archived','Archiviert')])
    score=''.join(f'<option value="{i}" {"selected" if s["rating"]==i else ""}>{i}/10</option>' for i in range(1,11))
    return page('Einsendung',f'<a href="/admin">← Übersicht</a><section class="panel"><h1>{esc(s["name"])}</h1><p class="muted">Einwilligung erteilt · {time.strftime("%d.%m.%Y %H:%M",time.localtime(s["created"]))}</p><div class="gallery">{"".join(media_html(m,sid) for m in ms)}</div><div class="details">{details(s)}</div></section><form class="panel" method="post" action="/admin/setup/{sid}">{hidden(r)}<h2>Verwaltung</h2><p class="muted">Öffentliche Live-Einwilligung: {"Ja" if s.get("live_consent") else "Nein"}</p>{live_revoke_html(r,s)}<label>Status<select name="status">{opts}</select></label><label>Bewertung<select name="rating"><option value="">Noch nicht bewertet</option>{score}</select></label><label>Private Notiz<textarea name="note" maxlength="2000">{esc(s["note"])}</textarea></label><button class="primary">Speichern</button></form><form method="post" action="/admin/delete/{sid}" class="panel" data-confirm="Einsendung und alle Medien endgültig löschen?">{hidden(r)}<button class="danger">Einsendung endgültig löschen</button></form>')
@app.post('/admin/setup/{sid}')
async def update(r:Request,sid:str):
    if not re.fullmatch(r'[0-9a-f]{24}',sid): return error('Nicht gefunden.',404)
    async with r.form() as f:
        if not allowed(r,f): return error('Nicht erlaubt.',403)
        status=str(f.get('status','')); rating=str(f.get('rating','')); note=str(f.get('note',''))
        if status not in ('pending','approved','rated','archived') or rating not in ['']+[str(i) for i in range(1,11)] or len(note)>2000: return error('Ungültige Angaben.')
        if status=='rated' and not rating: return error('Bitte eine Bewertung auswählen.')
        await run_in_threadpool(api,'PATCH','/rest/v1/arena_setups',params={'id':'eq.'+sid},json={'status':status,'rating':int(rating) if rating else None,'note':note,**({'live_consent':False} if f.get('revoke_live')=='yes' else {})})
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
    return serve_media(r,sid,mid)

def serve_media(r,sid,mid,public=False):
    s,ms=get_setup(sid)
    if public and not live_eligible(s): return PlainTextResponse('Nicht erlaubt',403)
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
@app.post('/stream/rate/{sid}')
async def stream_rate(r:Request,sid:str):
    if not session(r): return go('/admin')
    if not re.fullmatch(r'[0-9a-f]{24}',sid): return error('Nicht gefunden.',404)
    async with r.form() as f:
        if not allowed(r,f): return error('Nicht erlaubt.',403)
        try:
            rating=int(f.get('rating','')); i=int(f.get('i','0')); m=int(f.get('m','0'))
        except (ValueError,TypeError): return error('Ungültige Bewertung.')
        if not 1<=rating<=10 or not 0<=i<1000 or not 0<=m<7: return error('Ungültige Bewertung.')
        s,_=await run_in_threadpool(get_setup,sid)
        if not s or s['status'] not in ('approved','rated'): return error('Setup nicht freigegeben.',404)
        await run_in_threadpool(api,'PATCH','/rest/v1/arena_setups',params={'id':'eq.'+sid,'status':'in.(approved,rated)'},json={'rating':rating})
    return go(f'/stream?i={i}&m={m}')

@app.get('/stream')
def stream(r:Request, i:int=0, m:int=0):
    if not session(r): return go('/admin')
    rows=setups(status='in.(approved,rated)',order='created.asc,id.asc',limit=1000)
    if not rows: return page('Stream','<section class="panel center"><h1>Keine freigegebenen Setups</h1><a href="/admin">Zum Adminbereich</a></section>')
    i=max(0,min(i,len(rows)-1)); s=rows[i]; _,ms=get_setup(s['id']); m=max(0,min(m,len(ms)-1)); media=media_html(ms[m],s['id']) if ms else '<p>Keine Medien</p>'
    score=f'<span class="score">{s["rating"]}/10</span>' if s['rating'] else ''
    rating_buttons=''.join(f'<button type="submit" name="rating" value="{n}" class="btn {"arena-rating-selected" if s["rating"]==n else ""}" aria-label="{n} von 10 Punkten">{n}</button>' for n in range(1,11))
    rate_form=f'<form class="stream-rate" method="post" action="/stream/rate/{esc(s["id"])}">{hidden(r)}<input type="hidden" name="i" value="{i}"><input type="hidden" name="m" value="{m}"><h2>Deine Bewertung</h2><div class="arena-scores">{rating_buttons}</div><p class="muted">{("Gespeichert: "+str(s["rating"])+" / 10") if s["rating"] else "Wähle 1 bis 10 Punkte."}</p></form>'
    return HTMLResponse(f'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Stream · {esc(BRAND)}</title><link rel="stylesheet" href="/static/style.css"><link rel="stylesheet" href="/static/live.css?v=4"><script src="/static/app.js" defer></script><script src="/static/live.js?v=5" defer></script></head><body class="stream"><div class="stream-head"><span class="brand">{esc(BRAND)}</span><a class="btn" href="/admin">← Setup-Übersicht</a><span class="eyebrow">SETUP {i+1:02d} / {len(rows):02d}</span></div><div class="stage">{media}</div><div class="stream-meta"><div><h1>{esc(s['name'])}</h1><span class="muted">Community Setup · Medium {m+1}/{len(ms)}</span></div>{score}{rate_form}<div class="stream-details">{details(s)}</div></div><div class="stream-controls"><a id="prev-setup" class="btn" href="/stream?i={max(0,i-1)}">‹ Setup</a><a id="prev-media" class="btn" href="/stream?i={i}&amp;m={max(0,m-1)}">‹ Medium</a><a id="next-media" class="btn" href="/stream?i={i}&amp;m={min(len(ms)-1,m+1)}">Medium ›</a><a id="next-setup" class="btn" href="/stream?i={min(len(rows)-1,i+1)}">Setup ›</a><button class="btn" id="live-fullscreen">Vollbild</button><button class="btn" id="arena-hide">Leiste ausblenden</button></div><button class="btn arena-restore" id="arena-restore" hidden aria-label="Leiste einblenden">⌃</button></body></html>''')


# Live event: all writes serialized by the database function. Public clients only
# receive a filtered snapshot; never the private submissions or raw votes.
def live_state():
    rows=api('GET','/rest/v1/arena_live_state',params={'id':'eq.1','limit':1}) or []
    return rows[0] if rows else {'event_id':'','queue':[],'pos':1,'medium':0,'phase':'idle'}

def live_current(st):
    q=st.get('queue') or []; i=st.get('pos',1)-1
    return q[i] if 0<=i<len(q) else ''

def live_eligible(s):
    return bool(s and s.get('live_consent') and s.get('consent')==1 and s.get('status') in ('approved','rated'))

def browser_voter(r):
    if session(r): return 'host'
    raw=r.cookies.get('arena_voter',''); parts=raw.split('.')
    if len(parts)==2 and re.fullmatch('[0-9a-f]{32}',parts[0]) and hmac.compare_digest(sign('voter:'+parts[0]),parts[1]):
        return sign('public-vote:'+parts[0])
    return ''

def live_cookie(r,res):
    if not browser_voter(r):
        key=secrets.token_hex(16)
        res.set_cookie('arena_voter',key+'.'+sign('voter:'+key),httponly=True,secure=SECURE,samesite='strict',max_age=86400*30)
    return res

def live_shell(r,host=False):
    controls= '<a class="btn" href="/admin">← Setup-Übersicht</a>' if host else '<a class="btn" href="/">Setup einsenden</a>'
    if host: controls += '<button id="live-fullscreen" class="btn">Vollbild</button><button id="arena-hide" class="btn">Leiste ausblenden</button>'
    body=f'''<section id="arena-live" data-host="{int(host)}" data-token="{csrf(r) if session(r) else ''}"><div class="arena-top"><h1>Live-Bewertung</h1><p id="live-status" role="status">Verbindung wird aufgebaut …</p></div><div id="live-stage"></div><section id="live-ballot" class="panel" hidden><h2>Deine Bewertung</h2><div id="live-scores" class="arena-scores"></div><p id="live-vote-info" aria-live="polite"></p></section><section id="live-result" class="panel" hidden></section><section id="live-details" class="panel" hidden></section><section id="live-ranking" class="panel" hidden></section><p id="live-error" role="alert"></p><div class="arena-dock" id="arena-dock">{controls}<div id="live-controls"></div></div><button class="btn arena-restore" id="arena-restore" hidden aria-label="Leiste einblenden">⌃</button></section>'''
    res=page('Live-Bewertung',body)
    return live_cookie(r,res)

@app.get('/live')
def public_live(r:Request):
    return live_shell(r,False)

@app.get('/admin/live')
def host_live(r:Request):
    if not session(r): return go('/admin')
    return live_shell(r,True)

@app.get('/live/state')
def public_live_state(r:Request):
    st=live_state(); sid=live_current(st); phase=st['phase']; event=st['event_id']; voter=browser_voter(r)
    result={'event':event,'sid':sid,'phase':phase,'medium':st['medium'],'position':st['pos'],'count':len(st['queue']),'setup':None,'voted':False,'result':None,'ranking':[]}
    if phase in ('voting','result') and sid:
        s,ms=get_setup(sid)
        if live_eligible(s):
            result['setup']={k:s.get(k) for k in ('name','hardware','description','value')}
            result['setup']['media']=[{'kind':m['kind'],'url':'/live/media/'+sid+'/'+m['id']} for m in ms]
            if voter:
                rows=api('GET','/rest/v1/arena_live_votes',params={'event_id':'eq.'+event,'sid':'eq.'+sid,'voter':'eq.'+voter,'select':'score','limit':1}) or []
                result['voted']=bool(rows)
    if phase in ('result','finished'):
        rows=api('GET','/rest/v1/arena_live_results',params={'event_id':'eq.'+event,'select':'sid,name,total,votes','limit':1000}) or []
        visible=setups(select='id',live_consent='eq.true',consent='eq.1',status='in.(approved,rated)',limit=1000)
        ids={x['id'] for x in visible}
        ranking=[{'sid':x['sid'],'name':x['name'],'average':round(x['total']/x['votes'],2),'votes':x['votes']} for x in rows if x['sid'] in ids and x['votes']]
        result['ranking']=sorted(ranking,key=lambda x:(-x['average'],-x['votes'],x['name']))
        result['result']=next((x for x in ranking if x['sid']==sid),None) if phase=='result' else None
    return live_cookie(r,JSONResponse(result))

@app.get('/live/media/{sid}/{mid}')
def public_live_media(r:Request,sid:str,mid:str):
    st=live_state()
    if st['phase'] not in ('voting','result') or live_current(st)!=sid: return PlainTextResponse('Nicht verfügbar',404)
    return serve_media(r,sid,mid,public=True)

def live_action(action,event,sid,voter='',score=0,medium=0):
    return api('POST','/rest/v1/rpc/arena_live_action',json={'p_action':action,'p_event':event,'p_sid':sid,'p_voter':voter,'p_score':score,'p_medium':medium})

@app.post('/live/action')
async def live_action_endpoint(r:Request):
    # Browser POSTs must carry a same-origin header, including anonymous votes.
    if not r.headers.get('origin'): return JSONResponse({'error':'Herkunft fehlt.'},403)
    try:
        if int(r.headers.get('content-length','0'))>4096: return JSONResponse({'error':'Anfrage zu groß.'},413)
        f=await r.json(); action=f.get('action'); event=str(f.get('event','')); sid=str(f.get('sid','')); voter=browser_voter(r)
        if action not in ('start','vote','close','next','medium','stop'): raise ValueError()
        if action!='vote' or session(r):
            if not session(r) or not hmac.compare_digest(str(f.get('token','')),csrf(r)): return JSONResponse({'error':'Nicht erlaubt.'},403)
        if action=='vote' and not voter: return JSONResponse({'error':'Bitte Cookies zulassen und Seite neu laden.'},403)
        score=f.get('score',0); medium=f.get('medium',0)
        if type(score) is not int or type(medium) is not int or not 0<=medium<=7 or (action=='vote' and not 1<=score<=10): raise ValueError()
        if action=='start': event=secrets.token_hex(16)
        if action=='vote' and not session(r):
            if not await run_in_threadpool(rate,'live-vote:'+voter,20,60): return JSONResponse({'error':'Zu viele Anfragen.'},429)
            if not await run_in_threadpool(rate,'live-ip:'+(r.client.host if r.client else 'unknown'),180,60): return JSONResponse({'error':'Zu viele Anfragen.'},429)
        out=await run_in_threadpool(live_action,action,event,sid,voter,score,medium)
        return JSONResponse(out,status_code=409 if out.get('error') else 200)
    except (ValueError,TypeError,AttributeError): return JSONResponse({'error':'Ungültige Anfrage.'},400)
    except Exception as exc:
        print('Live action:',type(exc).__name__,flush=True)
        return JSONResponse({'error':'Live-Datenbank nicht erreichbar. SQL-Installation prüfen.'},503)
