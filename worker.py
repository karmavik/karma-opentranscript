"""Self-hosted, single-worker transcription service. HTTP transport only on a trusted network."""
import hmac, json, os, re, shutil, socket, sqlite3, subprocess, sys, threading, time, uuid, wave
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
from transcript_export import docx_bytes, paragraphs, timestamp

MAX_BYTES=50*1024*1024
MAX_SAMPLES=15*60*16000
MAX_JOBS=10
MAX_GLOBAL=20
FORMATS={".wav":"wav",".aif":"aiff",".aiff":"aiff",".mp3":"mp3",".m4a":"mov",".mp4":"mov",".mov":"mov",".ogg":"ogg",".opus":"ogg",".webm":"matroska",".mkv":"matroska",".flac":"flac"}
LANGS={"auto", "en", "ru", "uz"}  # Explicit supported input language choices; auto detection supports the model languages.
OWNER=re.compile(r"^[0-9a-f]{64}$")
JOB_ID=re.compile(r"^[0-9a-f]{32}$")
ROUTE=re.compile(r"^/jobs(?:/([0-9a-f]{32})(?:/(audio|docx|txt))?)?$")
TOKEN=os.environ.get("TRANSCRIPTION_TOKEN","")
if len(TOKEN)<32:
    raise RuntimeError("Private worker token required")
os.umask(0o077)
DATA=Path(os.environ["TRANSCRIPTION_DATA"]).resolve()
DATA.mkdir(mode=0o700,parents=True,exist_ok=True)
DB=DATA/"jobs.sqlite"
MODEL_PATH=Path(os.environ["TRANSCRIPTION_MODEL_PATH"]).resolve()
if not (MODEL_PATH/"model.bin").is_file(): raise RuntimeError("Preinstalled model required")
LOCK=threading.RLock()
STOP=threading.Event()
class Rejected(Exception):
    def __init__(self,status,reason): self.status=status; self.reason=reason

@contextmanager
def db():
    conn=sqlite3.connect(DB,timeout=10)
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA secure_delete=ON")
    try:
        with conn: yield conn
    finally: conn.close()

def path(job_id):
    if not JOB_ID.fullmatch(job_id): raise ValueError("Invalid id")
    return DATA/job_id

def init():
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,owner TEXT NOT NULL,name TEXT NOT NULL,language TEXT NOT NULL,format TEXT NOT NULL,created INTEGER NOT NULL,status TEXT NOT NULL,duration REAL,detected TEXT,original TEXT,edited TEXT,warning TEXT,error TEXT)")
        interrupted=c.execute("SELECT id FROM jobs WHERE status='processing'").fetchall()
        c.execute("UPDATE jobs SET status='failed',error='Processing was interrupted. Upload again.' WHERE status='processing'")
        for r in interrupted: shutil.rmtree(path(r["id"]),ignore_errors=True)
        existing={r["id"] for r in c.execute("SELECT id FROM jobs")}
    for p in DATA.iterdir():
        if p.is_dir() and JOB_ID.fullmatch(p.name) and p.name not in existing: shutil.rmtree(p)

def cleanup():
    cutoff=int(time.time())-30*86400
    with LOCK,db() as c:
        for r in c.execute("SELECT id,created,status FROM jobs WHERE status NOT IN ('queued','processing')").fetchall():
            d=path(r["id"])
            if r["created"]<cutoff:
                c.execute("DELETE FROM jobs WHERE id=?",(r["id"],))
                shutil.rmtree(d,ignore_errors=True)
            elif r["created"]<int(time.time())-7*86400:
                (d/"audio.wav").unlink(missing_ok=True)
                (d/"input").unlink(missing_ok=True)

def public(row,detail=False):
    fields=("id","name","language","created","status","duration","detected","warning","error")
    obj={k:row[k] for k in fields}
    obj["audio"]=(path(row["id"])/"audio.wav").is_file() and row["status"]=="ready"
    if detail and row["status"]=="ready":
        obj["original"]=json.loads(row["original"])
        obj["blocks"]=json.loads(row["edited"] or row["original"])
    return obj

