import datetime as dt
import hashlib
import uuid
from contextlib import asynccontextmanager

import yaml
from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from . import check, db, grow, learn, llm, models, notes, review, semantic, settings
from .ontology import Ontology
from .parse import TYPES


@asynccontextmanager
async def life(_):
    db.init()
    (settings.DATA / "quarantine").mkdir(parents=True, exist_ok=True)
    yield

app = FastAPI(title="CGS", lifespan=life, docs_url=None, redoc_url=None)   # the docs pages load from a CDN


def user(request: Request):
    u = request.headers.get("x-cgs-user" if settings.AUTH == "dev" else "x-forwarded-user", "").strip()
    if not u:
        raise HTTPException(401, "Sign in first.")
    # a page on another site cannot set this header, so it cannot act for a signed-in user
    if request.method != "GET" and request.headers.get("x-requested-with") != "cgs":
        raise HTTPException(403, "Missing X-Requested-With: cgs header.")
    return u


def conn():
    with db.connect() as c:
        yield c


@app.exception_handler(review.Refused)
async def refused(_, e):
    return JSONResponse({"detail": str(e)}, 409)


@app.exception_handler(semantic.Unknown)
async def unknown(_, e):
    return JSONResponse({"detail": str(e)}, 404)


@app.exception_handler(llm.ModelError)
async def model_down(_, e):
    return JSONResponse({"detail": f"The model could not answer. {e}"}, 503)


@app.exception_handler(models.Invalid)
async def invalid(_, e):
    return JSONResponse({"detail": str(e)}, 422)


def admin(u=Depends(user)):
    if "admin" not in review.roles(u):
        raise HTTPException(403, "Only an admin can change the models.")
    return u


@app.get("/healthz", response_class=PlainTextResponse)
def health(c=Depends(conn)):
    c.execute("SELECT 1")
    return "ok"


@app.get("/")
def home():
    return FileResponse(settings.ROOT / "web" / "index.html", headers={
        "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' blob:; frame-ancestors 'none'"})


@app.get("/app.js")
def js():
    return FileResponse(settings.ROOT / "web" / "app.js", media_type="text/javascript")


@app.get("/api/me")
def me(request: Request):
    u = request.headers.get("x-cgs-user" if settings.AUTH == "dev" else "x-forwarded-user", "")
    return {"user": u, "roles": review.roles(u), "dev": settings.AUTH == "dev", "one_step": review.one_step()}


@app.post("/api/batches", status_code=201)
def upload(name: str = Form(...), nf_type: str = Form(""), vendor: str = Form(""), as_of: dt.date = Form(...), learn_first: bool = Form(True),
           files: list[UploadFile] = File(...), u=Depends(user), c=Depends(conn)):
    if len(files) > settings.MAX_FILES:
        raise HTTPException(413, f"Upload at most {settings.MAX_FILES} files at once.")
    if as_of > dt.date.today() + dt.timedelta(days=1):
        raise HTTPException(422, "The date the documents describe cannot be in the future.")
    bad = [f.filename for f in files if "." + (f.filename or "").rsplit(".", 1)[-1].lower() not in TYPES]
    if bad:
        raise HTTPException(415, f"Not supported: {', '.join(map(str, bad))}. Save .doc or .xls files as .docx or .xlsx.")
    if models.missing():
        raise HTTPException(409, f"Set the {', '.join(models.missing())} model in Settings first.")
    saved = []
    try:
        b = c.execute("INSERT INTO batches(name,nf_type,vendor,as_of,uploaded_by,learned) VALUES(%s,%s,%s,%s,%s,%s) RETURNING id",
                      (name.strip()[:200] or "Untitled", nf_type[:60], vendor[:60], as_of, u, not learn_first)).fetchone()["id"]
        for f in files:
            data = f.file.read(settings.MAX_FILE_MB * 1024 * 1024 + 1)
            if len(data) > settings.MAX_FILE_MB * 1024 * 1024:
                raise HTTPException(413, f"{f.filename} is larger than {settings.MAX_FILE_MB} MB.")
            p = settings.DATA / "quarantine" / uuid.uuid4().hex      # never use the uploaded name on disk
            saved.append(p)
            p.write_bytes(data)
            c.execute("INSERT INTO documents(batch_id,filename,sha256,quarantine_path) VALUES(%s,%s,%s,%s)",
                      (b, f.filename.replace("\\", "/").split("/")[-1][:200], hashlib.sha256(data).hexdigest(), str(p)))
        db.audit(c, u, "upload", batch=b, files=[f.filename for f in files])
        c.commit()
    except BaseException:
        for p in saved:
            p.unlink(missing_ok=True)
        raise
    return {"id": b}


