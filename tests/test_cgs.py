import os
from pathlib import Path

import pytest

from cgs import db, facts, llm, mask, parse, pipeline
from tests.common import ANY, L1, L2, current, items, say, send


def test_whole_flow(client, files):
    b = send(client, [(f.name, f.read_bytes()) for f in files])
    assert {f["status"] for f in b["files"]} == {"parsed"}
    assert sum(f["masked"] for f in b["files"]) == 5
    assert b["stats"]["facts_dropped"] == 1                       # the invented fact
    assert not list(Path("/tmp/cgs-test-data/quarantine").iterdir())
    with db.connect() as c:                                       # no credential survives anywhere
        for t in ("sections", "source_tables", "evidence", "claims", "mappings", "review_items"):
            for r in c.execute(f"SELECT t::text x FROM {t} t"):
                assert not any(p in r["x"] for p in ("Dem0Pass", "S3cretDemo", "demoCommunity1", "peerDemo"))

    # permissions
    m = items(client, "mapping")
    assert len(m) == 4
    assert say(client, m[0], ANY).status_code == 409
    for i in m:
        assert say(client, i).status_code == 200
    # the same node under two names, found by its management IP
    same = items(client, "same_entity")
    assert [set(i["payload"]["names"]) for i in same] == [{"PCRF-MUM-01", "Mumbai PCRF A"}]
    assert say(client, same[0]).status_code == 200
    f, facts_ = current(client, "PCRF-MUM-01")
    assert f["aliases"] == ["Mumbai PCRF A"] and ("hosted_at", "Navi Mumbai DC1") in facts_
    assert ("connects_to", "PGW-MUM-01") in facts_ and ("supports", "Quota Management") in facts_
    # Chennai is not in the taxonomy
    t = items(client, "new_term")
    assert [i["payload"]["name"] for i in t] == ["Chennai"]
    assert say(client, t[0]).status_code == 200
    # LLD says 15.1 and inventory says 15.0 on the same date
    c = items(client, "conflict")
    assert len(c) == 1 and {x["value"] for x in c[0]["claims"]} == {"15.0", "15.1"}
    assert say(client, c[0]).status_code == 409                   # must choose
    pick = next(x["id"] for x in c[0]["claims"] if x["value"] == "15.1")
    assert say(client, c[0], pick=pick).status_code == 200
    _, d = current(client, "PCRF-DEL-01")
    assert ("software_version", "15.1") in d and ("software_version", "15.0") not in d
    # a planned feature is not a fact until somebody says so
    p = items(client, "facts")
    assert len(p) == 1 and p[0]["claims"][0]["value"] == "Sponsored Data"
    assert ("supports", "Sponsored Data") not in d
    assert say(client, p[0], accept=False).status_code == 200
    # ontology change needs two different people
    o = items(client, "ontology")
    assert len(o) == 1 and say(client, o[0], L2).status_code == 409
    assert say(client, o[0], L1).status_code == 200 and say(client, o[0], L1).status_code == 409
    assert say(client, o[0], L2).status_code == 200
    onto = client.get("/api/ontology", headers=ANY).json()
    assert onto["version"] == 2 and "GeoRedundantPair" in onto["classes"]
    assert pipeline.run_next()                                    # re-reads affected sections
    assert items(client) == []


def test_semantic_layer(client):
    r = client.get("/api/metrics/capacity_utilisation?by=located_in", headers=ANY).json()
    assert {x["group"]: x["value"] for x in r["rows"]} == {"Mumbai": 70.0, "Delhi": 60.0}
    assert r["missing"] == ["PCRF-CHN-01"] and r["sources"]       # no peak value, so it is reported, not counted
    ask = lambda q: client.post("/api/ask", headers=ANY, json={"question": q}).json()
    assert ask("What is the utilisation in MUM circle ?")["result"]["rows"][0]["value"] == 70.0
    assert {f["value"] for f in ask("What does PCRF-MUM-01 connect to?")["facts"]} == {"DRA-MUM-01", "PGW-MUM-01"}
    a = ask("How long does a rollback take?")
    assert "45" in a["text"] and len(a["sources"]) == 1 and a["sources"][0]["file"] == "PCRF_Upgrade_MOP.docx"
    assert ask("Who won the cricket match?")["sources"] == []
    assert client.get("/api/metrics/nope", headers=ANY).status_code == 404


