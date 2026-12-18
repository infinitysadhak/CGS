"""The only place that changes facts: matching names, adding claims, settling conflicts."""
import re
from difflib import SequenceMatcher

from psycopg.types.json import Jsonb

from .ontology import Ontology, norm

MULT = {"k": 1e3, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "m": 1e6, "mn": 1e6, "million": 1e6, "crore": 1e7, "crores": 1e7}


def numbers_in(name):
    """PCRF-MUM-1 and PCRF-MUM-01 carry the same numbers; PCRF-MUM-01 and PCRF-MUM-02 do not."""
    return [int(d) for d in re.findall(r"\d+", name)]


NAME = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:[-_/.][A-Za-z0-9]+)+\b|\b[A-Z][\w-]*(?: (?:[A-Z][\w-]*|\d+))*")


def known_names(conn, text, limit=40):
    """Names in this text that CGS already knows, with their official name and class. Close spellings are marked as a guess."""
    flat, out = norm(text), {}
    for r in conn.execute("""SELECT name AS seen, name, class FROM entities UNION ALL SELECT a.alias, e.name, e.class FROM entity_aliases a JOIN entities e ON e.id=a.entity_id""").fetchall():
        if len(norm(r["seen"])) > 2 and re.search(rf"(?<!\w){re.escape(r['seen'])}(?!\w)", text, re.I) or len(norm(r["seen"])) > 5 and norm(r["seen"]) in flat:
            out[norm(r["seen"])] = f"{r['seen']} ({r['class']})" if r["seen"] == r["name"] else f"{r['seen']} = {r['name']} ({r['class']})"
    tokens = list(dict.fromkeys(t for t in NAME.findall(text) if len(t) > 4 and norm(t) not in out))[:300]
    if tokens:
        for r in conn.execute("""SELECT t.seen, e.name, e.class FROM unnest(%s::text[]) t(seen) JOIN LATERAL
                (SELECT name, class, similarity(name, t.seen) s FROM entities WHERE similarity(name, t.seen) >= 0.6 ORDER BY s DESC LIMIT 3) e ON true ORDER BY e.s DESC""", (tokens,)).fetchall():
            if numbers_in(r["seen"]) == numbers_in(r["name"]):
                out.setdefault(norm(r["seen"]), f"{r['seen']} = probably {r['name']} ({r['class']})")
    return list(out.values())[:limit]


def number(text):
    """'1,200,000', '2.5 million' and '18 lakh sessions' to a number. Anything unclear gives None."""
    m = re.fullmatch(r"\s*(-?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z]+)?\s*(.*)", str(text))
    if not m:
        return None, ""
    n, word, rest = float(m[1].replace(",", "")), (m[2] or ""), m[3]
    if word.lower() in MULT:
        return n * MULT[word.lower()], rest.strip()
    return n, f"{word} {rest}".strip()


def term(conn, root, name):
    """Find a taxonomy term below `root` by label or alias."""
    rows = conn.execute("""WITH RECURSIVE t AS (SELECT * FROM taxonomy_terms WHERE id=%s UNION ALL
        SELECT c.* FROM taxonomy_terms c JOIN t ON c.parent=t.id) SELECT id,label,aliases FROM t WHERE id<>%s""", (root, root)).fetchall()
    n = norm(name)
    return next((r for r in rows if n in {norm(r["label"]), *map(norm, r["aliases"])}), None)


def open_review(conn, batch_id, kind, question, payload, key, level="L1"):
    r = conn.execute("""INSERT INTO review_items(batch_id,kind,question,payload,group_key,level) VALUES(%s,%s,%s,%s,%s,%s)
        ON CONFLICT (group_key) WHERE status='open' DO NOTHING RETURNING id""", (batch_id, kind, question, Jsonb(payload), key, level)).fetchone()
    return r["id"] if r else None


