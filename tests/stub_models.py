"""Stands in for vLLM in tests. It uses fixed patterns, so it tests the system, NOT model quality.
It makes deliberate mistakes (an invented fact, a plan stated as fact) that the checks must catch."""
import json
import re

from fastapi import FastAPI, Request

app = FastAPI()
NODE = r"((?:PCRF|DRA|PGW)-[A-Z]{3}-\d\d|Mumbai PCRF A)"
COLS = {"Type": ("attribute", "nf_type"), "Vendor": ("relation", "supplied_by"), "Circle": ("relation", "located_in"), "OAM IP": ("attribute", "management_ip"), "SW Version": ("attribute", "software_version"),
        "Licensed sessions": ("attribute", "licensed_capacity"), "Peak sessions": ("attribute", "used_capacity"), "node.realm": ("attribute", "realm"), "node.oam_ip": ("attribute", "management_ip"), "features": ("relation", "supports"),
        "ip": ("attribute", "management_ip"), "interface": ("relation", "uses_interface"), "snmp.community": ("attribute", "realm")}


def facts(user):
    t = user.split("Document text:\n", 1)[1]
    rel, att, unk = [], [], []
    def r(rx, pred, cls, scls="NetworkFunction"):
        for m in re.finditer(rx, t):
            rel.append(dict(subject=m[1], subject_class=scls, predicate=pred, object=m[2], object_class=cls, quote=m[0]))
    def a(rx, pred, scls="NetworkFunction"):
        for m in re.finditer(rx, t):
            att.append(dict(subject=m[1], subject_class=scls, predicate=pred, value=m[2], unit="", quote=m[0]))
    r(NODE + r" is supplied by (\w+)", "supplied_by", "Vendor")
    r(NODE + r" is supplied by \w+ and is located in (\w+)", "located_in", "Circle")
    r(NODE + r" connects to " + NODE, "connects_to", "NetworkFunction")
    r(r"([A-Z]+-[A-Z]{3}-\d\d) is connected to ([A-Z]+-[A-Z]{3}-\d\d)", "connects_to", "NetworkFunction")
    r(NODE + r" supports ([A-Z]\w+ [A-Z]\w+)", "supports", "Feature")
    r(NODE + r" is planned to support ([A-Z]\w+ [A-Z]\w+)", "supports", "Feature")
    r(NODE + r" is hosted at ([\w ]+)", "hosted_at", "Site")
    r(r"(PCRF Release Upgrade) applies to " + NODE, "applies_to", "NetworkFunction", "Procedure")
    a(NODE + r" uses an ([\w-]+) redundancy", "redundancy_model")
    a(NODE + r" has management IP ([\d.]+\d)", "management_ip")
    a(NODE + r" runs software version ([\d.]+\d)", "software_version")
    a(r"(PCRF Release Upgrade), the rollback time is (\d+ minutes)", "rollback_time", "Procedure")
    if "Overview" in t:
        att.append(dict(subject="PCRF-MUM-01", subject_class="NetworkFunction", predicate="software_version", value="99.9", unit="", quote="PCRF-MUM-01 runs 99.9"))
    for m in re.finditer(r"[^.\n]*georedundant pair[^.\n]*", t):
        unk.append(dict(term="georedundant pair", kind="class", definition="Two nodes that back each other up from different sites.", quote=m[0].strip()))
    return dict(relations=rel, attributes=att, unknown=unk)


