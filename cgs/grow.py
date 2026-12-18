"""People adding to the taxonomy and ontology, and reading documents again afterwards."""
import copy
import hashlib
import json
import re

import yaml
from psycopg.types.json import Jsonb

from . import db, facts, models, settings
from .ontology import Ontology, norm
from .review import Refused, roles

GROUP = {"class": "classes", "relation": "relations", "attribute": "attributes"}


# ---------- ontology ----------

def problem(onto, d):
    """Why one change does not fit, or None. Used for changes from people and from the model."""
    if d["action"] == "alias":
        if not (onto.rule(d["alias_of"]) or d["alias_of"] in onto.classes):
            return f"{d['alias_of'] or 'the existing name'} is not in the ontology"
        return None if norm(d["candidate"]) else "the other name is empty"
    name = d["name"]
    if not re.fullmatch(r"[A-Z][A-Za-z0-9]{1,40}" if d["kind"] == "class" else r"[a-z][a-z0-9_]{1,40}", name):
        return f"'{name}' must look like " + ("SoftwareProduct" if d["kind"] == "class" else "made_by")
    if name in onto.classes or onto.rule(name):
        return f"{name} already exists"
    if not (d.get("definition") or "").strip():
        return f"{name} needs a meaning"
    if d.get("parent") and d["parent"] not in onto.classes:
        return f"the parent class {d['parent']} does not exist"
    if d["kind"] != "class" and d["domain"] not in onto.classes:
        return f"the class {d['domain'] or '(empty)'} that {name} belongs to does not exist"
    if d["kind"] == "relation" and d["range"] not in onto.classes:
        return f"the class {d['range'] or '(empty)'} that {name} points to does not exist"
    if d["kind"] == "attribute" and (d.get("value_type") or "text") not in ("text", "number"):
        return f"the type of {name} must be text or number"


def apply(body, d):
    """Put one checked change into an ontology body and say what it did."""
    if d["action"] == "alias":
        g = next(body[k] for k in GROUP.values() if d["alias_of"] in body[k])
        syn = g[d["alias_of"]].setdefault("synonyms", [])
        if norm(d["candidate"]) not in map(norm, syn):
            syn.append(d["candidate"])
        return f"{d['candidate']} is another name for {d['alias_of']}"
    new = {"description": d["definition"].strip()[:400]}
    if d["kind"] == "class" and d.get("parent"):
        new["parent"] = d["parent"]
    if d["kind"] == "relation":
        new.update(domain=d["domain"], range=d["range"])
    if d["kind"] == "attribute":
        new.update(domain=d["domain"], type=d.get("value_type") or "text")
        if (d.get("unit") or "").strip() and new["type"] == "number":
            new["unit"] = d["unit"].strip()[:30]
    for flag in ("single", "over_time", "identifying") if d["kind"] != "class" else ():
        if d.get(flag):
            new[flag] = True
    if d.get("candidate") and norm(d["candidate"]) != norm(d["name"]):
        new["synonyms"] = [d["candidate"]]
    body[GROUP[d["kind"]]][d["name"]] = new
    return f"Added {d['kind']} {d['name']}"


def apply_all(onto, changes):
    work, said = Ontology(onto.version, copy.deepcopy(onto.body)), []
    for d in changes:
        why = problem(work, d)
        if why:
            raise Refused(f"This does not fit the ontology: {why}.")
        said.append(apply(work.body, d))
    return work.body, said


def save_version(conn, body, said, user):
    text = said[0] if len(said) == 1 else f"{len(said)} changes: " + "; ".join(s.removeprefix("Added ") for s in said)
    return conn.execute("INSERT INTO ontology_versions(body,change,created_by) VALUES(%s,%s,%s) RETURNING version", (Jsonb(body), text[:1000], user)).fetchone()["version"]


