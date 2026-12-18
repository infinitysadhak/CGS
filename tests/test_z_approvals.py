"""One admin approves everything, and turning it off restores L1 and L2."""
from cgs import db, settings
from tests.common import ANY, L1, L2, items, say
from tests.test_grow import post, tax

ADMIN = {"X-CGS-User": "cgs.admin", "X-Requested-With": "cgs"}


def change(n):
    return {"change": {"action": "new", "kind": "class", "name": n, "definition": "Test class"}}


def test_admin_alone(client, monkeypatch):
    classes = lambda: client.get("/api/ontology", headers=ANY).json()["classes"]
    monkeypatch.setattr(settings, "APPROVALS", "admin")
    assert client.get("/api/me", headers=ADMIN).json()["roles"] == ["l1", "l2", "admin"] and client.get("/api/me", headers=L1).json()["roles"] == []
    post(client, "/ontology", change("AdmOne"), ANY)
    i = items(client, "ontology_set")[-1]
    assert say(client, i, L1).status_code == 409 and say(client, i, ANY).status_code == 409          # others still cannot approve
    assert say(client, i, ADMIN).status_code == 200 and "AdmOne" in classes()
    post(client, "/ontology", change("AdmTwo"), ADMIN)                                              # also their own proposal
    assert say(client, items(client, "ontology_set")[-1], ADMIN).status_code == 200 and "AdmTwo" in classes()
    assert post(client, "/taxonomy", {"parent": "epc", "terms": "ADMX"}, ADMIN).json()["applied"] and tax(client, "ADMX")
    with db.connect() as c:                                                                         # the log shows how it was approved
        r = c.execute("SELECT actor, detail FROM audit_log WHERE action='approve' ORDER BY id DESC LIMIT 1").fetchone()
        assert r["actor"] == "cgs.admin" and r["detail"]["approvals"] == "admin"
    monkeypatch.setattr(settings, "APPROVALS", "two-step")
    post(client, "/ontology", change("AdmThree"), ANY)
    i = items(client, "ontology_set")[-1]
    assert say(client, i, ADMIN).status_code == 409 and say(client, i, L1).status_code == 200 and "AdmThree" not in classes()
    assert say(client, i, L1).status_code == 409 and say(client, i, L2).status_code == 200 and "AdmThree" in classes()
