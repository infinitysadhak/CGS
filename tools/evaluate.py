"""Measures how accurate CGS is with your real models, on documents you have labelled.

  python -m tools.evaluate evaluation/pcrf_demo.yaml

It uses the models saved in Settings, and a separate database that it EMPTIES on every run. Create that once and
set CGS_EVAL_DSN to it. Its name must end in _eval. Your real knowledge is not touched.

Facts are scored before any person corrects them. For the questions, a reviewer is then simulated from your labels,
so a wrong answer there points to the question answering, not to a missed fact."""
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

import psycopg
import yaml
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from cgs import db, facts, models, pipeline, semantic, settings
from cgs.ontology import Ontology, norm
from cgs.parse import TYPES


class Labels:
    def __init__(self, path):
        self.path, self.d = Path(path), yaml.safe_load(Path(path).read_text())
        self.same = {norm(a): norm(k) for k, v in (self.d.get("names") or {}).items() for a in v}
        self.folder = (self.path.parent / self.d["documents"]).resolve()
        onto = live()[0] or yaml.safe_load((settings.CONFIG / "ontology.yaml").read_text())
        self.rules = {**onto["relations"], **onto["attributes"]}
        self.facts = {f: {self.fact(x) for x in rows} for f, rows in self.d["facts"].items()}
        self.traps = {self.fact(x) for x in self.d.get("traps") or []}
        lost = [f for f in self.facts if not (self.folder / f).is_file()]
        if lost:
            sys.exit(f"Not found in {self.folder}: {', '.join(lost)}")

    def name(self, s):
        return self.same.get(norm(s), norm(s))

    def value(self, predicate, v):
        if self.rules.get(predicate, {}).get("type") == "number":
            n = facts.number(v)[0]
            return n if n is not None else norm(v)
        # 15.0 and 150 are different versions, so punctuation inside numbers must count
        return self.same.get(norm(v)) or (norm(v) if not any(c.isdigit() for c in str(v)) or predicate not in self.rules or "range" in self.rules[predicate] else str(v).strip().casefold())

    def fact(self, text):
        p = [x.strip().strip("\"'") for x in str(text).split("|")]
        if len(p) != 3 or p[1] not in self.rules:
            sys.exit(f"Cannot read this label: {text}\nWrite: subject | relation or attribute from config/ontology.yaml | value")
        return self.key(*p)

    def key(self, subject, predicate, value):
        return self.name(subject), predicate, self.value(predicate, value)


def live():
    """The ontology and taxonomy in use now. They grow in the portal, so the files in config may be behind."""
    try:
        with db.connect() as c:
            if c.execute("SELECT to_regclass('ontology_versions') t").fetchone()["t"]:
                return Ontology.current(c).body, c.execute("""WITH RECURSIVE t AS (SELECT *, 0 AS depth FROM taxonomy_terms WHERE parent IS NULL UNION ALL
                    SELECT x.*, t.depth+1 FROM taxonomy_terms x JOIN t ON x.parent=t.id) SELECT id,label,parent,aliases FROM t ORDER BY depth""").fetchall()
    except psycopg.OperationalError:
        pass
    return None, []


def prepare():
    dsn = os.getenv("CGS_EVAL_DSN", "")
    if not dsn or not conninfo_to_dict(dsn).get("dbname", "").endswith("_eval"):
        sys.exit("Set CGS_EVAL_DSN to a separate database whose name ends in _eval. It is emptied on every run.")
    (body, terms), saved = live(), []
    try:
        with db.connect() as c:
            if c.execute("SELECT to_regclass('model_settings') t").fetchone()["t"]:
                saved = c.execute("SELECT * FROM model_settings").fetchall()
    except psycopg.OperationalError:
        print("The main database cannot be reached, so the CGS_<ROLE>_URL variables are used for the models.")
    settings.DSN = dsn
    with db.connect() as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    db.init()
    with db.connect() as c:
        if body:
            c.execute("UPDATE ontology_versions SET body=%s", (Jsonb(body),))
            c.execute("DELETE FROM taxonomy_terms")
            for t in terms:
                c.execute("INSERT INTO taxonomy_terms(id,label,parent,aliases) VALUES(%s,%s,%s,%s)", (t["id"], t["label"], t["parent"], Jsonb(t["aliases"])))
        for r in saved:
            c.execute(f"INSERT INTO model_settings({','.join(r)}) VALUES({','.join(['%s'] * len(r))})", list(r.values()))
    if models.missing():
        sys.exit(f"Set these models in Settings first: {', '.join(models.missing())}")