@app.get("/api/models")
def get_models(u=Depends(user)):
    """Everyone may see which models are in use. Keys are never sent to the browser."""
    return models.listing()


@app.post("/api/models/{role}/find")
def find_models(role: str, body: dict = Body(...), u=Depends(admin)):
    url = models.clean_url(body.get("url"))
    if role not in models.ROLES:
        raise HTTPException(404, "Unknown model role.")
    return {"url": url, "models": llm.served(url, models.key_for(role, url, body))}


@app.post("/api/models/{role}/test")
def test_model(role: str, body: dict = Body(...), u=Depends(admin)):
    return check.run(models.make(role, body))


@app.post("/api/models/{role}")
def save_model(role: str, body: dict = Body(...), u=Depends(admin), c=Depends(conn)):
    models.save(c, models.make(role, body), u)
    return {"ok": True}


@app.get("/api/batches")
def batches(u=Depends(user), c=Depends(conn)):
    return c.execute("""SELECT b.*, (SELECT COALESCE(jsonb_agg(jsonb_build_object('name',filename,'status',status,'masked',masked,'note',note) ORDER BY id),'[]') FROM documents WHERE batch_id=b.id) files,
        (SELECT count(*) FROM review_items WHERE batch_id=b.id AND status='open') questions,
        (EXISTS(SELECT 1 FROM sections s JOIN documents d ON d.id=s.document_id WHERE d.batch_id=b.id AND s.kind<>'table' AND s.ontology_version<v.n)
         OR (v.vision AND EXISTS(SELECT 1 FROM pictures p JOIN sections s ON s.id=p.section_id JOIN documents d ON d.id=s.document_id WHERE d.batch_id=b.id AND NOT p.described))
         OR EXISTS(SELECT 1 FROM mappings m JOIN source_tables t ON t.fingerprint=m.fingerprint JOIN documents d ON d.id=t.document_id WHERE d.batch_id=b.id AND m.status IN('pending','unused') AND COALESCE(m.ontology_version,1)<v.n)) outdated,
        (SELECT count(*) FROM claims WHERE batch_id=b.id AND release_id IS NOT NULL AND status='accepted') published FROM batches b, (SELECT max(version) n, %s::boolean AS vision FROM ontology_versions) v ORDER BY id DESC LIMIT 100""", (bool(models.get("vision")),)).fetchall()


@app.post("/api/batches/{bid}/retry")
def retry(bid: int, u=Depends(user), c=Depends(conn)):
    if not c.execute("UPDATE batches SET status='queued', stage='Waiting', error=NULL WHERE id=%s AND status='failed' RETURNING id", (bid,)).fetchone():
        raise HTTPException(409, "Only a stopped batch can be retried.")
    db.audit(c, u, "retry", batch=bid)
    return {"ok": True}


@app.get("/api/review")
def questions(u=Depends(user), c=Depends(conn)):
    order = "array_position(ARRAY['learned_terms','ontology_set','mapping','same_entity','new_term','conflict','facts','ontology'],kind)"
    return [review.describe(c, r) for r in c.execute(f"SELECT * FROM review_items WHERE status='open' ORDER BY {order}, id LIMIT 100").fetchall()]


