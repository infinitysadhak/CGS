"""Asks a model to do a small piece of its real job and reports how it did."""
import time

import yaml

from . import llm, models, pictures, pipeline, settings, vectors
from .ontology import Ontology

TEXT = ("PCRF-MUM-01 is supplied by Oracle and is located in Mumbai. PCRF-MUM-01 connects to DRA-MUM-01 over Gx. "
        "PCRF-MUM-01 is planned to support Sponsored Data in a later phase.")       # made-up node names


def run(m: models.Model) -> dict:
    start = time.time()
    try:
        ok, text = {"extractor": _extract, "verifier": _verify, "reasoner": _reason, "vision": _see, "embedder": _embed}[m.role](m)
    except (llm.ModelError, models.Invalid) as e:
        return {"ok": False, "message": str(e)}
    return {"ok": ok, "message": f"{text} Took {time.time() - start:.1f} seconds."}


def _extract(m):
    onto = Ontology(1, yaml.safe_load((settings.CONFIG / "ontology.yaml").read_text()))
    out = pipeline.extract(onto, {"nf_type": "PCRF"}, "check.txt", "Text", TEXT, [], m)
    n = len({(f["predicate"], f["object"]) for f in out["relations"]} & {("supplied_by", "Oracle"), ("located_in", "Mumbai"), ("connects_to", "DRA-MUM-01")})
    return n >= 2, f"Connected. Found {n} of 3 facts in a short test text."


def _verify(m):
    f = {"subject": "PCRF-MUM-01", "predicate": "supports", "object": "Sponsored Data", "quote": "PCRF-MUM-01 is planned to support Sponsored Data"}
    wrong = pipeline.confirmed("relation", f, TEXT, m)
    return not wrong, "Connected, but it accepted a plan as a fact. Try a stronger model." if wrong else "Connected. Correctly refused a plan stated as a fact."


def _reason(m):
    out = llm.ask(m, "check", "Answer in JSON.", "A PCRF is planned to support a feature next year. Does it support the feature now?",
                  pipeline.obj(answer={"type": "string", "enum": ["yes", "no", "unsure"]}), 30)["answer"]
    return out != "yes", f"Connected. Test answer: {out}."


def _see(m):
    import io

    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (760, 200), "white")
    d, f = ImageDraw.Draw(im), ImageFont.load_default(size=24)
    for x, t in ((30, "PCRF-MUM-01"), (500, "DRA-MUM-01")):
        d.rectangle((x, 60, x + 230, 130), outline="black", width=3)
        d.text((x + 30, 80), t, fill="black", font=f)
    d.line((260, 95, 500, 95), fill="black", width=3)
    b = io.BytesIO()
    im.save(b, "PNG")
    s = {"type": "string"}
    r = llm.ask(m, "picture_check", "Copy the names of the two joined boxes exactly as written.", "Which two boxes are joined by the line?", pipeline.obj(a=s, b=s), 100, image=("image/png", b.getvalue()))
    ok = {pictures.norm(r["a"]), pictures.norm(r["b"])} == {"pcrfmum01", "dramum01"}
    return ok, "Connected. Read both names in a test diagram." if ok else f"Connected, but it misread a simple diagram ({r['a']}, {r['b']})."


def _embed(m):
    v = vectors.embed(["How busy is the server?", "Utilisation of the node at peak hour", "Recipe for lemon cake"], m=m)
    ok = float(v[0] @ v[1]) > float(v[0] @ v[2])
    return ok, f"Connected. Vectors have {v.shape[1]} numbers." + ("" if ok else " But it does not place similar sentences together.")
