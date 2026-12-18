"""Search by meaning. Text is stored as vectors from the optional embedder model and compared in memory.

At this size (tens of thousands of passages) no vector database is needed. Keyword search always keeps working."""
import logging

import httpx
import numpy as np

from . import db, llm, models

log = logging.getLogger("cgs")
PASSAGE, OVERLAP = 1600, 200
_cache = {"key": None}
_words = {}


def passages(text):
    """Cut text into overlapping passages, on line ends where possible."""
    out, at = [], 0
    while at < len(text):
        stop = min(at + PASSAGE, len(text))
        if stop < len(text):
            cut = max(text.rfind("\n", at + PASSAGE // 2, stop), text.rfind(". ", at + PASSAGE // 2, stop))
            stop = cut + 1 if cut > 0 else stop
        out.append((at, stop))
        if stop >= len(text):
            break
        at = max(stop - OVERLAP, at + 1)
    return out


def embed(texts, query=False, m=None):
    """Unit vectors for a list of texts."""
    m = llm.resolve(m or "embedder")
    if query and "qwen3-embedding" in m.name.lower():      # this family expects an instruction in front of questions
        texts = [f"Instruct: Given a question, retrieve passages that answer it\nQuery: {t}" for t in texts]
    texts, out = [t[:m.context * 2] or " " for t in texts], []
    for i in range(0, len(texts), 16):
        try:
            r = llm._http.post(m.url + "/embeddings", json={"model": m.name, "input": texts[i:i + 16]}, headers={"Authorization": f"Bearer {m.key}"} if m.key else {}, timeout=300)
            r.raise_for_status()
            rows = sorted(r.json()["data"], key=lambda x: x["index"])
            out += [x["embedding"] for x in rows]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            raise llm.ModelError(f"The embedder {m.name} at {m.url} did not answer: {type(e).__name__}") from None
    v = np.asarray(out, dtype=np.float32)
    if v.ndim != 2 or len(v) != len(texts):
        raise llm.ModelError(f"The embedder {m.name} sent an unexpected answer.")
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)


def backfill(limit=40) -> int:
    """Prepare sections that have no vectors from the current model. Runs when the worker has nothing else to do."""
    m = models.get("embedder")
    if not m:
        return 0
    with db.connect() as c:
        rows = c.execute("""SELECT id, text FROM sections s WHERE NOT EXISTS(SELECT 1 FROM section_vectors v WHERE v.section_id=s.id AND v.model=%s) ORDER BY id DESC LIMIT %s""", (m.name, limit)).fetchall()
        if not rows:
            return 0
        parts = [(r["id"], n, a, b, r["text"][a:b]) for r in rows for n, (a, b) in enumerate(passages(r["text"]))]
        vecs = embed([p[4] for p in parts], m=m)
        c.execute("DELETE FROM section_vectors WHERE section_id=ANY(%s)", ([r["id"] for r in rows],))
        for (sid, n, a, b, _), v in zip(parts, vecs):
            # the section can be re-read and removed meanwhile, so only insert where it still exists
            c.execute("INSERT INTO section_vectors SELECT id,%s,%s,%s,%s,%s FROM sections WHERE id=%s", (n, a, b, m.name, v.astype(np.float16).tobytes(), sid))
        return len(rows)


def _matrix(conn, name):
    k = conn.execute("SELECT count(*) n, COALESCE(sum(section_id::bigint*(part+1)+stop),0) s FROM section_vectors WHERE model=%s", (name,)).fetchone()
    key = (name, k["n"], k["s"])
    if _cache["key"] != key:
        rows = conn.execute("SELECT section_id,start,stop,vec FROM section_vectors WHERE model=%s ORDER BY section_id,part", (name,)).fetchall()
        size = len(rows[0]["vec"]) if rows else 0
        rows = [r for r in rows if len(r["vec"]) == size]
        _cache.update(key=key, at=[(r["section_id"], r["start"], r["stop"]) for r in rows],
                      m=np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float16).reshape(len(rows), -1) if rows else None)
    return _cache["at"], _cache["m"]


def search(conn, text, limit=30):
    """Best passage of each matching section: [(section id, start, stop)], best first. Empty without an embedder."""
    m = models.get("embedder")
    if not m:
        return []
    at, mat = _matrix(conn, m.name)
    if mat is None:
        return []
    q = embed([text], query=True, m=m)[0]
    if len(q) != mat.shape[1]:
        return []
    score = np.concatenate([mat[i:i + 8192].astype(np.float32) @ q for i in range(0, len(mat), 8192)])
    best, seen = [], set()
    for i in np.argsort(-score)[:limit * 4]:
        if at[i][0] not in seen and score[i] > 0.2:
            seen.add(at[i][0]); best.append(at[i])
        if len(best) == limit:
            break
    return best


def nearest(words, among, k=3, least=0.6):
    """For each word the closest entries of `among`, e.g. {'Policy server': ['PCRF']}. Empty when there is no embedder or it is down."""
    words, among = list(dict.fromkeys(words)), list(dict.fromkeys(among))
    try:
        m = models.get("embedder")
        if not m or not words or not among:
            return {}
        new = [w for w in {*words, *among} if (m.name, w) not in _words]
        if new:
            if len(_words) > 20000:
                _words.clear()
                new = list({*words, *among})
            _words.update({(m.name, w): v for w, v in zip(new, embed(new, m=m))})
        a = np.stack([_words[m.name, w] for w in among])
        out = {}
        for w in words:
            s = a @ _words[m.name, w]
            out[w] = [among[i] for i in np.argsort(-s)[:k + 1] if s[i] >= least and among[i] != w][:k]
        return out
    except llm.ModelError as e:
        log.warning("no similar names: %s", e)
        return {}
