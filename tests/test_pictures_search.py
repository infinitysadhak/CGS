"""Pictures, drawn shapes, search by meaning and drafts from another assistant."""
import io
import os

import docx
import openpyxl
import pytest
from PIL import Image, ImageDraw, ImageFont

from cgs import check, db, llm, models, parse, pictures, pipeline, semantic, vectors
from tests.common import ANY, L1, current, items, say, send
from tests.test_grow import approve_set, post, tax


def picture(a="PCRF-PIC-01", b="DRA-PIC-01", label="Gx", extra="", size=24):
    im = Image.new("RGB", (900, 320), "white")
    d, f = ImageDraw.Draw(im), ImageFont.load_default(size=size)
    for x, t in ((40, a), (600, b)):
        d.rectangle((x, 60, x + 250, 130), outline="black", width=3); d.text((x + 30, 80), t, fill="black", font=f)
    d.line((290, 95, 600, 95), fill="black", width=3); d.text((420, 60), label, fill="black", font=f); d.text((60, 220), extra, fill="black", font=f)
    b_ = io.BytesIO(); im.save(b_, "PNG")
    return b_.getvalue()


def word(*pics):
    d = docx.Document(); d.add_heading("Topology", 1); d.add_paragraph("The figure shows the signalling.")
    for p in pics:
        d.add_picture(io.BytesIO(p))
    b = io.BytesIO(); d.save(b)
    return b.getvalue()


@pytest.fixture
def optional(client, monkeypatch):
    for r in ("VISION", "EMBEDDER"):
        monkeypatch.setenv(f"CGS_{r}_URL", os.environ["CGS_EXTRACTOR_URL"])
    vectors._words.clear(); vectors._cache["key"] = None


def test_pictures_in_word_excel_and_pdf():
    p = parse.parse("a.docx", word(picture(), picture(), picture(a="HSS-PIC-09")))           # the same picture twice is read once
    got = [s for s in p.sections if s[2] == "picture"]
    assert [s[0] for s in got] == ['Picture 1 in section "Topology"', 'Picture 3 in section "Topology"'] and "PCRF-PIC-01" in got[0][1] and "HSS-PIC-09" in got[1][1]
    wb = openpyxl.Workbook(); wb.active.title = "Flow"; wb.active.append(["Node", "Circle"]); wb.active.append(["PCRF-MUM-01", "MUM"])
    from openpyxl.drawing.image import Image as X
    wb.active.add_image(X(io.BytesIO(picture())), "D5"); b = io.BytesIO(); wb.save(b)
    p = parse.parse("a.xlsx", b.getvalue())
    assert len(p.tables) == 1 and [s[0] for s in p.sections if s[2] == "picture"] == ["Sheet Flow, picture near row 5"]
    b = io.BytesIO(); Image.open(io.BytesIO(picture(size=30))).save(b, "PDF")                 # a scanned page has no text of its own
    p = parse.parse("scan.pdf", b.getvalue())
    assert p.sections[0][0] == "Page 1, scanned" and "DRA-PIC-01" in p.sections[0][1]
    assert "PCRF-PIC-01" in parse.parse("a.png", picture()).sections[0][1]


def test_credentials_in_pictures_are_hidden_in_text_and_picture():
    p = parse.parse("a.png", picture(extra="password: Dem0Pass!9"))
    pic = p.pictures[0]
    assert p.masked == 1 and "[MASKED]" in pic.text and "Pass!9" not in pic.text
    again = "\n".join(t for t, _ in pictures._ocr(Image.open(io.BytesIO(pic.data)).convert("RGB")))
    assert "PCRF-PIC-01" in again and "Pass" not in again


def test_blank_tiny_and_broken_pictures():
    b = io.BytesIO(); Image.new("RGB", (400, 400), "white").save(b, "PNG")
    assert pictures.read("x", b.getvalue()) is None and pictures.read("x", b"junk") is None
    found, note = pictures.read_all([("a", b"\xd7\xcd\xc6\x9a" + b"0" * 50), ("b", b.getvalue())])
    assert found == [] and "EMF or WMF" in note
    with pytest.raises(parse.Unreadable):
        parse.parse("a.png", b.getvalue())