def from_yaml(onto, text):
    """Read additions written like config/ontology.yaml. What already exists is left alone."""
    try:
        d = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise Refused(f"This is not valid YAML: {str(e).splitlines()[0][:150]}") from None
    if not isinstance(d, dict) or not set(d) & set(GROUP.values()) or set(d) - set(GROUP.values()):
        raise Refused("The file needs the sections classes, relations and attributes, like the ontology you can download.")
    changes, skipped = [], []
    for kind, group in GROUP.items():
        rows = d.get(group) or {}
        if not isinstance(rows, dict) or not all(isinstance(r, dict) for r in rows.values()):
            raise Refused(f"Each entry under {group} needs a name and its settings.")
        for name, r in rows.items():
            name = str(name)
            if name in onto.body[group]:
                skipped.append(name)
                continue
            changes.append({"action": "new", "kind": kind, "name": name, "candidate": name, "alias_of": "", "definition": str(r.get("description") or ""), "parent": r.get("parent"),
                            "domain": r.get("domain") or "", "range": r.get("range") or "", "value_type": r.get("type") or "text", "unit": str(r.get("unit") or ""),
                            **{f: bool(r.get(f)) for f in ("single", "over_time", "identifying")}})
    order = {c["name"]: c for c in changes if c["kind"] == "class"}      # a parent must be added before its children
    done = []
    def put(c, seen=()):
        if c in done:
            return
        if c["parent"] in order and c["parent"] not in seen:
            put(order[c["parent"]], (*seen, c["name"]))
        done.append(c)
    for c in order.values():
        put(c)
    return done + [c for c in changes if c["kind"] != "class"], skipped


def packs():
    return {p.stem: p for p in sorted((settings.CONFIG / "packs").glob("*.yaml"))}


def propose_ontology(conn, user, body):
    """Opens one question for L1 and L2. A proposal by an L1 approver counts as their approval."""
    onto, skipped = Ontology.current(conn), []
    if body.get("pack"):
        p = packs().get(str(body["pack"]))
        if not p:
            raise Refused("That starter set does not exist.")
        changes, skipped = from_yaml(onto, p.read_text())
    elif body.get("yaml"):
        if len(str(body["yaml"])) > 200_000:
            raise Refused("The file is too large.")
        changes, skipped = from_yaml(onto, str(body["yaml"]))
    else:
        c = body.get("change") or {}
        g = lambda k: str(c.get(k) or "").strip()
        if g("action") not in ("new", "alias") or g("kind") not in GROUP:
            raise Refused("Choose what to add.")
        changes = [{**{k: g(k) for k in ("action", "kind", "name", "alias_of", "definition", "parent", "domain", "range", "value_type", "unit")},
                    "candidate": g("candidate") or g("name"), **{f: bool(c.get(f)) for f in ("single", "over_time", "identifying")}}]
    if not changes:
        raise Refused("Everything in it is already in the ontology.")
    apply_all(onto, changes)                             # refuse now rather than after approval
    key = "set:" + hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()[:24]
    l1 = "l1" in roles(user)
    title = f"Add {len(changes)} items to the ontology?" if len(changes) > 1 else (
        f'Treat "{changes[0]["candidate"]}" as another name for {changes[0]["alias_of"]}?' if changes[0]["action"] == "alias" else f'Add the {changes[0]["kind"]} "{changes[0]["name"]}" to the ontology?')
    item = facts.open_review(conn, None, "ontology_set", title, {"changes": changes, "by": user}, key, "L2" if l1 else "L1")
    if not item:
        raise Refused("The same proposal is already waiting in Review.")
    if l1:
        conn.execute("UPDATE review_items SET l1_by=%s WHERE id=%s", (user, item))
    db.audit(conn, user, "propose ontology", item=item, names=[c["name"] or c["candidate"] for c in changes])
    return {"item": item, "level": "L2" if l1 else "L1", "added": len(changes), "skipped": skipped}


# ---------- taxonomy ----------

def parse_terms(text):
    """One term per line: Label | other name, other name"""
    out = []
    for line in str(text or "").splitlines():
        label, _, other = line.partition("|")
        label = re.sub(r"\s+", " ", label).strip()
        if not label and not other.strip():
            continue
        if not norm(label) or len(label) > 120:
            raise Refused(f"Cannot use this line: {line.strip()[:80]}")
        out.append({"label": label, "aliases": [a for a in (re.sub(r"\s+", " ", x).strip() for x in other.split(",")) if norm(a)]})
    if not out:
        raise Refused("Write at least one term.")
    if len(out) > 500:
        raise Refused("Add at most 500 terms at once.")
    return out


