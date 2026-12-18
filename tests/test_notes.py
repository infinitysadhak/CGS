"""Comments on questions: kept, shown, and used as context by the models."""
import pytest

from cgs import db, llm, notes, pipeline
from tests.common import ANY, L1, current, items, say, send
from tests.test_grow import names, post
from tests.test_improvements import sheet
from tests.test_learn import FABRIC, batch, upload


@pytest.fixture
def prompts(monkeypatch):
    seen, real = [], llm._http.post
    monkeypatch.setattr(llm._http, "post", lambda u, **k: seen.append(k["json"]) or real(u, **k))
    return lambda name: [b["messages"][0]["content"] for b in seen if b.get("response_format", {}).get("json_schema", {}).get("name") == name]


def test_layout_is_mapped_again_with_the_comment(client, prompts):
    send(client, [("ch.xlsx", sheet([["Chassis", "Release"], ["CH-ONE", "4.1"], ["CH-TWO", "4.1"]]))], "Chassis")
    i = items(client, "mapping")[0]
    assert i["mapping"]["entity_class"] == "NetworkFunction" and i["comments"] == []
    # anyone may comment; it is shown, but only an approver makes CGS use it
    assert post(client, f"/review/{i['id']}/comment", {"text": "each row is a site, password: Dem0Pass!9"}, ANY).status_code == 200
    c = items(client, "mapping")[0]["comments"]
    assert c[0]["by_user"] == "engineer" and c[0]["used"] is False and "Dem0Pass" not in c[0]["text"]
    assert post(client, f"/review/{i['id']}/comment", {"text": "", "again": True}, ANY).status_code == 409
    assert post(client, f"/review/{i['id']}/comment", {"text": "", "again": True}).status_code == 200      # the approver adopts it
    assert items(client, "mapping") == [] and pipeline.run_next()
    assert "each row is a site" in prompts("template_mapping")[-1] and ("NetworkFunction", "CH-ONE") not in names(client)
    l = next(l for l in client.get("/api/layouts", headers=ANY).json() if l["source"].startswith("ch.xlsx"))
    assert l["mapping"]["entity_class"] == "Site"


def test_facts_are_read_again_with_the_comment(client, prompts):
    send(client, [("plan.txt", b"PCRF-NOT-01 supports Usage Monitoring if licensed. PCRF-NOT-01 is supplied by Oracle.")], "Plan")
    i = next(i for i in items(client, "facts") if i["claims"][0]["subject"] == "PCRF-NOT-01") if items(client, "facts") else None
    if i is None:                                            # the stand-in verifier accepted it, so make it doubtful
        with db.connect() as c:
            r = c.execute("UPDATE claims SET status='pending', release_id=NULL, reason='Test' WHERE predicate='supports' AND subject_id=(SELECT id FROM entities WHERE name='PCRF-NOT-01') RETURNING id, batch_id").fetchone()
            pipeline.ask_about_doubts(c, {"id": r["batch_id"]})
        i = next(i for i in items(client, "facts") if i["claims"][0]["subject"] == "PCRF-NOT-01")
    n = len(prompts("facts"))
    assert post(client, f"/review/{i['id']}/comment", {"text": "This is not a supported feature, it is only a plan.", "again": True}).status_code == 200
    assert pipeline.run_next() and len(prompts("facts")) > n
    assert "not a supported feature" in prompts("facts")[-1]        # found by the name of the node, which the comment does not mention
    assert current(client, "PCRF-NOT-01")[1] == {("supplied_by", "Oracle")} and not [x for x in items(client, "facts") if x["id"] == i["id"]]


def test_drafts_are_made_again_with_the_comment(client, prompts):
    with db.connect() as c:
        c.execute("DELETE FROM declined"); c.execute("DELETE FROM taxonomy_terms WHERE label IN('Arista','Orcl','Leaf','Spine')")
    b = upload(client, [("f2.xlsx", sheet([[*r[:3], r[3]] for r in FABRIC], "Fabric two"))], "Fabric two")
    t = items(client, "learned_terms")[0]
    assert post(client, f"/review/{t['id']}/comment", {"text": "NX-OS is a vendor name here", "again": True}).status_code == 200
    assert pipeline.run_next() and batch(client, b["id"])["status"] == "waiting"
    new = items(client, "learned_terms")[0]
    assert new["id"] != t["id"] and [x["label"] for x in new["payload"]["terms"]] == ["NX-OS"]
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM declined").fetchone()   # trying again is not a rejection
    for i in items(client):
        say(client, i, L1, accept=False)
    while pipeline.run_next():
        pass


def test_comment_with_a_decision_and_general_notes(client, prompts):
    send(client, [("k.xlsx", sheet([["Node", "Vendor"], ["PCRF-KOM-01", "Oracle"]]))], "Decide")
    i = items(client, "mapping")[0]
    assert say(client, i, comment='KOM means the "Kolkata metro" ring').status_code == 200
    n = client.get("/api/notes", headers=ANY).json()[0]
    assert n["used"] and "Kolkata metro" in n["keys"] and "KOM" in n["keys"]
    assert post(client, "/notes", {"text": "ESCX is a VNF manager."}, ANY).status_code == 403 and post(client, "/notes", {"text": " "}).status_code == 409
    nid = post(client, "/notes", {"text": "ESCX is a VNF manager."}).json()["id"]
    send(client, [("e.txt", b"The ESCX runs in the cluster.")], "Uses note")
    assert "ESCX is a VNF manager." in prompts("facts")[-1] and "Kolkata" not in prompts("facts")[-1]     # only notes that matter
    assert post(client, f"/notes/{nid}/use", {"use": False}).status_code == 200
    send(client, [("e2.txt", b"Another ESCX runs here.")], "Stopped")
    assert "ESCX is a VNF manager." not in prompts("facts")[-1]


def test_ordinary_words_are_not_names(client):
    with db.connect() as c:
        k = notes.keys(c, "These rows are VNF managers. They belong to ESC and VPC-DI, see node_name in Mumbai.")
    assert {"VNF", "ESC", "VPC-DI", "node_name", "Mumbai"} <= set(k) and not {"These", "They"} & set(k)