def test_drawn_connectors_need_no_model():
    from xml.etree import ElementTree as E
    sp = lambda i, t: f'<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="{i}" name="s"/></xdr:nvSpPr><xdr:txBody><a:p><a:r><a:t>{t}</a:t></a:r></a:p></xdr:txBody></xdr:sp>'
    x = E.fromstring('<xdr:wsDr xmlns:xdr="x" xmlns:a="a">' + sp(2, "PCRF-SHP-01") + sp(3, "DRA-SHP-01") + sp(4, "Legend only") +
                     '<xdr:cxnSp><xdr:nvCxnSpPr><xdr:cNvPr id="9" name="c"/><xdr:cNvCxnSpPr><a:stCxn id="2" idx="1"/><a:endCxn id="3" idx="1"/></xdr:cNvCxnSpPr></xdr:nvCxnSpPr></xdr:cxnSp></xdr:wsDr>')
    assert pictures.shapes(x) == (["PCRF-SHP-01 is connected to DRA-SHP-01."], ["Legend only"])


def test_diagram_to_review_to_graph(client, optional):
    b = send(client, [("topology.docx", word(picture()))], "Diagrams")
    assert b["stats"]["facts_dropped"] >= 1                              # the box that is not in the picture
    q = next(i for i in items(client, "facts") if i["claims"][0]["subject"] == "PCRF-PIC-01")
    c = q["claims"][0]
    assert c["value"] == "DRA-PIC-01" and "picture" in c["reason"] and c["status"] == "pending"   # never published unseen
    sid = c["sources"][0]["section"]
    s = client.get(f"/api/sections/{sid}", headers=ANY).json()
    assert s["picture"] and c["sources"][0]["quote"] in s["text"] and "policy node" in s["summary"]
    r = client.get(f"/api/sections/{sid}/picture", headers=ANY)
    assert r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG" and client.get(f"/api/sections/{sid}/picture").status_code == 401
    assert say(client, q).status_code == 200 and ("connects_to", "DRA-PIC-01") in current(client, "PCRF-PIC-01")[1]


def test_files_read_before_pictures_can_be_uploaded_again(client, optional):
    f = word(picture(a="HSS-PIC-77"))
    send(client, [("old.docx", f)], "Old reader")
    assert send(client, [("old.docx", f)], "Same")["files"][0]["status"] == "duplicate"
    with db.connect() as c:
        c.execute("UPDATE documents SET reader=1 WHERE filename='old.docx'")
    assert send(client, [("old.docx", f)], "Again")["files"][0]["status"] == "parsed"


def test_vision_problem_does_not_stop_the_batch_and_can_be_caught_up(client, optional, monkeypatch):
    monkeypatch.setenv("CGS_VISION_MODEL", "no-pictures")
    b = send(client, [("v.docx", word(picture(a="PCRF-PIC-01", label="Sy")))], "No vision")
    assert "Diagrams were not read" in b["files"][0]["note"] and b["outdated"] is True
    monkeypatch.setenv("CGS_VISION_MODEL", "good")
    assert post(client, f"/batches/{b['id']}/again", {}).status_code == 200 and pipeline.run_next()
    assert next(x for x in client.get("/api/batches", headers=ANY).json() if x["id"] == b["id"])["outdated"] is False