def run_batch(lab):
    files = sorted(p for p in lab.folder.iterdir() if p.suffix.lower() in TYPES)
    hold = settings.DATA / "evaluation" / uuid.uuid4().hex
    hold.mkdir(parents=True)
    try:
        with db.connect() as c:
            b = c.execute("INSERT INTO batches(name,nf_type,as_of,uploaded_by,learned) VALUES('Evaluation',%s,%s,'evaluate',true) RETURNING id",
                          (lab.d.get("nf_type"), lab.d.get("as_of") or dt.date.today())).fetchone()["id"]
            for i, f in enumerate(files):                     # copies: the pipeline deletes what it has read
                shutil.copy(f, hold / str(i))
                c.execute("INSERT INTO documents(batch_id,filename,sha256,quarantine_path) VALUES(%s,%s,%s,%s)", (b, f.name, hashlib.sha256(f.read_bytes()).hexdigest(), str(hold / str(i))))
        t = time.time()
        pipeline.run_next()
        took = time.time() - t
    finally:
        shutil.rmtree(hold, ignore_errors=True)
    with db.connect() as c:
        r = c.execute("SELECT status,error,stats FROM batches WHERE id=%s", (b,)).fetchone()
        bad = c.execute("SELECT filename,note FROM documents WHERE batch_id=%s AND status='failed'", (b,)).fetchall()
    if r["status"] != "done":
        sys.exit(f"The batch stopped: {r['error']}")
    return len(files), took, r["stats"], bad


def score(lab):
    """Compare every stored claim with the labels of the file it came from."""
    with db.connect() as c:
        rows = c.execute("""SELECT DISTINCT c.id,c.status,c.reason,c.method,s.name subject,c.predicate,COALESCE(o.name,c.value_text) v,d.filename f,
            (SELECT quote FROM evidence WHERE claim_id=c.id ORDER BY section_id LIMIT 1) quote
            FROM claims c JOIN entities s ON s.id=c.subject_id LEFT JOIN entities o ON o.id=c.object_id JOIN evidence e ON e.claim_id=c.id
            JOIN sections x ON x.id=e.section_id JOIN documents d ON d.id=x.document_id WHERE c.status<>'rejected' ORDER BY c.id""").fetchall()
    out = {k: [] for k in ("right", "wrong", "review_right", "review_wrong", "unlabelled", "missed", "trapped")}
    seen, verdict, everything = {f: set() for f in lab.facts}, {}, set().union(*lab.facts.values()) if lab.facts else set()
    for r in rows:
        k, live = lab.key(r["subject"], r["predicate"], r["v"]), r["status"] == "accepted"
        text = f"{r['subject']} | {r['predicate']} | {r['v']}"
        item = {"fact": text, "file": r["f"], "quote": r["quote"], "reason": r["reason"]}
        if k in lab.traps:
            if live and r["id"] not in verdict:          # count it once, however many files mention it
                out["trapped"].append(item)
            verdict[r["id"]] = False
            continue
        if r["f"] not in lab.facts:
            verdict.setdefault(r["id"], k in everything or None)
            continue
        if k in lab.facts[r["f"]]:
            seen[r["f"]].add(k)
            verdict[r["id"]] = True
            out["right" if live else "review_right"].append(item)
        elif lab.rules.get(r["predicate"], {}).get("single") and any(x[:2] == k[:2] for x in lab.facts[r["f"]]):
            verdict[r["id"]] = False                          # the label gives another value, so this one is wrong
            out["wrong" if live else "review_wrong"].append(item)
        else:
            verdict.setdefault(r["id"], None)
            out["unlabelled"].append({**item, "published": live})
    for f, want in lab.facts.items():
        out["missed"] += [{"fact": " | ".join(map(str, k)), "file": f} for k in sorted(want - seen[f], key=str)]
    return out, verdict


def simulate_review(lab, verdict):
    with db.connect() as c:
        db.lock(c)
        onto = Ontology.current(c)
        c.execute("UPDATE review_items SET status='closed' WHERE status='open'")
        for i, ok in verdict.items():
            c.execute("UPDATE claims SET status=CASE WHEN %s THEN 'accepted' ELSE 'rejected' END WHERE id=%s AND (%s OR status='pending')",
                      (ok is not False, i, ok is False))
        for main, others in (lab.d.get("names") or {}).items():
            for other in others:
                a, b = (c.execute("SELECT id FROM entities WHERE norm=%s", (norm(x),)).fetchone() for x in (main, other))
                if a and b:
                    facts.merge(c, onto, a["id"], b["id"], None)
        facts.publish(c, onto, "evaluate")


def flat_answer(a):
    if a.get("result"):
        return "; ".join(f"{r['group']} {r['value']}" for r in a["result"]["rows"])
    if a.get("facts"):
        return "; ".join(f"{f['subject']} {f['predicate']} {f['value_num'] if f['value_num'] is not None else f['value']}" for f in a["facts"])
    return a.get("text", "")


