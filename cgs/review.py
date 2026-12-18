"""What happens when a person answers a question."""
import yaml
from psycopg.types.json import Jsonb

from . import db, facts, settings
from .ontology import Ontology


class Refused(Exception):
    pass


def one_step():
    return settings.APPROVALS == "admin"


def roles(user):
    u = yaml.safe_load((settings.CONFIG / "users.yaml").read_text()) or {}
    if one_step():
        return ["l1", "l2", "admin"] if user in (u.get("admin") or []) else []
    return [r for r in ("l1", "l2", "admin") if user in (u.get(r) or [])]


def describe(conn, r):
    """Add what the reviewer needs to see."""
    p = r["payload"]
    out = {**r, "claims": claims(conn, p["claims"]) if "claims" in p else []}
    if r["kind"] == "mapping":
        m = conn.execute("SELECT source,mapping,COALESCE(ontology_version,1) v FROM mappings WHERE fingerprint=%s", (p["fingerprint"],)).fetchone()
        out["mapping"] = m["mapping"]
        out["old_ontology"] = m["v"] < Ontology.current(conn).version
        out["claims"] = claims(conn, [c["id"] for c in conn.execute("SELECT id FROM claims WHERE mapping_fp=%s AND status='pending' ORDER BY id LIMIT 6", (p["fingerprint"],))])
        out["count"] = conn.execute("SELECT count(*) n FROM claims WHERE mapping_fp=%s AND status='pending'", (p["fingerprint"],)).fetchone()["n"]
    if r["kind"] == "same_entity":
        out["sides"] = [claims(conn, [c["id"] for c in conn.execute("SELECT id FROM claims WHERE subject_id=%s AND status<>'rejected' AND valid_to IS NULL ORDER BY id LIMIT 6", (e,))]) for e in (p["keep"], p["merge"])]
    if r["kind"] == "taxonomy" and p["parent"]:
        out["parent"] = (conn.execute("SELECT label FROM taxonomy_terms WHERE id=%s", (p["parent"],)).fetchone() or {}).get("label")
    if r["kind"] == "ontology":
        out["sources"] = conn.execute("""SELECT d.filename AS file,s.locator AS "where",e.quote,s.id section FROM candidate_evidence e JOIN sections s ON s.id=e.section_id
            JOIN documents d ON d.id=s.document_id WHERE e.candidate_id=%s ORDER BY s.id LIMIT 6""", (p["candidate_id"],)).fetchall()
    if r["kind"] == "new_term":
        out["claims"] = claims(conn, [c["id"] for c in conn.execute("SELECT id FROM claims WHERE (subject_id=%s OR object_id=%s) AND status<>'rejected' ORDER BY id LIMIT 6", (p["entity_id"], p["entity_id"]))])
        out["options"] = conn.execute("SELECT id,label FROM taxonomy_terms WHERE parent=%s ORDER BY label", (p["root"],)).fetchall()
    out["comments"] = conn.execute("SELECT text,by_user,at,used FROM notes WHERE item_id=%s ORDER BY id", (r["id"],)).fetchall()
    return out


def claims(conn, ids):
    if not ids:
        return []
    return conn.execute("""SELECT c.id,c.kind,s.name subject,s.id subject_id,s.class subject_class,c.predicate,COALESCE(o.name,c.value_text) AS value,c.object_id,o.class object_class,c.value_num,c.unit,
        c.status,c.reason,c.method,c.valid_from,c.valid_to,c.release_id,
        COALESCE((SELECT jsonb_agg(jsonb_build_object('file',d.filename,'where',e.locator,'quote',e.quote,'section',e.section_id) ORDER BY e.section_id)
          FROM evidence e JOIN sections x ON x.id=e.section_id JOIN documents d ON d.id=x.document_id WHERE e.claim_id=c.id),'[]') sources
        FROM claims c JOIN entities s ON s.id=c.subject_id LEFT JOIN entities o ON o.id=c.object_id WHERE c.id=ANY(%s) ORDER BY c.id""", (ids,)).fetchall()


