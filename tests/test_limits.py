"""One difficult part of a file must not stop the batch."""
from cgs import llm
from cgs.ontology import Ontology
from tests.common import ANY, current, items, say, send
from tests.test_improvements import sheet


def test_text_that_never_fits_is_skipped_and_reported(client):
    text = "\n".join(["PCRF-LIM-01 supports Usage Monitoring."] + ["Filler line about nothing in particular."] * 40 + ["ENDLESS table of values"] + ["More filler text here."] * 40 + ["PCRF-LIM-02 supports Quota Management."])
    b = send(client, [("hard.txt", text.encode()), ("good.txt", b"PCRF-LIM-03 supports Usage Monitoring.")], "Limits")
    assert b["stats"]["parts_not_read"] == 1 and "could not be read for facts" in b["files"][0]["note"]
    for n, v in (("PCRF-LIM-01", "Usage Monitoring"), ("PCRF-LIM-02", "Quota Management"), ("PCRF-LIM-03", "Usage Monitoring")):
        assert ("supports", v) in current(client, n)[1]


def test_full_lists_are_read_in_halves(client, monkeypatch):
    monkeypatch.setattr(Ontology, "MOST", 3)
    text = "\n".join(f"PCRF-FUL-{i:02d} supports Usage Monitoring." + " Filler." * 12 for i in range(12))
    assert send(client, [("many.txt", text.encode())], "Full")["stats"]["facts_read"] >= 12


def test_wide_table(client):
    cols = [f"Extra {i}" for i in range(70)]
    row = [f"v{i}" for i in range(70)]
    b = send(client, [("wide.xlsx", sheet([["Node", *cols[:40], "Vendor", *cols[40:], "SW Version"], ["PCRF-WID-01", *row[:40], "Oracle", *row[40:], "9.1"]]))], "Wide")
    m = next(i for i in items(client, "mapping") if "wide.xlsx" in i["question"])
    assert m["mapping"]["name_column"] == "Node" and [c["column"] for c in m["mapping"]["columns"]] == ["Vendor", "SW Version"]
    assert say(client, m).status_code == 200
    assert current(client, "PCRF-WID-01")[1] == {("supplied_by", "Oracle"), ("software_version", "9.1")}


def test_limits_are_sent_but_not_enforced_on_the_answer():
    s = Ontology(1, {"classes": {"A": {}}, "relations": {}, "attributes": {}}).extraction_schema()
    assert s["properties"]["unknown"]["maxItems"] == 25 and "maxItems" not in str(llm.relaxed(s)) and "maxLength" not in str(llm.relaxed(s))