def test_next_batches(client, files):
    by = {f.name: f.read_bytes() for f in files}
    b = send(client, [("again.docx", by["PCRF_HLD.docx"])], "Same file", "2026-12-01")
    assert b["files"][0]["status"] == "duplicate"
    # a known template needs no model call and no approval; a newer value closes the old one
    csv = b"Node,Type,Vendor,Circle,OAM IP,SW Version,Rack\nPCRF-MUM-01,PCRF,Oracle,Mumbai,192.0.2.14,15.2,R12\n"
    import openpyxl, io
    wb = openpyxl.Workbook(); [wb.active.append(l.split(",")) for l in csv.decode().splitlines()]; buf = io.BytesIO(); wb.save(buf)
    b = send(client, [("dec.xlsx", buf.getvalue())], "December", "2026-12-10")
    assert b["stats"]["templates_reused"] == 1 and "templates_learned" not in b["stats"] and b["questions"] == 0
    f, now = current(client, "PCRF-MUM-01")
    assert ("software_version", "15.2") in now and ("software_version", "15.0") not in now
    assert [h["value"] for h in f["history"] if h["predicate"] == "software_version"] == ["15.0"]
    # an older document must not overwrite the current value
    wb = openpyxl.Workbook(); [wb.active.append(l.replace("15.2", "14.9").split(",")) for l in csv.decode().splitlines()]; buf = io.BytesIO(); wb.save(buf)
    send(client, [("old.xlsx", buf.getvalue())], "Old", "2026-06-01")
    assert ("software_version", "15.2") in current(client, "PCRF-MUM-01")[1]
    # in a new version of a document only the changed section is read again
    import docx
    def doc(last):
        d = docx.Document()
        for h, t in (("One", "PCRF-MUM-02 supports Usage Monitoring."), ("Two", last)):
            d.add_heading(h, 1); d.add_paragraph(t)
        o = io.BytesIO(); d.save(o); return o.getvalue()
    send(client, [("notes.docx", doc("PCRF-MUM-02 connects to PGW-MUM-01."))], "v1", "2026-12-11")
    b = send(client, [("notes_v2.docx", doc("PCRF-MUM-02 connects to PGW-MUM-02.")), ("bad.pdf", b"junk")], "v2", "2026-12-12")
    assert {f["name"]: f["status"] for f in b["files"]} == {"notes_v2.docx": "parsed", "bad.pdf": "failed"}
    assert b["stats"]["sections_unchanged"] == 1 and b["stats"]["facts_read"] == 1
    f, _ = current(client, "PCRF-MUM-02")
    assert {s["file"] for x in f["facts"] if x["value"] == "Usage Monitoring" for s in x["sources"]} == {"notes.docx", "notes_v2.docx"}


def test_model_down_then_retry(client, monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    url = os.environ["CGS_EXTRACTOR_URL"]
    monkeypatch.setenv("CGS_EXTRACTOR_URL", "http://127.0.0.1:9/v1")
    client.post("/api/batches", headers=ANY, data={"name": "x", "as_of": "2026-12-12"}, files=[("files", ("n.txt", b"PCRF-MUM-02 connects to DRA-MUM-01."))])
    pipeline.run_next()
    b = client.get("/api/batches", headers=ANY).json()[0]
    assert b["status"] == "failed" and "failed 3 times" in b["error"]
    monkeypatch.setenv("CGS_EXTRACTOR_URL", url)
    assert client.post(f"/api/batches/{b['id']}/retry", headers=ANY).status_code == 200
    assert pipeline.run_next()
    assert ("connects_to", "DRA-MUM-01") in current(client, "PCRF-MUM-02")[1]


def test_access_rules(client):
    assert client.get("/api/batches").status_code == 401
    assert client.post("/api/ask", headers={"X-CGS-User": "a"}, json={"question": "x"}).status_code == 403
    assert client.post("/api/batches", headers=ANY, data={"name": "x", "as_of": "2026-01-01"}, files=[("files", ("a.exe", b"x"))]).status_code == 415


@pytest.mark.parametrize("raw,keep,gone", [
    ("password: Abc123!", "password", "Abc123!"), ("snmp-server community pub1ic RO", "RO", "pub1ic"), ("enable secret 5 $1$abc", "enable", "$1$abc"),
    ('"db_password": "a b c"', "db_password", "a b c"), ("http://u:p4ss@10.0.0.1/x", "10.0.0.1", "p4ss"), ("The password is Zed9x today", "today", "Zed9x")])
def test_masking(raw, keep, gone):
    t, n = mask.text(raw)
    assert n == 1 and keep in t and gone not in t


def test_masking_leaves_normal_text():
    for t in ("The password policy must change every 90 days.", "IP 10.1.2.3, realm epc.example.net", "Token bucket size 500"):
        assert mask.text(t) == (t, 0)
    assert mask.is_secret_name("peer.sharedSecret") and not mask.is_secret_name("keyspace") and not mask.is_secret_name("node.name")


def test_numbers():
    assert facts.number("1,200,000")[0] == 1200000 and facts.number("2.5 million sessions") == (2500000, "sessions") and facts.number("18 lakh")[0] == 1800000
    assert facts.number("NA")[0] is None and facts.number("300 TPS") == (300, "TPS")


def test_xml_and_json_configs():
    t = parse.parse("a.xml", b"<n><name>X</name><peer><host>A</host></peer><peer><host>B</host></peer></n>").tables
    assert [(x.path, len(x.rows)) for x in t] == [("root", 1), ("peer", 2)]
    with pytest.raises(parse.Unreadable):
        parse.parse("a.json", b"{nope")