@app.get("/api/sections/{sid}")
def section(sid: int, u=Depends(user), c=Depends(conn)):
    """The stored text around a quote. Credentials were masked before it was saved."""
    s = c.execute("SELECT s.id,d.filename AS file,s.locator AS \"where\",s.kind,s.text,p.summary,p.section_id IS NOT NULL AS picture FROM sections s LEFT JOIN pictures p ON p.section_id=s.id JOIN documents d ON d.id=s.document_id WHERE s.id=%s", (sid,)).fetchone()
    if not s:
        raise HTTPException(404, "That source no longer exists.")
    return s


@app.get("/api/sections/{sid}/picture")
def picture(sid: int, u=Depends(user), c=Depends(conn)):
    p = c.execute("SELECT mime,image FROM pictures WHERE section_id=%s", (sid,)).fetchone()
    if not p:
        raise HTTPException(404, "This source has no picture.")
    return Response(bytes(p["image"]), media_type=p["mime"], headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})


@app.post("/api/review/{item}/comment")
def comment(item: int, body: dict = Body(...), u=Depends(user), c=Depends(conn)):
    """Anyone can comment. Asking CGS to try again with the comment needs an approver."""
    notes.comment(c, item, u, body.get("text"), body.get("again") is True)
    return {"ok": True}


@app.get("/api/notes")
def all_notes(u=Depends(user), c=Depends(conn)):
    return c.execute("SELECT id,text,about,by_user,at,used,keys FROM notes ORDER BY id DESC LIMIT 300").fetchall()


@app.post("/api/review/{item}")
def decide(item: int, body: dict = Body(...), u=Depends(user), c=Depends(conn)):
    if not isinstance(body.get("accept"), bool):
        raise HTTPException(422, "Say whether you accept or reject.")
    return {"published": review.decide(c, item, u, body["accept"], body)}


@app.get("/api/ontology")
def ontology(u=Depends(user), c=Depends(conn)):
    o = Ontology.current(c)
    return {"version": o.version, **o.body, "changes": c.execute("SELECT version,change,created_by,created_at FROM ontology_versions ORDER BY version DESC").fetchall(),
            "parked": c.execute("""SELECT c.id,c.kind,c.name,c.definition,c.status,count(DISTINCT s.document_id) documents FROM candidates c JOIN candidate_evidence e ON e.candidate_id=c.id
                JOIN sections s ON s.id=e.section_id WHERE c.status IN('parked','wanted') GROUP BY c.id ORDER BY 6 DESC,c.name""").fetchall()}


@app.get("/api/ontology.yaml", response_class=PlainTextResponse)
def ontology_file(u=Depends(user), c=Depends(conn)):
    return yaml.safe_dump(Ontology.current(c).body, sort_keys=False, allow_unicode=True)


@app.post("/api/candidates/{cid}/want")
def want(cid: int, u=Depends(user), c=Depends(conn)):
    """A real question needs this concept, so propose it without waiting for a second document."""
    if not c.execute("UPDATE candidates SET status='wanted' WHERE id=%s AND status='parked' RETURNING id", (cid,)).fetchone():
        raise HTTPException(409, "This concept is not parked.")
    db.audit(c, u, "want", candidate=cid)
    return {"ok": True}


@app.get("/api/taxonomy")
def taxonomy(u=Depends(user), c=Depends(conn)):
    return c.execute("SELECT id,label,parent,aliases FROM taxonomy_terms ORDER BY label").fetchall()


@app.post("/api/taxonomy", status_code=201)
def add_terms(body: dict = Body(...), u=Depends(user), c=Depends(conn)):
    """An L1 approver adds terms directly. Anyone else sends them to Review."""
    return grow.propose_terms(c, u, body)


@app.post("/api/ontology", status_code=201)
def add_ontology(body: dict = Body(...), u=Depends(user), c=Depends(conn)):
    return grow.propose_ontology(c, u, body)