def entity(conn, onto: Ontology, cls, name, batch_id):
    name = re.sub(r"\s+", " ", str(name)).strip()[:200]
    n = norm(name)
    if not n:
        return None
    r = conn.execute("""SELECT id FROM entities WHERE class=%s AND norm=%s UNION ALL
        SELECT entity_id FROM entity_aliases WHERE class=%s AND norm=%s LIMIT 1""", (cls, n, cls, n)).fetchone()
    if r:
        return r["id"]
    t, root = None, onto.classes[cls].get("taxonomy")
    if root:
        t = term(conn, root, name)
        if t:
            label = t["label"]
            e = conn.execute("""INSERT INTO entities(class,name,norm,term_id) VALUES(%s,%s,%s,%s)
                ON CONFLICT(class,norm) DO UPDATE SET term_id=EXCLUDED.term_id RETURNING id""", (cls, label, norm(label), t["id"])).fetchone()
            if norm(label) != n:
                conn.execute("INSERT INTO entity_aliases VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING", (cls, n, name, e["id"]))
            return e["id"]
    e = conn.execute("INSERT INTO entities(class,name,norm) VALUES(%s,%s,%s) RETURNING id", (cls, name, n)).fetchone()["id"]
    if root:
        open_review(conn, batch_id, "new_term", f'Is "{name}" a new {cls.lower()}?',
                    {"entity_id": e, "class": cls, "name": name, "root": root}, f"term:{cls}:{n}")
    else:
        for o in conn.execute("SELECT id,name,norm FROM entities WHERE class=%s AND id<>%s AND similarity(norm,%s)>0.4", (cls, e, n)).fetchall():
            # PCRF-01 and PCRF-02 look alike but the numbers say they are different nodes
            if numbers_in(o["name"]) == numbers_in(name) and SequenceMatcher(None, n, o["norm"]).ratio() >= 0.88:
                same_entity(conn, batch_id, o["id"], e, "The names are nearly the same.")
    return e


def same_entity(conn, batch_id, a, b, why):
    a, b = sorted((a, b))
    key = f"same:{a}:{b}"
    if a == b or conn.execute("SELECT 1 FROM review_items WHERE group_key=%s", (key,)).fetchone():
        return                                         # already asked, also if the answer was no
    n = {r["id"]: r["name"] for r in conn.execute("SELECT id,name FROM entities WHERE id IN(%s,%s)", (a, b))}
    open_review(conn, batch_id, "same_entity", f'Are "{n[a]}" and "{n[b]}" the same?',
                {"keep": a, "merge": b, "names": [n[a], n[b]], "why": why}, key)


