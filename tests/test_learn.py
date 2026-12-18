"""CGS drafting the taxonomy and ontology from the documents."""
import pytest

from cgs import db, learn, pipeline
from tests.common import ANY, L1, L2, current, items, say, send
from tests.test_grow import names, post, tax
from tests.test_improvements import sheet

FABRIC = [["Switch Name", "Switch Model", "Vendor", "Role"], ["SWI-AHM-01", "7050X", "Arista", "Leaf"], ["SWI-AHM-02", "7050X", "AristaNetworks", "Leaf"], ["SWI-AHM-03", "7280R", "Arista", "Spine"], ["SWI-AHM-04", "7280R", "Arista", "Spine"],
          ["SWI-AHM-05", "7280R", "Orcl", "Border"], ["SWI-AHM-06", "7280R", "Arista", "Loop-A"], ["SWI-AHM-07", "7280R", "Arista", "Loop-B"], ["SWI-AHM-08", "7280R", "NX-OS", "Leaf"]]
TEXT = b"The Evolved Packet Data Gateway (ePDG) connects untrusted Wi-Fi. Contact 10.1.2.3 on PCRF-MUM-01."


def batch(client, bid):
    return next(b for b in client.get("/api/batches", headers=ANY).json() if b["id"] == bid)


def upload(client, files, name, **k):
    r = client.post("/api/batches", headers=ANY, data={"name": name, "nf_type": "ePDG", "as_of": "2026-12-01", **k}, files=[("files", f) for f in files])
    assert r.status_code == 201
    assert pipeline.run_next()
    return batch(client, r.json()["id"])


def test_drafts_then_reads(client):
    with db.connect() as c:                                   # other test files may already have added this one
        c.execute("DELETE FROM taxonomy_terms WHERE label='ePDG'")
    version = client.get("/api/ontology", headers=ANY).json()["version"]
    b = upload(client, [("fabric.xlsx", sheet(FABRIC, "Fabric")), ("about.txt", TEXT)], "Fabric LLD")
    # nothing is read or added before a person agrees
    assert b["status"] == "waiting" and b["published"] == 0 and not tax(client, "Arista") and not pipeline.run_next()
    t, o = items(client, "learned_terms")[0], items(client, "ontology_set")[0]
    got = {(x["label"], x["under"], bool(x["alias_of"])) for x in t["payload"]["terms"]}
    # one-item groups, loops and ignored terms are dropped; single devices were never offered
    assert got == {("Arista", "Vendor", False), ("Orcl", "Oracle", True), ("ePDG", "EPC", False), ("Switch role", "", False), ("Leaf", "Switch role", False), ("Spine", "Switch role", False)}
    by = {x["label"]: x for x in t["payload"]["terms"]}
    assert by["ePDG"]["aliases"] == ["Evolved Packet Data Gateway"] and by["Arista"]["aliases"] == ["AristaNetworks"] and "fabric.xlsx" in by["Arista"]["quote"]
    # names are tidied, clashes and broken references dropped, and the second opinion is used
    assert [c["name"] for c in o["payload"]["changes"]] == ["NetworkSwitch", "RackUnit", "switch_made_by", "switch_model", "rack_height"]
    # untick some: they go, and so does what depended on them
    order = [x["label"] for x in t["payload"]["terms"]]
    assert say(client, t, ANY).status_code == 409
    assert say(client, t, L1, skip=[order.index("Spine")]).status_code == 200
    assert tax(client, "Leaf")["parent"] == "switchrole" and tax(client, "ePDG")["parent"] == "epc" and "Orcl" in tax(client, "Oracle")["aliases"] and not tax(client, "Spine")
    assert batch(client, b["id"])["status"] == "waiting"
    assert say(client, o, L1, skip=[1]).status_code == 200
    o = items(client, "ontology_set")[0]
    assert o["level"] == "L2" and [c["name"] for c in o["payload"]["changes"]] == ["NetworkSwitch", "switch_made_by", "switch_model"]
    assert say(client, o, L2).status_code == 200
    assert client.get("/api/ontology", headers=ANY).json()["version"] == version + 1
    # now it is read, with the right class the first time
    assert batch(client, b["id"])["status"] == "queued" and pipeline.run_next() and batch(client, b["id"])["status"] == "done"
    m = items(client, "mapping")[0]
    assert m["mapping"]["entity_class"] == "NetworkSwitch" and say(client, m).status_code == 200
    assert current(client, "SWI-AHM-02")[1] == {("switch_model", "7050X"), ("switch_made_by", "Arista")}      # AristaNetworks resolved to Arista
    for i in items(client):
        say(client, i, L1, accept=False)
    # what was declined is not suggested again
    assert post(client, f"/batches/{b['id']}/learn", {}, ANY).status_code == 200 and pipeline.run_next()
    assert batch(client, b["id"])["status"] == "done" and items(client, "learned_terms") == []
    assert ("NetworkSwitch", "SWI-AHM-01") in names(client)