def test_search_by_meaning(client, optional, monkeypatch):
    send(client, [("ops.txt", b"Peak utilisation of each node is recorded weekly.\n" + b"Unrelated filler sentence here.\n" * 200 + b"To revert the change use the saved copy.")], "Ops")
    ask = "how busy"                                                      # shares no word with the document
    with db.connect() as c:
        assert not any(h["file"] == "ops.txt" for h in semantic.search(c, ask))     # vectors are not ready yet
    while pipeline.run_next():
        pass
    with db.connect() as c:
        hit = next(h for h in semantic.search(c, ask) if h["file"] == "ops.txt")
        assert "Peak utilisation" in hit["text"] and len(hit["text"]) < 3000        # the passage, not the whole section
        assert any(h["file"] == "ops.txt" for h in semantic.search(c, "utilisation recorded weekly"))
        monkeypatch.setenv("CGS_EMBEDDER_URL", "http://127.0.0.1:9/v1")
        assert any(h["file"] == "ops.txt" for h in semantic.search(c, "utilisation recorded weekly"))   # embedder down: keywords still work
    assert vectors.nearest(["a"], ["b"]) == {} and pipeline.run_next() is False


def test_passages_cover_everything():
    t = "\n".join(f"line {i} with some words" for i in range(400))
    p = vectors.passages(t)
    assert p[0][0] == 0 and p[-1][1] == len(t) and all(b[0] < a[1] for a, b in zip(p, p[1:])) and max(b - a for a, b in p) <= vectors.PASSAGE
    assert vectors.passages("") == [] and vectors.passages("x" * 5000)[-1][1] == 5000


def test_optional_models_in_settings(client, optional):
    l = {m["role"]: m for m in client.get("/api/models", headers=ANY).json()}
    assert l["vision"]["optional"] and not l["extractor"]["optional"] and models.missing() == []
    assert check.run(models.get("embedder"))["ok"] and check.run(models.get("vision"))["ok"]
    body = {"url": models.get("vision").url, "name": "v", "context": 8000}
    for r in ("vision", "embedder"):
        assert client.post(f"/api/models/{r}", headers={**ANY, "X-CGS-User": "cgs.admin"}, json=body).status_code == 200
    with db.connect() as c:
        c.execute("DELETE FROM model_settings WHERE role IN('vision','embedder')")


DRAFT = """Here you go:
```yaml
taxonomy:
  - {term: Draft Vendor One, under: Vendor, aliases: [DVO], source: "x.docx, page 1"}
  - {term: Invented Name, under: Vendor, source: "x.docx"}
  - {term: PCRF-MUM-01, under: EPC}
classes:
  Draft chassis: {description: A chassis named in the design, source: "x.docx, page 2"}
  Vendor: {description: again}
relations:
  chassis_made_by: {description: Maker, domain: DraftChassis, range: Vendor, single: true}
  broken: {description: x, domain: Nowhere, range: Vendor}
```"""


def test_import_a_draft_from_another_assistant(client):
    p = client.get("/api/draft/prompt", headers=ANY).text
    assert "NetworkFunction" in p and "EPC" in p and "{" not in p.replace("{description", "")
    for bad in ("", "just text", "taxonomy: [x]", "a: ["):
        assert post(client, "/draft", {"text": bad}).status_code == 409, bad
    send(client, [("x.txt", b"Equipment by Draft Vendor One is used.")], "Draft source")
    r = post(client, "/draft", {"text": DRAFT.split("\n", 1)[1]}, ANY).json()
    assert r == {"terms": 2, "changes": 2, "not_found": 1, "known": 1, "unfit": 1}
    t = items(client, "learned_terms")[-1]
    rows = {x["label"]: x for x in t["payload"]["terms"]}
    assert rows["Invented Name"]["unproven"] and not rows["Draft Vendor One"]["unproven"] and "page 1" in rows["Draft Vendor One"]["quote"]
    skip = [i for i, x in enumerate(t["payload"]["terms"]) if x["unproven"]]
    assert say(client, t, ANY).status_code == 409 and say(client, t, L1, skip=skip).status_code == 200
    assert tax(client, "Draft Vendor One")["aliases"] == ["DVO"] and not tax(client, "Invented Name")
    assert approve_set(client).status_code == 200
    o = client.get("/api/ontology", headers=ANY).json()
    assert o["classes"]["DraftChassis"] and o["relations"]["chassis_made_by"]["domain"] == "DraftChassis"
    assert post(client, "/draft", {"text": DRAFT.split("\n", 1)[1]}).status_code == 409
