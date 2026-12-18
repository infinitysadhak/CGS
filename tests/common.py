from cgs import pipeline

L1, L2, ANY = ({"X-CGS-User": u, "X-Requested-With": "cgs"} for u in ("l1.approver", "l2.approver", "engineer"))


def send(client, files, name="First", date="2026-11-30"):
    r = client.post("/api/batches", headers=ANY, data={"name": name, "nf_type": "PCRF", "as_of": date}, files=[("files", (n, d)) for n, d in files])
    assert r.status_code == 201, r.text
    assert pipeline.run_next()
    b = client.get("/api/batches", headers=ANY).json()[0]
    assert b["status"] == "done", b["error"]
    return b


def items(client, kind=None):
    return [i for i in client.get("/api/review", headers=ANY).json() if kind in (None, i["kind"])]


def say(client, item, who=L1, accept=True, **k):
    return client.post(f"/api/review/{item['id']}", headers=who, json={"accept": accept, **k})


def current(client, name):
    e = next(e for e in client.get("/api/entities", headers=ANY).json() if e["name"] == name)
    f = client.get(f"/api/entities/{e['id']}", headers=ANY).json()
    return f, {(c["predicate"], c["value"]) for c in f["facts"] if c["subject"] == name}
