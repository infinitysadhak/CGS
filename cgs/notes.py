"""What people tell CGS in their own words. Notes from approvers are given to the models when they are relevant."""
import re

from psycopg.types.json import Jsonb

from . import db, facts, grow, mask
from .ontology import norm
from .review import Refused, roles

QUOTED = re.compile(r"[\"\u201c\u2018']([^\"\u201d\u2019']{2,60})[\"\u201d\u2019']")
TOKEN = re.compile(r"(?<!\w)(?=[\w./-]*[A-Z\d_])[A-Za-z][\w]*(?:[-_/.][A-Za-z0-9]+)*(?!\w)")


def keys(conn, text):
    """Names in a note. A note is used wherever one of them appears."""
    out = {q.strip() for q in QUOTED.findall(text)}
    for t in TOKEN.findall(text):                          # ESC, VPC-DI, node_name; not 'This' or 'These'
        if sum(c.isupper() for c in t) > 1 or re.search(r"[\d_/-]", t):
            out.add(t)
    low = f" {re.sub(r'[^a-z0-9]+', ' ', text.casefold())} "
    for r in conn.execute("SELECT name n FROM entities UNION SELECT label FROM taxonomy_terms").fetchall():
        if len(norm(r["n"])) > 3 and f" {re.sub(r'[^a-z0-9]+', ' ', r['n'].casefold()).strip()} " in low:
            out.add(r["n"])
    return sorted(out)[:30]


def add(conn, user, text, item=None, about=""):
    """Save a note. It is used by the models when an approver wrote it."""
    text, _ = mask.text(re.sub(r"[ \t]+", " ", str(text or "")).strip())
    if not text:
        raise Refused("Write a comment first.")
    if len(text) > 1500:
        raise Refused("Keep the comment under 1500 characters.")
    fp, known = item["payload"].get("fingerprint") if item else None, keys(conn, text)
    if item:                                               # 'this is a product' only helps together with the name it was written on
        p = item["payload"]
        known += [x for x in [p.get("name"), *(p.get("names") or [])] if x]
        if item["kind"] in ("facts", "conflict"):
            known += [r["name"] for r in conn.execute("SELECT DISTINCT e.name FROM claims c JOIN entities e ON e.id=c.subject_id WHERE c.id=ANY(%s)", (p["claims"],))]
    return conn.execute("INSERT INTO notes(item_id,text,about,by_user,used,fingerprint,batch_id,keys) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                        (item["id"] if item else None, text, about[:200] or (item["question"] if item else ""), user, "l1" in roles(user), fp, item["batch_id"] if item else None, Jsonb(sorted(set(known))))).fetchone()["id"]


def context(conn, text, fingerprint=None, batch_id=None, limit=8):
    """Notes that matter for a piece of text, ready to put in a prompt. Newest first when there are too many."""
    rows, flat = conn.execute("SELECT * FROM notes WHERE used ORDER BY id DESC").fetchall(), text.casefold()
    hit = lambda k: re.search(rf"(?<!\w){re.escape(k.casefold())}(?!\w)", flat) is not None
    first = [n for n in rows if (fingerprint and n["fingerprint"] == fingerprint) or (batch_id and n["batch_id"] == batch_id)]
    other = [n for n in rows if n not in first and any(map(hit, n["keys"]))]
    out, size = [], 0
    for n in (first + other)[:limit]:
        line = f"- {n['text']}" + (f" (about: {n['about'][:120]})" if n in first and n["about"] else "")
        if size + len(line) > 3000:
            break
        out.append(line); size += len(line)
    return "\n\nNotes from the people who review this work. They know the network: follow them, but never use a note as the source of a fact.\n" + "\n".join(out) if out else ""


def again(conn, item, user):
    """Let CGS redo what the question is about, now with the comments on it."""
    if "l1" not in roles(user):
        raise Refused("Your comment is saved. Only an approver can ask CGS to try again.")
    conn.execute("UPDATE notes SET used=true WHERE item_id=%s", (item["id"],))
    p, kind, bid = item["payload"], item["kind"], item["batch_id"]
    if kind == "mapping":
        grow.reread_layout(conn, p["fingerprint"], user)
        return
    if kind in ("learned_terms", "ontology_set") and bid:
        ok = conn.execute("UPDATE batches SET learned=false, status='queued', stage='Waiting to draft again with your comment' WHERE id=%s AND status IN('waiting','done') RETURNING id", (bid,)).fetchone()
        if not ok:
            raise Refused("This batch is being processed. Try again when it has finished.")
    elif kind == "facts":
        rows = conn.execute("SELECT * FROM claims WHERE id=ANY(%s) AND status='pending' AND release_id IS NULL AND method='model'", (p["claims"],)).fetchall()
        if not rows:
            raise Refused("These facts come from a table. Comment on its layout under Knowledge, Table layouts, and read it again there.")
        if conn.execute("SELECT 1 FROM batches WHERE status='running'").fetchone():
            raise Refused("A batch is being processed. Try again when it has finished.")
        ids = [r["id"] for r in rows]
        batches = {r["batch_id"] for r in conn.execute("""UPDATE sections SET extracted=false, forced=true WHERE kind<>'table' AND id IN(SELECT section_id FROM evidence WHERE claim_id=ANY(%s))
            RETURNING (SELECT batch_id FROM documents WHERE id=document_id) batch_id""", (ids,))}
        conn.execute("DELETE FROM claims WHERE id=ANY(%s)", (ids,))
        grow.drop_unused(conn, {x for r in rows for x in (r["subject_id"], r["object_id"]) if x})
        grow.requeue(conn, batches)
    else:
        raise Refused("Your comment is saved. This question needs an answer from you; there is nothing for CGS to read again.")
    conn.execute("UPDATE review_items SET status='closed', note='CGS is trying again with a comment', decided_by=%s, decided_at=now() WHERE id=%s", (user, item["id"]))


def comment(conn, item_id, user, text, retry):
    db.lock(conn)
    item = conn.execute("SELECT * FROM review_items WHERE id=%s FOR UPDATE", (item_id,)).fetchone()
    if not item or item["status"] != "open":
        raise Refused("This question has already been answered.")
    if str(text or "").strip() or not conn.execute("SELECT 1 FROM notes WHERE item_id=%s", (item_id,)).fetchone():
        add(conn, user, text, item)
    if retry:
        again(conn, item, user)
    db.audit(conn, user, "comment", item=item_id, kind=item["kind"], again=bool(retry))


def on_layout(conn, fp, user, text):
    """Comment on a table layout that has already been decided."""
    m = conn.execute("SELECT source FROM mappings WHERE fingerprint=%s", (fp,)).fetchone()
    if not m:
        raise Refused("This layout is already waiting to be read again.")
    conn.execute("UPDATE notes SET fingerprint=%s WHERE id=%s", (fp, add(conn, user, text, about=m["source"])))