@app.get("/api/draft/prompt", response_class=PlainTextResponse)
def draft_prompt(u=Depends(user), c=Depends(conn)):
    return grow.draft_prompt(c)


@app.post("/api/draft", status_code=201)
def import_draft(body: dict = Body(...), u=Depends(user), c=Depends(conn)):
    return grow.import_draft(c, u, body.get("text"))


@app.get("/api/packs")
def packs(u=Depends(user)):
    return list(grow.packs())


@app.get("/api/layouts")
def layouts(u=Depends(user), c=Depends(conn)):
    return grow.layouts(c)


def l1(u=Depends(user)):
    if "l1" not in review.roles(u):
        raise HTTPException(403, "This needs an L1 approver.")
    return u


@app.post("/api/notes", status_code=201)
def add_note(body: dict = Body(...), u=Depends(l1), c=Depends(conn)):
    n = notes.add(c, u, body.get("text"))
    db.audit(c, u, "add note", note=n)
    return {"id": n}


@app.post("/api/notes/{nid}/use")
def use_note(nid: int, body: dict = Body(...), u=Depends(l1), c=Depends(conn)):
    if not c.execute("UPDATE notes SET used=%s WHERE id=%s RETURNING id", (body.get("use") is True, nid)).fetchone():
        raise HTTPException(404, "That note no longer exists.")
    db.audit(c, u, "use note", note=nid, use=body.get("use") is True)
    return {"ok": True}


@app.post("/api/layouts/{fp}/again")
def layout_again(fp: str, body: dict = Body(default={}), u=Depends(l1), c=Depends(conn)):
    if str(body.get("text") or "").strip():
        notes.on_layout(c, fp, u, body["text"])
    return grow.reread_layout(c, fp, u)


@app.post("/api/batches/{bid}/again")
def batch_again(bid: int, u=Depends(l1), c=Depends(conn)):
    return grow.reread_batch(c, bid, u)


@app.post("/api/batches/{bid}/learn")
def learn_again(bid: int, u=Depends(user), c=Depends(conn)):
    learn.again(c, bid, u)
    db.audit(c, u, "learn from batch", batch=bid)
    return {"ok": True}


@app.post("/api/batches/{bid}/skip")
def read_now(bid: int, u=Depends(user), c=Depends(conn)):
    learn.skip(c, bid)
    db.audit(c, u, "read without waiting", batch=bid)
    return {"ok": True}


@app.get("/api/entities")
def entities(u=Depends(user), c=Depends(conn)):
    return c.execute(f"""SELECT e.id,e.name,e.class,count(c.id) facts FROM entities e JOIN claims c ON (c.subject_id=e.id OR c.object_id=e.id)
        AND c.{semantic.LIVE.replace(' AND ', ' AND c.')} GROUP BY e.id ORDER BY e.class,e.name""").fetchall()


@app.get("/api/entities/{eid}")
def one_entity(eid: int, u=Depends(user), c=Depends(conn)):
    return semantic.about(c, eid)


@app.get("/api/metrics")
def all_metrics(u=Depends(user)):
    return semantic.metrics()


@app.get("/api/metrics/{name}")
def one_metric(name: str, request: Request, by: str | None = None, u=Depends(user), c=Depends(conn)):
    return semantic.metric(c, name, by or None, {k: v for k, v in request.query_params.items() if k != "by"})


@app.post("/api/ask")
def ask(body: dict = Body(...), u=Depends(user), c=Depends(conn)):
    q = str(body.get("question", "")).strip()
    if not q:
        raise HTTPException(422, "Type a question.")
    return semantic.answer(c, q)


@app.get("/api/releases")
def releases(u=Depends(user), c=Depends(conn)):
    return c.execute("SELECT r.*,b.name batch FROM releases r LEFT JOIN batches b ON b.id=r.batch_id ORDER BY r.id DESC LIMIT 100").fetchall()