def decide(conn, item_id, user, accept, body):
    db.lock(conn)
    r = conn.execute("SELECT * FROM review_items WHERE id=%s FOR UPDATE", (item_id,)).fetchone()
    if not r or r["status"] != "open":
        raise Refused("This question has already been answered.")
    mine = roles(user)
    if r["level"].lower() not in mine:
        raise Refused("This needs an admin." if one_step() else f"This needs an {r['level']} approver.")
    onto, p, b = Ontology.current(conn), r["payload"], r["batch_id"]
    if str(body.get("comment") or "").strip():
        from . import notes
        notes.add(conn, user, body["comment"], r)
    final = True
    if r["kind"] == "mapping":
        conn.execute("UPDATE mappings SET status=%s WHERE fingerprint=%s", ("approved" if accept else "rejected", p["fingerprint"]))
        ids = [c["id"] for c in conn.execute("""UPDATE claims SET status=%s, reason=%s WHERE mapping_fp=%s AND status='pending' AND reason LIKE 'Waiting%%' RETURNING id""",
               ("accepted" if accept else "rejected", f"Mapping {'approved' if accept else 'rejected'} by {user}.", p["fingerprint"]))]
        for i in sorted(ids) if accept else []:
            facts.settle(conn, onto, i, b)
    elif r["kind"] == "facts":
        wrong = set(body.get("wrong") or []) & set(p["claims"]) if accept else set(p["claims"])
        conn.execute("UPDATE claims SET status='rejected', reason=%s WHERE id=ANY(%s)", (f"Rejected by {user}.", list(wrong)))
        right = [i for i in p["claims"] if i not in wrong]
        conn.execute("UPDATE claims SET status='accepted', reason=%s WHERE id=ANY(%s)", (f"Approved by {user}.", right))
        for i in right:
            facts.settle(conn, onto, i, b)
    elif r["kind"] == "conflict":
        pick = body.get("pick")
        if accept and pick not in p["claims"]:
            raise Refused("Choose which value is right.")
        conn.execute("UPDATE claims SET status='rejected', reason=%s WHERE id=ANY(%s)", (f"Rejected by {user} when documents disagreed.", [i for i in p["claims"] if not accept or i != pick]))
        if accept:
            conn.execute("UPDATE claims SET status='accepted', reason=%s WHERE id=%s", (f"Chosen by {user} when documents disagreed.", pick))
    elif r["kind"] == "same_entity" and accept:
        conn.execute("UPDATE review_items SET status='accepted', decided_by=%s, decided_at=now() WHERE id=%s", (user, item_id))
        facts.merge(conn, onto, p["keep"], p["merge"], b)
    elif r["kind"] == "new_term":
        new_term(conn, onto, p, accept, body, b)
    elif r["kind"] == "taxonomy" and accept:
        from . import grow
        grow.add_terms(conn, p["parent"], p["terms"])
    elif r["kind"] == "learned_terms":
        from . import learn
        no = set(body.get("skip") or []) if accept else set(range(len(p["terms"])))
        for i, t in enumerate(p["terms"]):
            if i in no:
                learn.decline(conn, "term:" + facts.norm(t["label"]), t["label"], user)
        if accept:
            added, left = learn.apply_terms(conn, [t for i, t in enumerate(p["terms"]) if i not in no])
            body = {**body, "note": f"Added {added}." + (" Left out: " + "; ".join(left) if left else "")}
    elif r["kind"] in ("ontology", "ontology_set"):
        if r["kind"] == "ontology_set" and p.get("learned"):
            from . import learn
            no = set(body.get("skip") or []) if accept else set(range(len(p["changes"])))
            for i, d in enumerate(p["changes"]):
                if i in no:
                    learn.decline(conn, "onto:" + facts.norm(d["name"]), d["name"], user)
            if accept:
                p = {**p, "changes": learn.fit(onto, [d for i, d in enumerate(p["changes"]) if i not in no])}
                if not p["changes"]:
                    raise Refused("Nothing is left to add. Use Reject all instead.")
                conn.execute("UPDATE review_items SET payload=%s WHERE id=%s", (Jsonb(p), item_id))
        if accept and r["level"] == "L1" and not one_step():
            conn.execute("UPDATE review_items SET level='L2', l1_by=%s WHERE id=%s", (user, item_id))
            final = False
        elif accept:
            if user == r["l1_by"] and not one_step():
                raise Refused("L1 and L2 approval must come from different people.")
            if r["kind"] == "ontology":
                change_ontology(conn, onto, p, user)
            else:
                from . import grow
                body_, said = grow.apply_all(onto, p["changes"])
                grow.save_version(conn, body_, said, user)
        if r["kind"] == "ontology":
            conn.execute("UPDATE candidates SET status=%s WHERE id=%s", ("proposed" if not final else "accepted" if accept else "rejected", p["candidate_id"]))
    if final:
        conn.execute("UPDATE review_items SET status=%s, decided_by=%s, decided_at=now(), note=%s WHERE id=%s",
                     ("accepted" if accept else "rejected", user, (body.get("note") or "")[:500], item_id))
    if final and r["kind"] in ("learned_terms", "ontology_set") and b:
        from . import learn
        learn.resume(conn, b)
    db.audit(conn, user, "approve" if accept else "reject", item=item_id, kind=r["kind"], level=r["level"], question=r["question"], answer=body, approvals=settings.APPROVALS)
    return facts.publish(conn, Ontology.current(conn), user, b)


