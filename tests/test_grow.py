"""People adding to the taxonomy and ontology, and reading tables again."""
import pytest

from cgs import db, facts, grow, pipeline
from cgs.ontology import Ontology
from tests.common import ANY, L1, L2, current, items, say, send
from tests.test_improvements import sheet

SOFT = [["Vendor", "Product Name", "Version", "Remarks"], ["Cisco", "CIMC", "4.3", "Hardware management"], ["Red Hat", "OpenStack", "16.2", "Cloud"], ["Cisco", "ESC", "6.0", "VNFM"]]


def post(client, path, body, who=L1):
    return client.post("/api" + path, headers=who, json=body)


def names(client):
    return {(e["class"], e["name"]) for e in client.get("/api/entities", headers=ANY).json()}


def tax(client, label):
    return next((t for t in client.get("/api/taxonomy", headers=ANY).json() if t["label"] == label), None)


def approve_set(client):
    i = items(client, "ontology_set")[-1]
    if i["level"] == "L1":
        assert say(client, i, L1).status_code == 200
    return say(client, i, L2)


def test_terms(client):
    # an unknown circle is in use and has an open question; adding the term settles it
    send(client, [("ahm.xlsx", sheet([["Node", "Type", "Vendor", "Circle", "OAM IP", "SW Version", "Rack"], ["PCRF-AHM-01", "PCRF", "Oracle", "AHM", "192.0.2.77", "15.0", "R1"]]))], "AHM")
    for i in items(client, "mapping"):
        say(client, i)
    assert [i["payload"]["name"] for i in items(client, "new_term")] == ["AHM"]
    r = post(client, "/taxonomy", {"parent": "circle", "terms": "Ahmedabad | AHM, Amdavad\nPune"})
    assert r.status_code == 201 and r.json() == {"applied": True, "added": 4}
    assert items(client, "new_term") == [] and ("located_in", "Ahmedabad") in current(client, "PCRF-AHM-01")[1]
    # more names for a term that exists; a name cannot mean two things
    assert post(client, "/taxonomy", {"parent": "circle", "terms": "Pune | PUN"}).json()["added"] == 1
    r = post(client, "/taxonomy", {"parent": "circle", "terms": "Nagpur | PUN"})
    assert r.status_code == 409 and "Pune" in r.json()["detail"] and not tax(client, "Nagpur")
    assert post(client, "/taxonomy", {"parent": "circle", "terms": "Pune"}).status_code == 409
    assert post(client, "/taxonomy", {"parent": "nope", "terms": "X1"}).status_code == 409 and post(client, "/taxonomy", {"parent": "epc", "terms": "  "}).status_code == 409
    # anyone can propose, an L1 approver decides
    r = post(client, "/taxonomy", {"parent": "epc", "terms": "ePDG | Evolved Packet Data Gateway"}, ANY)
    assert r.json()["applied"] is False and not tax(client, "ePDG")
    assert post(client, "/taxonomy", {"parent": "epc", "terms": "ePDG | Evolved Packet Data Gateway"}, ANY).status_code == 409
    i = items(client, "taxonomy")[0]
    assert i["parent"] == "EPC" and say(client, i, ANY).status_code == 409 and say(client, i, L1).status_code == 200
    assert tax(client, "ePDG")["parent"] == "epc" and tax(client, "ePDG")["aliases"] == ["Evolved Packet Data Gateway"]
    # a new top-level group and something inside it
    assert post(client, "/taxonomy", {"parent": None, "terms": "Platform"}).status_code == 201
    assert post(client, "/taxonomy", {"parent": "platform", "terms": "OpenStack"}).status_code == 201