def test_read_now_and_approve_later(client):
    with db.connect() as c:
        c.execute("DELETE FROM taxonomy_terms WHERE label='ePDG'")
    b = upload(client, [("later.txt", b"An Evolved Packet Data Gateway (ePDG) is used here too.")], "Later")
    assert b["status"] == "waiting" and post(client, f"/batches/{b['id']}/skip", {}, ANY).status_code == 200
    assert pipeline.run_next() and batch(client, b["id"])["status"] == "done"
    assert post(client, f"/batches/{b['id']}/skip", {}, ANY).status_code == 409
    assert say(client, items(client, "learned_terms")[0]).status_code == 200 and tax(client, "ePDG")
    assert batch(client, b["id"])["status"] == "queued" and pipeline.run_next() and batch(client, b["id"])["status"] == "done"


def test_reject_all_and_switch_off(client):
    with db.connect() as c:
        c.execute("DELETE FROM taxonomy_terms WHERE label='ePDG'")
    b = upload(client, [("r.txt", b"The Evolved Packet Data Gateway (ePDG) once more.")], "Reject")
    assert say(client, items(client, "learned_terms")[0], accept=False).status_code == 200 and not tax(client, "ePDG")
    assert pipeline.run_next() and batch(client, b["id"])["status"] == "done"
    with db.connect() as c:
        c.execute("DELETE FROM declined")
    assert upload(client, [("off.txt", b"The Evolved Packet Data Gateway (ePDG), not learned.")], "Off", learn_first="false")["status"] == "done"


def test_tables_that_fit_nothing_are_not_asked_about(client):
    b = upload(client, [("rev.xlsx", sheet([["Switch Name", "Author", "Comment"], ["V1", "A B", "First"], ["V2", "A B", "Second"]], "Revision"))], "Rev")
    while b["status"] == "waiting":
        for i in items(client):
            say(client, i, L1, accept=False)
        pipeline.run_next(); b = batch(client, b["id"])
    l = next(l for l in client.get("/api/layouts", headers=ANY).json() if l["source"].startswith("rev.xlsx"))
    assert l["status"] == "unused" and not items(client, "mapping")
    assert post(client, f"/layouts/{l['fingerprint']}/again", {}).status_code == 200 and pipeline.run_next()


@pytest.mark.parametrize("text,short,full", [("uses the Evolved Packet Data Gateway", "ePDG", "Evolved Packet Data Gateway"), ("the Policy and Charging Rules Function", "PCRF", "Policy and Charging Rules Function"), ("of some thing", "ABC", None)])
def test_abbreviations(text, short, full):
    assert learn.long_form(text, short) == full


def test_what_counts_as_vocabulary():
    assert all(map(learn.is_instance, ("PCRF-MUM-01", "10.1.2.3", "4.3(2.230)", "VLAN 1204", "fd00::1", "16.2")))
    assert not any(map(learn.is_instance, ("ePDG", "Red Hat", "5GC", "Gx", "VPC-DI", "S6b", "Navi Mumbai")))
    t = lambda k, n: learn.tidy({"kind": k, "name": n, "value_type": "text", "unit": ""})["name"]
    assert (t("class", "software product"), t("class", "VNFManager"), t("attribute", "ProductVersion"), t("relation", "made by")) == ("SoftwareProduct", "VNFManager", "product_version", "made_by")