def new_term(conn, onto, p, accept, body, batch_id):
    e = conn.execute("SELECT * FROM entities WHERE id=%s", (p["entity_id"],)).fetchone()
    if not e:
        return
    if accept and body.get("alias_of"):
        t = conn.execute("SELECT * FROM taxonomy_terms WHERE id=%s AND parent=%s", (body["alias_of"], p["root"])).fetchone()
        if not t:
            raise Refused("Choose an existing term.")
        conn.execute("UPDATE taxonomy_terms SET aliases=aliases||%s WHERE id=%s", (Jsonb([p["name"]]), t["id"]))
        label, n = t["label"], facts.norm(t["label"])
        keep = conn.execute("""INSERT INTO entities(class,name,norm,term_id) VALUES(%s,%s,%s,%s) ON CONFLICT(class,norm) DO UPDATE SET term_id=EXCLUDED.term_id RETURNING id""", (e["class"], label, n, t["id"])).fetchone()["id"]
        facts.merge(conn, onto, keep, e["id"], batch_id)
    elif accept:
        tid = f"{p['root']}-{facts.norm(p['name'])}"
        conn.execute("INSERT INTO taxonomy_terms(id,label,parent) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING", (tid, p["name"], p["root"]))
        conn.execute("UPDATE entities SET term_id=%s WHERE id=%s", (tid, e["id"]))
    else:                                           # not a real term: its facts go too
        conn.execute("UPDATE claims SET status='rejected', reason='Not a valid term.' WHERE subject_id=%s OR object_id=%s", (e["id"], e["id"]))


def change_ontology(conn, onto, d, user):
    from . import grow
    body, said = grow.apply_all(onto, [d])
    grow.save_version(conn, body, said, user)
    # read again only the sections that mentioned the new concept
    rows = conn.execute("""UPDATE sections SET extracted=false WHERE id IN(SELECT section_id FROM candidate_evidence WHERE candidate_id=%s)
        RETURNING (SELECT batch_id FROM documents WHERE id=document_id) batch""", (d["candidate_id"],)).fetchall()
    conn.execute("UPDATE batches SET status='queued', stage='Re-reading sections after an ontology change' WHERE id=ANY(%s) AND status='done'", (list({r["batch"] for r in rows}),))