def test_ontology_additions_need_two_people(client):
    v = client.get("/api/ontology", headers=ANY).json()["version"]
    one = {"action": "new", "kind": "class", "name": "Alarm", "definition": "A named alarm raised by a node"}
    r = post(client, "/ontology", {"change": one}, ANY)
    assert r.status_code == 201 and r.json()["level"] == "L1"
    i = items(client, "ontology_set")[0]
    assert say(client, i, L2).status_code == 409 and say(client, i, L1).status_code == 200
    assert "Alarm" not in client.get("/api/ontology", headers=ANY).json()["classes"]
    assert say(client, i, L1).status_code == 409 and say(client, i, L2).status_code == 200
    # an L1 proposer has used their vote, so it goes to L2
    rel = {"action": "new", "kind": "relation", "name": "raises", "definition": "Alarm a node can raise", "domain": "NetworkFunction", "range": "Alarm", "single": False}
    assert post(client, "/ontology", {"change": rel}).json()["level"] == "L2"
    i = items(client, "ontology_set")[0]
    assert say(client, i, L1).status_code == 409 and say(client, i, L2).status_code == 200
    att = {"action": "new", "kind": "attribute", "name": "peak_tps", "definition": "Peak transactions per second", "domain": "NetworkFunction", "value_type": "number", "unit": "TPS", "single": True, "over_time": True}
    post(client, "/ontology", {"change": att}); assert approve_set(client).status_code == 200
    post(client, "/ontology", {"change": {"action": "alias", "kind": "class", "alias_of": "Alarm", "candidate": "Fault"}}); assert approve_set(client).status_code == 200
    o = client.get("/api/ontology", headers=ANY).json()
    assert o["version"] == v + 4 and o["classes"]["Alarm"]["synonyms"] == ["Fault"] and o["relations"]["raises"]["range"] == "Alarm"
    assert o["attributes"]["peak_tps"] == {"description": att["definition"], "domain": "NetworkFunction", "type": "number", "unit": "TPS", "single": True, "over_time": True}


@pytest.mark.parametrize("change,word", [
    ({"kind": "class", "name": "bad name", "definition": "x"}, "must look like"), ({"kind": "class", "name": "Vendor", "definition": "x"}, "already exists"),
    ({"kind": "class", "name": "Widget", "definition": ""}, "needs a meaning"), ({"kind": "class", "name": "Widget", "definition": "x", "parent": "Nope"}, "parent"),
    ({"kind": "relation", "name": "goes_to", "definition": "x", "domain": "Vendor", "range": "Nope"}, "points to"), ({"kind": "attribute", "name": "size_mb", "definition": "x", "domain": "Nope"}, "belongs to")])
def test_bad_additions(client, change, word):
    r = post(client, "/ontology", {"change": {"action": "new", **change}})
    assert r.status_code == 409 and word in r.json()["detail"]


def test_bad_files(client):
    for text in ("a: [", "- x", "classes: [x]", "other: {a: {}}", "classes: {Aa1: x}"):
        assert post(client, "/ontology", {"yaml": text}).status_code == 409, text
    assert post(client, "/ontology", {"pack": "../users"}).status_code == 409


def test_wrong_layout_is_read_again_after_the_ontology_grows(client):
    b = send(client, [("lld.xlsx", sheet(SOFT, "Project info"))], "LLD")
    m = items(client, "mapping")[0]
    assert m["mapping"]["entity_class"] == "NetworkFunction" and m["old_ontology"] is False
    assert post(client, f"/batches/{b['id']}/again", {}).status_code == 409                 # nothing has changed yet
    assert say(client, m, accept=False).status_code == 200                                # discarded by mistake
    assert client.get("/api/packs", headers=ANY).json() == ["lld"]
    r = post(client, "/ontology", {"pack": "lld"}).json()
    assert r["added"] == 21 and approve_set(client).status_code == 200
    assert "already" in post(client, "/ontology", {"pack": "lld"}).json()["detail"]
    fp = m["payload"]["fingerprint"]
    assert post(client, f"/layouts/{fp}/again", {}, ANY).status_code == 403
    assert post(client, f"/layouts/{fp}/again", {}).json() == {"removed": 3, "batches": 1}
    with db.connect() as c:                                                                 # the wrong nodes are gone, not just hidden
        assert not c.execute("SELECT 1 FROM entities WHERE class='NetworkFunction' AND name IN('CIMC','ESC','OpenStack')").fetchone()
    assert pipeline.run_next()
    m = items(client, "mapping")[0]
    assert m["mapping"]["entity_class"] == "SoftwareProduct" and m["count"] == 9
    assert say(client, m).status_code == 200
    f, got = current(client, "ESC")
    assert f["class"] == "SoftwareProduct" and got == {("made_by", "Cisco"), ("product_version", "6.0"), ("purpose", "VNFM")}