def root_of(conn, tid):
    return conn.execute("""WITH RECURSIVE t AS (SELECT id,parent FROM taxonomy_terms WHERE id=%s UNION ALL SELECT p.id,p.parent FROM taxonomy_terms p JOIN t ON p.id=t.parent)
        SELECT id FROM t WHERE parent IS NULL""", (tid,)).fetchone()["id"]


def add_terms(conn, parent, terms, batch_id=None):
    """Add terms below `parent`. A label that is already there gets the new aliases."""
    root = root_of(conn, parent) if parent else None
    added = 0
    for t in terms:
        known = facts.term(conn, root, t["label"]) if root else conn.execute("SELECT * FROM taxonomy_terms WHERE parent IS NULL AND lower(label)=lower(%s)", (t["label"],)).fetchone()
        if known:
            tid, names = known["id"], {norm(known["label"]), *map(norm, known["aliases"])}
        else:
            tid, names = f"{parent}-{norm(t['label'])}" if parent else norm(t["label"]), {norm(t["label"])}
            if conn.execute("SELECT 1 FROM taxonomy_terms WHERE id=%s", (tid,)).fetchone():
                raise Refused(f"{t['label']} is already used elsewhere in the taxonomy.")
            conn.execute("INSERT INTO taxonomy_terms(id,label,parent) VALUES(%s,%s,%s)", (tid, t["label"], parent))
            added += 1
        for a in t["aliases"]:
            if norm(a) in names:
                continue
            other = facts.term(conn, root, a) if root else None
            if other and other["id"] != tid:
                raise Refused(f"\"{a}\" already means {other['label']}, so it cannot also mean {t['label']}.")
            conn.execute("UPDATE taxonomy_terms SET aliases=aliases||%s WHERE id=%s", (Jsonb([a]), tid))
            names.add(norm(a)); added += 1
        if root:
            link(conn, root, tid, names, batch_id)
    return added


def link(conn, root, tid, names, batch_id):
    """Items already found under one of these names now belong to the term, and open questions about them are settled."""
    onto = Ontology.current(conn)
    label = conn.execute("SELECT label FROM taxonomy_terms WHERE id=%s", (tid,)).fetchone()["label"]
    for cls in [n for n, c in onto.classes.items() if c.get("taxonomy") == root]:
        found = conn.execute("SELECT id FROM entities WHERE class=%s AND norm=ANY(%s)", (cls, list(names))).fetchall()
        if not found:
            continue
        keep = conn.execute("INSERT INTO entities(class,name,norm,term_id) VALUES(%s,%s,%s,%s) ON CONFLICT(class,norm) DO UPDATE SET term_id=EXCLUDED.term_id RETURNING id", (cls, label, norm(label), tid)).fetchone()["id"]
        for e in found:
            conn.execute("UPDATE review_items SET status='closed', note='Added to the taxonomy' WHERE status='open' AND kind='new_term' AND payload->'entity_id'=%s", (Jsonb(e["id"]),))
            if e["id"] != keep:
                facts.merge(conn, onto, keep, e["id"], batch_id)


def propose_terms(conn, user, body):
    db.lock(conn)
    parent, terms = body.get("parent") or None, parse_terms(body.get("terms"))
    p = conn.execute("SELECT label FROM taxonomy_terms WHERE id=%s", (parent,)).fetchone() if parent else None
    if parent and not p:
        raise Refused("Choose where the terms belong.")
    if "l1" in roles(user):
        n = add_terms(conn, parent, terms)
        if not n:
            raise Refused("All of these are already in the taxonomy.")
        db.audit(conn, user, "add terms", parent=parent, terms=terms)
        facts.publish(conn, Ontology.current(conn), user)
        return {"applied": True, "added": n}
    key = "terms:" + hashlib.sha256(json.dumps([parent, terms]).encode()).hexdigest()[:24]
    where = f"under {p['label']}" if p else "as new top-level groups"
    item = facts.open_review(conn, None, "taxonomy", f"Add {len(terms)} term{'s' if len(terms) > 1 else ''} {where}?", {"parent": parent, "terms": terms, "by": user}, key)
    if not item:
        raise Refused("The same proposal is already waiting in Review.")
    db.audit(conn, user, "propose terms", item=item)
    return {"applied": False, "added": len(terms)}