def add_claim(conn, onto, batch, *, kind, subject, subject_class, predicate, value, object_class=None, unit="",
              status, reason, method, evidence, mapping_fp=None):
    """Store one fact with its evidence. Returns the claim id, or None when it cannot be stored."""
    sid = entity(conn, onto, subject_class, subject, batch["id"])
    if not sid:
        return None
    oid, num, text, rule = None, None, None, onto.rule(predicate)
    if kind == "relation":
        oid = entity(conn, onto, object_class, value, batch["id"])
        if not oid or oid == sid:
            return None
    else:
        text = re.sub(r"\s+", " ", str(value)).strip()[:500]
        if not text:
            return None
        if rule.get("taxonomy"):
            t = term(conn, rule["taxonomy"], text)
            text = t["label"] if t else text
        if rule["type"] == "number":
            num, rest = number(text)
            unit = rest or unit or rule.get("unit", "")
            want = rule.get("unit", "")
            if num is None:
                status, reason = "pending", "The value is not a clear number."
            elif want and norm(want) not in norm(unit):
                status, reason = "pending", f"The unit is '{unit}' but this attribute uses {want}."
            else:
                unit = want
    same = conn.execute("""SELECT id,status FROM claims WHERE subject_id=%s AND predicate=%s AND valid_to IS NULL
        AND object_id IS NOT DISTINCT FROM %s AND (%s OR (value_num IS NOT NULL AND value_num IS NOT DISTINCT FROM %s) OR lower(value_text)=lower(%s))
        ORDER BY status='rejected' LIMIT 1""", (sid, predicate, oid, kind == "relation", num, text)).fetchone()
    if same:
        cid = same["id"]
        if same["status"] == "pending" and status == "accepted" and \
                not conn.execute("SELECT 1 FROM review_items WHERE status='open' AND kind='conflict' AND payload->'claims' @> %s", (Jsonb([cid]),)).fetchone():
            conn.execute("UPDATE claims SET status='accepted', reason=%s WHERE id=%s", (reason, cid))
    else:
        cid = conn.execute("""INSERT INTO claims(batch_id,kind,subject_id,predicate,object_id,value_text,value_num,unit,status,reason,method,mapping_fp,valid_from)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (batch["id"], kind, sid, predicate, oid, text, num, unit or None, status, reason, method, mapping_fp, batch["as_of"])).fetchone()["id"]
    for section_id, locator, quote in evidence:
        conn.execute("INSERT INTO evidence VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING", (cid, section_id, locator, quote[:1000]))
    settle(conn, onto, cid, batch["id"])
    return cid


def settle(conn, onto, cid, batch_id):
    """Apply 'single', 'over_time' and 'identifying' rules to an accepted claim."""
    c = conn.execute("SELECT * FROM claims WHERE id=%s", (cid,)).fetchone()
    if not c or c["status"] != "accepted" or c["valid_to"]:
        return
    rule = onto.rule(c["predicate"])
    if rule.get("identifying"):
        for o in conn.execute("""SELECT DISTINCT subject_id FROM claims WHERE predicate=%s AND lower(value_text)=lower(%s)
                AND status='accepted' AND valid_to IS NULL AND subject_id<>%s""", (c["predicate"], c["value_text"], c["subject_id"])).fetchall():
            same_entity(conn, batch_id, o["subject_id"], c["subject_id"], f"Both have {c['predicate']} {c['value_text']}.")
    if not rule.get("single"):
        return
    for o in conn.execute("""SELECT * FROM claims WHERE subject_id=%s AND predicate=%s AND id<>%s AND valid_to IS NULL
            AND (status='accepted' OR (status='pending' AND id IN (SELECT jsonb_array_elements(payload->'claims')::int FROM review_items WHERE kind='conflict' AND status='open')))""",
            (c["subject_id"], c["predicate"], cid)).fetchall():
        if rule.get("over_time") and o["valid_from"] != c["valid_from"]:
            old, new = (o, c) if o["valid_from"] < c["valid_from"] else (c, o)
            conn.execute("UPDATE claims SET valid_to=%s WHERE id=%s", (new["valid_from"], old["id"]))
            if old["id"] == cid:
                return
            continue
        key = f"conflict:{c['subject_id']}:{c['predicate']}"
        # a published value stays visible until somebody decides; new ones wait
        conn.execute("UPDATE claims SET status='pending', reason='Documents disagree.' WHERE id=ANY(%s) AND release_id IS NULL", ([cid, o["id"]],))
        r = conn.execute("SELECT id,payload FROM review_items WHERE group_key=%s AND status='open'", (key,)).fetchone()
        if r:
            ids = sorted({*r["payload"]["claims"], cid, o["id"]})
            conn.execute("UPDATE review_items SET payload=%s WHERE id=%s", (Jsonb({"claims": ids}), r["id"]))
        else:
            name = conn.execute("SELECT name FROM entities WHERE id=%s", (c["subject_id"],)).fetchone()["name"]
            open_review(conn, batch_id, "conflict", f"Which {c['predicate'].replace('_', ' ')} is right for {name}?",
                        {"claims": sorted([cid, o["id"]])}, key)


def merge(conn, onto, keep, gone, batch_id):
    """Make `gone` another name for `keep`."""
    g = conn.execute("SELECT * FROM entities WHERE id=%s", (gone,)).fetchone()
    if not g or keep == gone:
        return
    conn.execute("UPDATE claims SET subject_id=%s WHERE subject_id=%s", (keep, gone))
    conn.execute("UPDATE claims SET object_id=%s WHERE object_id=%s", (keep, gone))
    conn.execute("UPDATE entity_aliases SET entity_id=%s WHERE entity_id=%s", (keep, gone))
    conn.execute("INSERT INTO entity_aliases VALUES(%s,%s,%s,%s) ON CONFLICT(class,norm) DO UPDATE SET entity_id=EXCLUDED.entity_id", (g["class"], g["norm"], g["name"], keep))
    conn.execute("DELETE FROM claims WHERE object_id=subject_id")
    # questions about the merged name are closed or pointed at the one we keep
    conn.execute("UPDATE review_items SET status='closed', note='Entities were merged' WHERE status='open' AND kind='same_entity' AND (payload->'keep' IN(%s,%s)) AND (payload->'merge' IN(%s,%s))",
                 (Jsonb(keep), Jsonb(gone), Jsonb(keep), Jsonb(gone)))
    for f in ("keep", "merge"):
        conn.execute("UPDATE review_items SET payload=jsonb_set(payload,%s,%s) WHERE status='open' AND kind='same_entity' AND payload->%s=%s", ([f], Jsonb(keep), f, Jsonb(gone)))
    for old in (keep, gone):                       # conflicts are rebuilt below for the merged entity
        for r in conn.execute("SELECT id,payload FROM review_items WHERE status='open' AND kind='conflict' AND group_key LIKE %s", (f"conflict:{old}:%",)).fetchall():
            conn.execute("UPDATE claims SET status='accepted' WHERE id=ANY(%s) AND status='pending'", (r["payload"]["claims"],))
            conn.execute("UPDATE review_items SET status='closed', note='Rebuilt after a merge' WHERE id=%s", (r["id"],))
    conn.execute("DELETE FROM entities WHERE id=%s", (gone,))
    seen = {}
    for c in conn.execute("SELECT * FROM claims WHERE (subject_id=%s OR object_id=%s) AND valid_to IS NULL AND status<>'rejected' ORDER BY release_id NULLS LAST, status, id", (keep, keep)).fetchall():
        k = (c["subject_id"], c["predicate"], c["object_id"], c["value_num"] if c["value_num"] is not None else (c["value_text"] or "").lower())
        if k in seen:
            conn.execute("INSERT INTO evidence SELECT %s,section_id,locator,quote FROM evidence WHERE claim_id=%s ON CONFLICT DO NOTHING", (seen[k], c["id"]))
            drop_claim(conn, c["id"], seen[k])
        else:
            seen[k] = c["id"]
    for cid in seen.values():
        settle(conn, onto, cid, batch_id)


def drop_claim(conn, cid, into):
    """Remove a duplicate claim and repoint open questions that listed it."""
    for r in conn.execute("SELECT id,payload FROM review_items WHERE status='open' AND payload->'claims' @> %s", (Jsonb([cid]),)).fetchall():
        ids = sorted({into if i == cid else i for i in r["payload"]["claims"]})
        conn.execute("UPDATE review_items SET payload=%s WHERE id=%s", (Jsonb({**r["payload"], "claims": ids}), r["id"]))
    conn.execute("DELETE FROM claims WHERE id=%s", (cid,))


def publish(conn, onto, actor, batch_id=None):
    """Put every accepted, unpublished fact into one numbered release."""
    n = conn.execute("SELECT count(*) n FROM claims WHERE status='accepted' AND release_id IS NULL").fetchone()["n"]
    if not n:
        return None
    rid = conn.execute("INSERT INTO releases(batch_id,ontology_version,facts,created_by) VALUES(%s,%s,%s,%s) RETURNING id",
                       (batch_id, onto.version, n, actor)).fetchone()["id"]
    conn.execute("UPDATE claims SET release_id=%s WHERE status='accepted' AND release_id IS NULL", (rid,))
    return {"release": rid, "facts": n}