def reply(name, user, system=""):
    if name == "facts":
        out = facts(user)
        if "not a supported feature" in system:                  # follows a reviewer's note
            out["relations"] = [r for r in out["relations"] if r["predicate"] != "supports"]
        return out
    if name == "picture_check":
        return dict(a="PCRF-MUM-01", b="DRA-MUM-01")
    if name == "picture":                                  # one real connection, and one with a box that is not in the picture
        ok = "PCRF-PIC-01" in user
        return dict(kind="diagram" if ok else "text", summary="Signalling between a policy node and a router." if ok else "", connections=[dict(a="PCRF-PIC-01", b="DRA-PIC-01", label="Gx"), dict(a="PCRF-PIC-01", b="HSS-GHOST-01", label="")] if ok else [])
    if name == "learn_terms" and "NX-OS is a vendor name here" in system:
        rows = [(int(n), t) for n, t in re.findall(r"^(\d+)\. (.+?) \(", user, re.M)]
        return dict(terms=[dict(n=n, action="add", under="Vendor") for n, t in rows if t == "NX-OS"])
    if name == "learn_terms":                              # places the few names it knows, with mistakes that code must catch
        known = {"Arista": ("add", "Vendor"), "AristaNetworks": ("alias", "Arista"), "ePDG": ("add", "EPC"), "NX-OS": ("ignore", ""), "Leaf": ("add", "Switch role"), "Spine": ("add", "Switch role"),
                 "Border": ("add", "Lonely group"), "Loop-A": ("add", "Loop-B"), "Loop-B": ("add", "Loop-A"), "Orcl": ("alias", "Oracle")}
        rows = [(int(n), t) for n, t in re.findall(r"^(\d+)\. (.+?) \(", user, re.M)]
        return dict(terms=[dict(n=n, action=known[t][0], under=known[t][1]) for n, t in rows if t in known] + [dict(n=999, action="add", under="Vendor")])
    if name == "learn_ontology":
        n = re.search(r"(\d+)\. Table[^\n]*\n  Columns: Switch Name", user)
        if not n or "- NetworkSwitch:" in system:
            return dict(changes=[])
        mk = lambda kind, name, definition="", **k: {**dict(table=int(n[1]), kind=kind, name=name, definition=definition, parent="", domain="", range="", value_type="", unit="", single=False, over_time=False, identifying=False), **k}
        return dict(changes=[mk("attribute", "SwitchModel", "Model of the switch", domain="NetworkSwitch", value_type="text", single=True), mk("class", "Network switch", "One switch in the fabric"),
                             mk("relation", "switch_made_by", "Maker of the switch", domain="NetworkSwitch", range="Vendor", single=True), mk("class", "Vendor", "again"), mk("relation", "goes", "x", domain="Nope", range="Vendor"),
                             mk("attribute", "port_count", "Number of ports", domain="NetworkSwitch", value_type="number"), mk("class", "RackUnit", "A rack"), mk("attribute", "rack_height", "Height", domain="RackUnit", value_type="text")])
    if name == "learn_check":
        return dict(keep=[int(n) for n, rest in re.findall(r"^(\d+)\. (.*)", user, re.M) if "port_count" not in rest])
    if name == "template_mapping" and "Switch Name" in user:
        ok = "- NetworkSwitch:" in system
        return dict(entity_class="NetworkSwitch" if ok else "none", name_column="Switch Name", parent_relation="none", columns=[dict(column="Switch Model", use="attribute", target="switch_model", object_class="", unit=""),
                    dict(column="Vendor", use="relation", target="switch_made_by", object_class="", unit="")])
    if name == "template_mapping":
        cols = re.search(r"Columns: (.*)", user)[1].split(", ")
        if "Chassis" in cols:                            # needs a person to say what it is
            ok = "each row is a site" in system
            return dict(entity_class="Site" if ok else "NetworkFunction", name_column="Chassis", parent_relation="none", columns=[] if ok else [dict(column="Release", use="attribute", target="software_version", object_class="", unit="")])
        if "Product Name" in cols:                       # an LLD software table: forced into the wrong class until a better one exists
            new = "- SoftwareProduct:" in system
            use = {"Version": ("attribute", "product_version"), "Vendor": ("relation", "made_by"), "Remarks": ("attribute", "purpose")} if new else {"Version": ("attribute", "software_version")}
            return dict(entity_class="SoftwareProduct" if new else "NetworkFunction", name_column="Product Name", parent_relation="none",
                        columns=[dict(column=c, use=use.get(c, ("ignore", ""))[0], target=use.get(c, ("ignore", ""))[1], object_class="", unit="") for c in cols])
        return dict(entity_class="NetworkFunction", name_column=next((c for c in cols if c in ("Node", "Node name", "node.name", "host")), "Node" if "named by Node" in user else ""), parent_relation="connects_to" if "list inside" in user else "none",
                    columns=[dict(column=c, use=COLS[c][0] if c in COLS else "ignore", target=COLS[c][1] if c in COLS else "", object_class="", unit="") for c in cols])
    if name == "check":
        return dict(answer="no" if "planned" in user else "yes")
    if name == "ontology_changes":
        return dict(decisions=[dict(candidate="georedundant pair", action="new", kind="class", name="GeoRedundantPair", alias_of="", definition="Two nodes that back each other up from different sites.", domain="", range="", value_type="", reason="Seen in design and procedure documents.")])
    if name == "route":
        q, base = user.lower(), dict(route="search", metric="none", by="none", filter_on="none", filter_value="", entity="", predicate="any")
        if "utilisation" in q:
            base.update(route="metric", metric="capacity_utilisation", by="located_in" if "circle" in q else "none")
            if "mum" in q.split():
                base.update(filter_on="located_in", filter_value="MUM")
        elif "connect" in q:
            base.update(route="graph", entity=re.search(NODE, user)[1], predicate="connects_to")
        return base
    if name == "answer":
        m = re.search(r"\[(\d+)\][^\n]*\n(?:(?!\n\n\[).)*?rollback time is 45 minutes", user, re.S)
        return dict(found=bool(m), answer="The rollback time is 45 minutes." if m else "", used=[int(m[1]), 99] if m else [])


@app.post("/v1/chat/completions")
async def chat(req: Request):
    b = await req.json()
    user = b["messages"][1]["content"]
    if isinstance(user, list):                              # a picture: check that a real image arrived
        assert user[0]["image_url"]["url"].startswith("data:image/png;base64,iVBOR")
        user = user[1]["text"]
    if b["model"] == "no-pictures":
        from fastapi.responses import JSONResponse
        return JSONResponse({"message": "At most 0 image(s) may be provided in one prompt."}, 400)
    if "ENDLESS" in user or ("Columns: " in user and len(re.search(r"Columns: (.*)", user)[1].split(", ")) > 12):   # a model that repeats itself, or a very wide table
        return {"choices": [{"finish_reason": "length", "message": {"content": "{"}}]}
    out = reply(b["response_format"]["json_schema"]["name"], user, b["messages"][0]["content"])
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(out)}}]}


@app.post("/v1/embeddings")
async def embeddings(req: Request):
    """Counts a few word groups, so that 'busy' and 'utilisation' are close without sharing a word."""
    groups = [("busy", "utilisation", "load", "peak"), ("server", "node", "host"), ("undo", "rollback", "revert"), ("cake", "lemon", "recipe"), ("cricket", "match"), ("gateway", "epdg"), ("backup", "copy")]
    out = []
    for i, t in enumerate((await req.json())["input"]):
        w = re.findall(r"[a-z]+", t.split("Query: ")[-1].lower())
        out.append({"index": i, "embedding": [float(sum(x.startswith(g[0]) or x in g for x in w)) for g in groups] + [0.05]})
    return {"data": out[::-1]}