# ---------- read again ----------

def idle(conn):
    if conn.execute("SELECT 1 FROM batches WHERE status='running'").fetchone():
        raise Refused("A batch is being processed. Try again when it has finished.")


def requeue(conn, batches):
    conn.execute("UPDATE batches SET status='queued', stage='Waiting to be read again' WHERE id=ANY(%s) AND status IN('done','failed')", (list(batches),))


def reread_layout(conn, fp, user, check=True):
    """Undo a layout decision and everything that came only from it, then let the model map it again."""
    db.lock(conn)
    if check:
        idle(conn)
    if not conn.execute("SELECT 1 FROM mappings WHERE fingerprint=%s", (fp,)).fetchone():
        raise Refused("This layout is already waiting to be read again.")
    fps = {fp} | {r["fingerprint"] for r in conn.execute("""SELECT c.fingerprint FROM source_tables c JOIN source_tables p ON p.document_id=c.document_id AND p.path='root'
        WHERE p.fingerprint=%s AND c.parent IS NOT NULL""", (fp,))}                      # list rows link to the main node of their config
    onto, batches, touched = Ontology.current(conn), set(), set()
    for t in conn.execute("SELECT t.*, d.batch_id FROM source_tables t JOIN documents d ON d.id=t.document_id WHERE t.fingerprint=ANY(%s)", (list(fps),)).fetchall():
        batches.add(t["batch_id"])
        touched |= {r["claim_id"] for r in conn.execute("""DELETE FROM evidence WHERE locator=ANY(%s) AND section_id IN
            (SELECT id FROM sections WHERE document_id=%s AND kind='table') RETURNING claim_id""", ([r["loc"] for r in t["rows"]], t["document_id"]))}
    gone = conn.execute("DELETE FROM claims c WHERE id=ANY(%s) AND NOT EXISTS(SELECT 1 FROM evidence WHERE claim_id=c.id) RETURNING *", (list(touched),)).fetchall()
    # facts another document also states survive, but a rejection that came from this layout does not
    conn.execute("UPDATE claims SET status='pending', mapping_fp=NULL, reason='Found in another source too.' WHERE mapping_fp=ANY(%s) AND status='rejected' AND reason LIKE 'Mapping rejected%%'", (list(fps),))
    ids = {g["id"] for g in gone}
    for r in conn.execute("SELECT id,kind,payload FROM review_items WHERE status='open' AND payload ? 'claims'").fetchall():
        left = [i for i in r["payload"]["claims"] if i not in ids]
        if len(left) == len(r["payload"]["claims"]):
            continue
        if left and (r["kind"] != "conflict" or len(left) > 1):
            conn.execute("UPDATE review_items SET payload=%s WHERE id=%s", (Jsonb({**r["payload"], "claims": left}), r["id"]))
            continue
        conn.execute("UPDATE review_items SET status='closed', note='The table is being read again' WHERE id=%s", (r["id"],))
        for i in left:
            conn.execute("UPDATE claims SET status='accepted', reason='No other document disagrees any more.' WHERE id=%s AND status='pending'", (i,))
            facts.settle(conn, onto, i, None)
    for g in gone:                                        # an older value that this layout had closed is current again
        if onto.rule(g["predicate"]).get("single") and not conn.execute("SELECT 1 FROM claims WHERE subject_id=%s AND predicate=%s AND status='accepted' AND valid_to IS NULL", (g["subject_id"], g["predicate"])).fetchone():
            conn.execute("""UPDATE claims SET valid_to=NULL WHERE id=(SELECT id FROM claims WHERE subject_id=%s AND predicate=%s AND status='accepted' AND valid_to=%s ORDER BY valid_from DESC, id DESC LIMIT 1)""",
                         (g["subject_id"], g["predicate"], g["valid_from"]))
    drop_unused(conn, {g["subject_id"] for g in gone} | {g["object_id"] for g in gone if g["object_id"]})
    conn.execute("UPDATE review_items SET status='closed', note='The table is being read again' WHERE status='open' AND group_key=ANY(%s)", ([f"mapping:{f}" for f in fps],))
    conn.execute("DELETE FROM mappings WHERE fingerprint=ANY(%s)", (list(fps),))
    conn.execute("UPDATE source_tables SET done=false WHERE fingerprint=ANY(%s)", (list(fps),))
    requeue(conn, batches)
    db.audit(conn, user, "read layout again", fingerprints=sorted(fps), facts_removed=len(gone))
    return {"removed": len(gone), "batches": len(batches)}