def get_job(owner,job_id):
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE owner=? AND id=?",(owner,job_id)).fetchone()
    if row is None: raise Rejected(404,"Recording not found")
    return row

def decode_audio(job_id, fmt):
    import av
    d=path(job_id); out=d/"audio.wav"; total=0
    opts={"protocol_whitelist":"file,pipe"}
    if fmt=="mov": opts.update(enable_drefs="0",use_absolute_path="0")
    try:
        with av.open(str(d/"input"),format=fmt,options=opts) as container, wave.open(str(out),"wb") as w:
            if not container.streams.audio: raise ValueError("No audio")
            if container.duration and container.duration/1_000_000>901: raise Rejected(400,"Maximum recording length is 15 minutes")
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            resampler=av.AudioResampler(format="s16",layout="mono",rate=16000)
            def write(frames):
                nonlocal total
                for frame in frames:
                    total+=frame.samples
                    if total>MAX_SAMPLES: raise Rejected(400,"Maximum recording length is 15 minutes")
                    w.writeframesraw(frame.to_ndarray().tobytes())
            for f in container.decode(audio=0): write(resampler.resample(f))
            write(resampler.resample(None))
        if total<1600: raise ValueError("No speech length")
        return total/16000
    except Rejected: raise
    except Exception: raise Rejected(400,"Cannot decode this audio/video file")

def recognize_loop():
    last_cleanup=0
    while not STOP.is_set():
        if time.time()-last_cleanup>3600: cleanup(); last_cleanup=time.time()
        with LOCK,db() as c:
            row=c.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created,id LIMIT 1").fetchone()
            if row: c.execute("UPDATE jobs SET status='processing' WHERE id=?",(row["id"],))
        if not row:
            STOP.wait(0.5); continue
        jid=row["id"]; d=path(jid)
        try:
            duration=decode_audio(jid,row["format"])
            (d/"input").unlink(missing_ok=True)
            # Child exits after each job: no 1.8 GB model kept resident between recordings.
            result_path=d/"recognition.json"
            subprocess.run([sys.executable,str(Path(__file__).with_name("inference.py")),str(MODEL_PATH),str(d/"audio.wav"),row["language"],str(result_path),os.environ.get("TRANSCRIPTION_THREADS","4")],
                           env={**os.environ,"HF_HUB_OFFLINE":"1","HF_HUB_DISABLE_TELEMETRY":"1"},
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=1800)
            result=json.loads(result_path.read_text(encoding="utf-8"))
            result_path.unlink(missing_ok=True)
            raw=result["segments"]
            blocks=paragraphs(raw)
            if not blocks: raise Rejected(400,"No speech detected")
            warning=None
            normalize=lambda t: re.sub(r"\W+"," ",t.casefold()).strip()
            if len(raw)>1 and normalize(raw[-1]["text"]) in [normalize(s["text"]) for s in raw[max(0,len(raw)-4):-1]]:
                warning="Possible repeated phrase near the end. Listen and verify."
            with LOCK,db() as c:
                c.execute("UPDATE jobs SET status='ready',duration=?,detected=?,original=?,warning=?,error=NULL WHERE id=?",(duration,result["detected"],json.dumps(blocks,ensure_ascii=False),warning,jid))
        except Exception as e:
            with LOCK,db() as c:
                c.execute("UPDATE jobs SET status='failed',error=? WHERE id=?",(e.reason if isinstance(e,Rejected) else "Transcription failed. Try another file.",jid))
            (d/"audio.wav").unlink(missing_ok=True)
        finally:
            (d/"input").unlink(missing_ok=True)
            (d/"recognition.json").unlink(missing_ok=True)

def clean_xml(s):
    return "".join(ch for ch in s if ch in "\t\n\r" or 32<=ord(ch)<=0xD7FF or 0xE000<=ord(ch)<=0xFFFD or 0x10000<=ord(ch)<=0x10FFFF)