def test_undo_an_approved_layout(client):
    head = ["Node", "Vendor", "SW Version"]
    send(client, [("one.xlsx", sheet([["Node", "SW Version"], ["PCRF-UND-01", "1.0"]]))], "Old", "2026-11-01")
    say(client, items(client, "mapping")[0])
    send(client, [("two.xlsx", sheet([head, ["PCRF-UND-01", "Oracle", "2.0"], ["PCRF-UND-02", "Oracle", "2.0"]])), ("n.txt", b"PCRF-UND-01 is supplied by Oracle.")], "New", "2026-11-20")
    m = items(client, "mapping")[0]
    say(client, m)
    assert ("software_version", "2.0") in current(client, "PCRF-UND-01")[1]
    assert post(client, f"/layouts/{m['payload']['fingerprint']}/again", {}).status_code == 200
    got = current(client, "PCRF-UND-01")[1]
    assert got == {("software_version", "1.0"), ("supplied_by", "Oracle")}                   # old value is current again; the fact in the text file stays
    assert ("NetworkFunction", "PCRF-UND-02") not in names(client)
    assert pipeline.run_next() and say(client, items(client, "mapping")[0]).status_code == 200
    f, got = current(client, "PCRF-UND-01")
    assert ("software_version", "2.0") in got and [h["value"] for h in f["history"]] == ["1.0"]


def test_config_lists_follow_their_main_node(client):
    y = b"node:\n  name: PCRF-CFG-01\n  realm: r.example.net\ndiameter_peers:\n  - {host: DRA-CFG-01, ip: 192.0.2.91}\n"
    send(client, [("c.yaml", y)], "Config")
    for i in items(client, "mapping"):
        say(client, i)
    assert ("connects_to", "DRA-CFG-01") in current(client, "PCRF-CFG-01")[1]
    root = next(l for l in client.get("/api/layouts", headers=ANY).json() if l["source"] == "c.yaml, root")
    assert post(client, f"/layouts/{root['fingerprint']}/again", {}).status_code == 200
    assert ("NetworkFunction", "PCRF-CFG-01") not in names(client)
    assert pipeline.run_next()
    for i in items(client, "mapping"):
        assert say(client, i).status_code == 200
    assert ("connects_to", "DRA-CFG-01") in current(client, "PCRF-CFG-01")[1]


def test_conflict_is_settled_when_one_side_is_withdrawn(client):
    send(client, [("a.xlsx", sheet([["Node", "OAM IP"], ["PCRF-WDR-01", "192.0.2.201"]]))], "A")
    say(client, items(client, "mapping")[0])
    send(client, [("b.xlsx", sheet([["Node name", "OAM IP"], ["PCRF-WDR-01", "192.0.2.202"]]))], "B")
    m = items(client, "mapping")[0]
    say(client, m)
    assert len(items(client, "conflict")) == 1
    assert post(client, f"/layouts/{m['payload']['fingerprint']}/again", {}).status_code == 200
    assert items(client, "conflict") == [] and ("management_ip", "192.0.2.201") in current(client, "PCRF-WDR-01")[1]
    assert pipeline.run_next() and say(client, items(client, "mapping")[0], accept=False).status_code == 200


def test_batch_text_is_read_again_and_not_while_busy(client):
    b = next(b for b in client.get("/api/batches", headers=ANY).json() if b["name"] == "New")
    post(client, "/ontology", {"change": {"action": "new", "kind": "class", "name": "Licence", "definition": "A software licence"}}); approve_set(client)
    b = next(x for x in client.get("/api/batches", headers=ANY).json() if x["id"] == b["id"])
    assert b["outdated"] is True
    with db.connect() as c:
        c.execute("UPDATE batches SET status='running', heartbeat=now() WHERE id=(SELECT max(id) FROM batches)")
    assert post(client, f"/batches/{b['id']}/again", {}).status_code == 409
    with db.connect() as c:
        c.execute("UPDATE batches SET status='done' WHERE status='running'")
    assert post(client, f"/batches/{b['id']}/again", {}, ANY).status_code == 403
    assert post(client, f"/batches/{b['id']}/again", {}).json() == {"sections": 1, "layouts": 0}
    before = current(client, "PCRF-UND-01")[1]
    assert pipeline.run_next() and current(client, "PCRF-UND-01")[1] == before
    assert next(x for x in client.get("/api/batches", headers=ANY).json() if x["id"] == b["id"])["outdated"] is False


def test_download_can_be_uploaded_again(client):
    text = client.get("/api/ontology.yaml", headers=ANY).text
    assert "already" in post(client, "/ontology", {"yaml": text}).json()["detail"]
    with db.connect() as c:
        onto = Ontology.current(c)
    changes, skipped = grow.from_yaml(onto, "classes:\n  Child: {parent: Parent1, description: c}\n  Parent1: {description: p}\n  Vendor: {description: x}\n")
    assert [c["name"] for c in changes] == ["Parent1", "Child"] and skipped == ["Vendor"]