def drop_unused(conn, ids):
    """Remove items that no fact mentions any more, and the open questions about them."""
    lost = [r["id"] for r in conn.execute("SELECT id FROM entities e WHERE id=ANY(%s) AND NOT EXISTS(SELECT 1 FROM claims WHERE subject_id=e.id OR object_id=e.id)", (list(ids),))]
    if lost:
        conn.execute("""UPDATE review_items SET status='closed', note='Being read again' WHERE status='open' AND kind IN('same_entity','new_term')
            AND ((payload->>'keep')::int=ANY(%s) OR (payload->>'merge')::int=ANY(%s) OR (payload->>'entity_id')::int=ANY(%s))""", (lost, lost, lost))
        conn.execute("DELETE FROM entities WHERE id=ANY(%s)", (lost,))


def reread_batch(conn, bid, user):
    db.lock(conn)
    idle(conn)
    if not conn.execute("SELECT 1 FROM batches WHERE id=%s AND status='done'", (bid,)).fetchone():
        raise Refused("This batch is not finished yet.")
    n, fps = refresh(conn, bid, user)
    if models.get("vision"):                              # pictures that no model has looked at yet
        n += conn.execute("SELECT count(*) n FROM pictures p JOIN sections s ON s.id=p.section_id JOIN documents d ON d.id=s.document_id WHERE d.batch_id=%s AND NOT p.described", (bid,)).fetchone()["n"]
    if not n and not fps:
        raise Refused("This batch was already read with the current ontology.")
    requeue(conn, [bid])
    db.audit(conn, user, "read batch again", batch=bid, sections=n, layouts=fps)
    return {"sections": n, "layouts": fps}


def refresh(conn, bid, user="system"):
    """Mark the text of a batch, and its tables that nobody has decided on, to be read with today's ontology."""
    db.lock(conn)
    v = Ontology.current(conn).version
    n = conn.execute("UPDATE sections SET extracted=false WHERE kind<>'table' AND ontology_version<%s AND document_id IN(SELECT id FROM documents WHERE batch_id=%s) RETURNING id", (v, bid)).rowcount
    fps = [r["fingerprint"] for r in conn.execute("""SELECT DISTINCT m.fingerprint FROM mappings m JOIN source_tables t ON t.fingerprint=m.fingerprint JOIN documents d ON d.id=t.document_id
        WHERE d.batch_id=%s AND m.status IN('pending','unused') AND COALESCE(m.ontology_version,1)<%s""", (bid, v))]
    for fp in fps:
        if conn.execute("SELECT 1 FROM mappings WHERE fingerprint=%s", (fp,)).fetchone():
            reread_layout(conn, fp, user, check=False)
    return n, len(fps)


def layouts(conn):
    return conn.execute("""SELECT m.fingerprint, m.source, m.status, m.mapping, COALESCE(m.ontology_version,1) ontology_version,
        (SELECT count(*) FROM claims WHERE mapping_fp=m.fingerprint AND status='accepted' AND release_id IS NOT NULL) facts FROM mappings m ORDER BY m.source""").fetchall()


# ---------- a draft made by another assistant, for example Copilot ----------