def contains(answer, want):
    import re
    tidy = lambda s: re.sub(r"(?<=\d)\.0+(?!\d)", "", re.sub(r"(?<=\d),(?=\d)", "", str(s))).casefold()
    return re.search(rf"(?<![\w.]){re.escape(tidy(want))}(?![\w]|\.\d)", tidy(answer)) is not None


def ask_all(lab):
    out = []
    for q in lab.d.get("questions") or []:
        t = time.time()
        try:
            with db.connect() as c:
                a = semantic.answer(c, q["ask"])
            text, files = flat_answer(a), {s["file"] for s in a["sources"]}
            ok = not files if q.get("no_answer") else bool(files) and all(contains(text, w) for w in q.get("expect", [])) and (not q.get("source") or q["source"] in files)
        except Exception as e:                                # one failed question must not hide the rest
            a, text, ok = {"route": "error"}, f"{type(e).__name__}: {e}", False
        out.append({"ask": q["ask"], "ok": ok, "route": a["route"], "answer": text[:400], "seconds": round(time.time() - t, 1)})
    return out


def percent(a, b):
    return round(100 * a / b, 1) if b else None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("labels")
    p.add_argument("--compare", help="an earlier .json report, to see what changed")
    p.add_argument("--min-correct", type=float, default=0, help="fail if fewer published facts than this percentage are correct")
    a = p.parse_args(argv)
    lab = Labels(a.labels)
    before = json.loads(Path(a.compare).read_text()) if a.compare else None
    prepare()
    print("Processing the documents. This takes as long as a normal batch.", flush=True)
    n, took, stats, bad = run_batch(lab)
    res, verdict = score(lab)
    simulate_review(lab, verdict)
    qs = ask_all(lab)
    c = {k: len(v) for k, v in res.items()}
    total = sum(map(len, lab.facts.values()))
    with_models = {r: models.get(r).name for r in models.ROLES if models.get(r)}
    sums = {"Published facts that are correct": percent(c["right"], c["right"] + c["wrong"] + c["trapped"]),
            "Labelled facts found": percent(total - c["missed"], total),
            "Questions answered correctly": percent(sum(q["ok"] for q in qs), len(qs))}
    report = {"at": dt.datetime.now().isoformat(timespec="seconds"), "labels": Path(a.labels).name, "models": with_models, "documents": n, "minutes": round(took / 60, 1),
              "scores": sums, "counts": {**c, "labelled": total}, "stats": stats, "questions": qs, "details": res}
    num = lambda v: "not measured" if v is None else f"{v}%"
    L = ["# CGS accuracy report", "", f"{report['at']}, {n} documents in {report['minutes']} minutes.", "", "Models: " + ", ".join(f"{r} {m}" for r, m in with_models.items()), "",
         "| Score | Now |" + (" Before |" if before else ""), "|---|---|" + ("---|" if before else "")]
    L += [f"| {k} | {num(v)} |" + (f" {num(before['scores'].get(k))} |" if before else "") for k, v in sums.items()]
    L += ["", f"- Published without review: {c['right']} correct, {c['wrong'] + c['trapped']} wrong", f"- Sent to review: {c['review_right']} correct, {c['review_wrong']} wrong",
          f"- Missed: {c['missed']} of {total}", f"- Not in your labels: {c['unlabelled']}. These are not scored; add the true ones to your labels."]
    L += [f"- Could not read {b['filename']}: {b['note']}" for b in bad]
    def part(title, rows, extra=lambda r: ""):
        if rows:
            L.extend(["", f"## {title}", ""] + [f"- `{r['fact']}` in {r['file']}{extra(r)}" for r in rows])
    quote = lambda r: f". Quote: \"{(r.get('quote') or '')[:160]}\""
    part("Wrong, and published without review", res["trapped"] + res["wrong"], quote)
    part("Wrong, but caught for review", res["review_wrong"], quote)
    part("Missed", res["missed"])
    part("Not in your labels", res["unlabelled"], quote)
    if qs:
        L += ["", "## Questions", "", "| Question | Result | Route | Seconds | Answer |", "|---|---|---|---|---|"] + [f"| {q['ask']} | {'Correct' if q['ok'] else '**Wrong**'} | {q['route']} | {q['seconds']} | {q['answer'].replace('|', '/').replace(chr(10), ' ')} |" for q in qs]
    out = settings.DATA / "evaluation"
    stem = out / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{Path(a.labels).stem}"
    stem.with_suffix(".md").write_text("\n".join(L) + "\n")
    stem.with_suffix(".json").write_text(json.dumps(report, indent=1, default=str))
    print("\n".join(L[4:4 + 12 + len(bad)]))
    print(f"\nFull report: {stem}.md")
    ok = (sums["Published facts that are correct"] or 0) >= a.min_correct
    return report, 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main()[1])