class Handler(BaseHTTPRequestHandler):
    server_version="OpenTranscript"
    sys_version=""
    def log_message(self,*args): pass
    def setup(self):
        super().setup()
        self.connection.settimeout(45)
    def reply(self,status,data,mime="application/json",headers=None):
        body=json.dumps(data,ensure_ascii=False).encode() if mime=="application/json" else data
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(body)
    def read_body(self,limit):
        n=self.headers.get("Content-Length","")
        if not n.isdigit() or not (0<int(n)<=limit): raise Rejected(413,"Request too large or empty")
        b=self.rfile.read(int(n))
        if len(b)!=int(n): raise Rejected(400,"Incomplete request")
        return b
    def authorize(self):
        if not hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+TOKEN): raise Rejected(403,"Unavailable")
        owner=self.headers.get("X-Owner","")
        if not OWNER.fullmatch(owner): raise Rejected(403,"Unavailable")
        return owner
    def upload(self,owner):
        name=unquote(self.headers.get("X-Filename",""))
        if not name or len(name)>200 or "/" in name or "\\" in name or clean_xml(name)!=name: raise Rejected(400,"Invalid filename")
        fmt=FORMATS.get(Path(name).suffix.lower())
        language=self.headers.get("X-Language","auto")
        if not fmt or language not in LANGS: raise Rejected(400,"Unsupported format or language")
        n=self.headers.get("Content-Length","")
        if not n.isdigit() or not (0<int(n)<=MAX_BYTES): raise Rejected(413,"Maximum upload size is 50 MiB")
        jid=uuid.uuid4().hex; d=path(jid)
        with LOCK,db() as c:
            if c.execute("SELECT COUNT(*) FROM jobs WHERE owner=?",(owner,)).fetchone()[0]>=MAX_JOBS or c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]>=MAX_GLOBAL: raise Rejected(429,"History is full. Delete an old recording.")
            d.mkdir(mode=0o700)
            try:
                left=int(n)
                with (d/"input").open("xb") as f:
                    while left:
                        chunk=self.rfile.read(min(left,1024*1024))
                        if not chunk: raise Rejected(400,"Incomplete upload")
                        f.write(chunk); left-=len(chunk)
                c.execute("INSERT INTO jobs(id,owner,name,language,format,created,status) VALUES(?,?,?,?,?,?,?)",(jid,owner,name,language,fmt,int(time.time()),"queued"))
            except Exception:
                shutil.rmtree(d,ignore_errors=True); raise
        self.reply(202,public(get_job(owner,jid)))
    def media(self,row):
        if row["status"]!="ready": raise Rejected(409,"Recording not ready")
        p=path(row["id"])/"audio.wav"
        try: f=p.open("rb")
        except FileNotFoundError: raise Rejected(404,"Audio expired or removed")
        with f:
            size=os.fstat(f.fileno()).st_size; start=0; end=size-1; code=200
            r=self.headers.get("Range")
            if r:
                m=re.fullmatch(r"bytes=(\d+)-(\d*)",r)
                if not m or int(m[1])>=size: raise Rejected(416,"Invalid audio range")
                start=int(m[1]); end=min(end,int(m[2])) if m[2] else end
                if end<start: raise Rejected(416,"Invalid audio range")
                code=206
            self.send_response(code); self.send_header("Content-Type","audio/wav"); self.send_header("Content-Length",str(end-start+1)); self.send_header("Accept-Ranges","bytes"); self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff")
            if code==206: self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
            self.end_headers(); f.seek(start); left=end-start+1
            while left:
                chunk=f.read(min(65536,left))
                if not chunk: break
                self.wfile.write(chunk); left-=len(chunk)
    def route(self):
        owner=self.authorize()
        url=urlsplit(self.path); match=ROUTE.fullmatch(url.path)
        if not match or url.query: raise Rejected(404,"Not found")
        jid,kind=match.groups(); method=self.command
        if not jid:
            if method=="POST": return self.upload(owner)
            if method=="GET":
                with db() as c: rows=c.execute("SELECT * FROM jobs WHERE owner=? ORDER BY created DESC,id DESC",(owner,)).fetchall()
                return self.reply(200,{"jobs":[public(r) for r in rows]})
            raise Rejected(405,"Method not allowed")
        row=get_job(owner,jid)
        if kind=="audio" and method=="GET": return self.media(row)
        if kind in ("docx","txt") and method=="GET":
            if row["status"]!="ready": raise Rejected(409,"Recording not ready")
            blocks=json.loads(row["edited"] or row["original"])
            if kind=="docx":
                data=docx_bytes(clean_xml(row["name"]),blocks); mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            else:
                data=(row["name"]+"\n\n"+"\n\n".join(f'{b["speaker"]}\n{timestamp(b["start"])} - {b["text"]}' for b in blocks)).encode(); mime="text/plain; charset=utf-8"
            return self.reply(200,data,mime,{"Content-Disposition":f'attachment; filename="transcript.{kind}"'})
        if kind: raise Rejected(405,"Method not allowed")
        if method=="GET": return self.reply(200,public(row,True))
        if method=="DELETE":
            with LOCK,db() as c:
                current=c.execute("SELECT status FROM jobs WHERE owner=? AND id=?",(owner,jid)).fetchone()
                if not current: raise Rejected(404,"Recording not found")
                if current["status"]=="processing": raise Rejected(409,"Wait for processing to finish")
                c.execute("DELETE FROM jobs WHERE owner=? AND id=?",(owner,jid))
                shutil.rmtree(path(jid),ignore_errors=True)
            return self.reply(200,{"ok":True})
        if method=="PUT":
            if row["status"]!="ready": raise Rejected(409,"Recording not ready")
            try: payload=json.loads(self.read_body(512*1024)); edited=payload["blocks"]; original=json.loads(row["original"])
            except (ValueError,TypeError,KeyError): raise Rejected(400,"Invalid edits")
            if not isinstance(edited,list) or len(edited)!=len(original): raise Rejected(400,"Invalid edits")
            blocks=[]
            for item,base in zip(edited,original):
                if not isinstance(item,dict) or not isinstance(item.get("text"),str) or not isinstance(item.get("speaker"),str): raise Rejected(400,"Invalid edits")
                text=item["text"].strip(); speaker=item["speaker"].strip()
                if len(text)>12000 or not 1<=len(speaker)<=100 or clean_xml(text)!=text or clean_xml(speaker)!=speaker: raise Rejected(400,"Invalid edits")
                blocks.append({**base,"text":text,"speaker":speaker})
            with LOCK,db() as c:
                if c.execute("UPDATE jobs SET edited=? WHERE owner=? AND id=?",(json.dumps(blocks,ensure_ascii=False),owner,jid)).rowcount != 1:
                    raise Rejected(404,"Recording not found")
            return self.reply(200,{"ok":True})
        raise Rejected(405,"Method not allowed")
    def safe(self):
        try: self.route()
        except Rejected as e: self.reply(e.status,{"error":e.reason})
        except (BrokenPipeError,ConnectionResetError,TimeoutError): pass
        except Exception: self.reply(500,{"error":"Private processing service error"})
    do_GET=do_POST=do_PUT=do_DELETE=safe

if __name__=="__main__":
    init(); cleanup()
    threading.Thread(target=recognize_loop,daemon=True).start()
    bind=os.environ.get("TRANSCRIPTION_BIND","127.0.0.1")
    if bind not in ("127.0.0.1","::1") and os.environ.get("ALLOW_PRIVATE_NETWORK")!="1":
        raise RuntimeError("Non-loopback bind requires ALLOW_PRIVATE_NETWORK=1; never expose this HTTP worker directly to the Internet")
    class PrivateServer(ThreadingHTTPServer):
        address_family=socket.AF_INET6 if ":" in bind else socket.AF_INET
        def server_bind(self):
            if self.address_family==socket.AF_INET6:self.socket.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,0)
            super().server_bind()
    server=PrivateServer((bind,int(os.environ.get("PORT","18765"))),Handler)
    print("OpenTranscript ready",flush=True)
    try: server.serve_forever()
    finally: STOP.set(); server.server_close()