def import_draft(conn, user, text):
    """Checks a draft against the documents CGS has read, then opens the same two lists that CGS uses for its own drafts."""
    from . import learn
    text = re.sub(r"^\s*```[a-z]*\s*$", "", str(text or ""), flags=re.M).strip()      # assistants often wrap their answer
    if len(text) > 500_000:
        raise Refused("The draft is too large. Import it in parts.")
    try:
        d = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise Refused(f"This is not valid YAML or JSON: {str(e).splitlines()[0][:150]}") from None
    if not isinstance(d, dict) or not set(d) & {"taxonomy", *GROUP.values()}:
        raise Refused("The draft needs at least one of: taxonomy, classes, relations, attributes. Use the instructions on this page to create it.")
    onto = Ontology.current(conn)
    texts = [r["text"] for r in conn.execute("SELECT text FROM sections").fetchall()]
    whole = norm(" ".join(texts))
    spaced = " ".join(texts).casefold()

    def found(name):
        name = str(name)
        return bool(re.search(rf"(?<!\w){re.escape(name.casefold())}(?!\w)", spaced)) or (len(norm(name)) > 5 and norm(name) in whole)

    rows, seen, ghosts = [], set(), 0
    entries = d.get("taxonomy") or []
    if not isinstance(entries, list) or not all(isinstance(e, dict) and e.get("term") for e in entries):
        raise Refused("Each entry under taxonomy needs a term and what it belongs under.")
    for e in entries[:500]:
        name = re.sub(r"\s+", " ", str(e["term"])).strip()
        k = norm(name)
        if not k or k in seen or learn.declined(conn, "term:" + k) or learn.is_instance(name):
            continue
        seen.add(k)
        aliases = [str(a).strip() for a in (e.get("aliases") or []) if norm(a)] if isinstance(e.get("aliases"), list) else []
        real = found(name) or any(map(found, aliases))
        ghosts += not real
        src = str(e.get("source") or "").strip()
        rows.append({"term": name, "aliases": set(aliases), "under": str(e.get("under") or "").split(">")[-1].strip() or name, "action": "add", "docs": set(), "n": 0,
                     "quote": ("Found in your documents. " if real else "NOT found in the documents CGS has read. ") + (f"Draft says: {src[:140]}" if src else "")})
    terms = learn.place(conn, rows, groups_of=1)
    for t in terms:
        t["unproven"] = t["quote"].startswith("NOT")
    known = conn.execute("SELECT label,aliases FROM taxonomy_terms").fetchall()
    have = {norm(x) for r in known for x in (r["label"], *r["aliases"])}
    terms = [t for t in terms if norm(t["label"]) not in have or any(norm(a) not in have for a in t["aliases"])]

    body = {g: d.get(g) for g in GROUP.values() if d.get(g)}
    changes, skipped, unfit = [], [], 0
    if body:
        changes, skipped = from_yaml(onto, yaml.safe_dump(body))
        src = {str(n): str(r.get("source") or "") for g in body.values() for n, r in g.items() if isinstance(r, dict)}
        offered = [{**learn.tidy({**c, "parent": c["parent"] or ""}), "source": src.get(c["name"], "")[:140] or "the imported draft"} for c in changes if not learn.declined(conn, "onto:" + norm(c["name"]))]
        changes = learn.fit(onto, offered)
        unfit = len(offered) - len(changes)
    if not terms and not changes:
        raise Refused("Nothing new in this draft: everything is already known, was rejected before, or does not fit.")
    key = hashlib.sha256(text.encode()).hexdigest()[:24]
    if terms:
        facts.open_review(conn, None, "learned_terms", f"{len(terms)} names for the taxonomy from an imported draft. Which are right?", {"terms": terms, "by": user}, f"draft_terms:{key}")
    if changes:
        facts.open_review(conn, None, "ontology_set", f"{len(changes)} additions to the ontology from an imported draft. Which are right?", {"changes": changes, "by": user, "learned": True}, f"draft_set:{key}")
    db.audit(conn, user, "import draft", terms=len(terms), changes=len(changes), not_found=ghosts)
    return {"terms": len(terms), "changes": len(changes), "not_found": sum(t["unproven"] for t in terms), "known": len(skipped), "unfit": unfit}


def draft_prompt(conn):
    """What to ask the other assistant. It includes the names CGS already has, so the answer builds on them."""
    onto = Ontology.current(conn)
    groups = conn.execute("SELECT label FROM taxonomy_terms WHERE id IN(SELECT parent FROM taxonomy_terms) OR parent IS NULL ORDER BY label LIMIT 80").fetchall()
    return (settings.CONFIG / "draft_prompt.txt").read_text().replace("{GROUPS}", ", ".join(g["label"] for g in groups)) \
        .replace("{CLASSES}", ", ".join(onto.classes)).replace("{RELATIONS}", ", ".join(f"{n} ({r['domain']} to {r['range']})" for n, r in onto.relations.items())) \
        .replace("{ATTRIBUTES}", ", ".join(f"{n} ({r['domain']})" for n, r in onto.attributes.items()))
