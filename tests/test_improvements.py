"""Name matching, several tables per sheet, source pane data and the accuracy tool."""
import io
import os
from pathlib import Path

import openpyxl
import pytest

from cgs import db, facts, parse, settings
from cgs.ontology import Ontology
from tests.common import ANY, current, items, say, send

ROOT = Path(__file__).resolve().parent.parent


def sheet(rows, name="S"):
    wb = openpyxl.Workbook(); wb.active.title = name
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO(); wb.save(b)
    return b.getvalue()


def tables(rows):
    return parse.parse("x.xlsx", sheet(rows)).tables


def test_stacked_tables():
    t = tables([["Nodes"], ["Node", "Circle"], ["PCRF-MUM-01", "Mumbai"], [], ["Licences"], ["Feature", "Owner"], ["Gx", "Core"], ["Sy", "Core"]])
    assert [(x.path, x.columns, len(x.rows)) for x in t] == [("Sheet S, table 1 (Nodes)", ["Node", "Circle"], 1), ("Sheet S, table 2 (Licences)", ["Feature", "Owner"], 2)]
    assert t[1].rows[0]["loc"] == "Sheet S, row 7"


def test_side_by_side_tables_have_their_own_source():
    p = parse.parse("x.xlsx", sheet([["Node", "Circle", None, "Peer", "Port"], ["PCRF-MUM-01", "Mumbai", None, "DRA-1", 3868], ["PCRF-DEL-01", "Delhi", None, "DRA-2", 3869]]))
    assert [x.columns for x in p.tables] == [["Node", "Circle"], ["Peer", "Port"]]
    assert p.tables[1].rows[1] == {"loc": "Sheet S, row 3, columns D-E", "cells": {"Peer": "DRA-2", "Port": "3869"}}
    for t in p.tables:                             # each row is found in exactly one section
        for r in t.rows:
            assert sum(f"[{r['loc']}] " in s[1] for s in p.sections) == 1


def test_blank_row_or_empty_column_does_not_split_a_table():
    t = tables([["Node", "Rack", "Circle"], ["PCRF-MUM-01", "R1", "Mumbai"], [], ["PCRF-DEL-01", None, "Delhi"], [], ["Node", "Rack", "Circle"], ["PCRF-GUJ-01", "R9", "Gujarat"]])
    assert len(t) == 1 and [r["cells"]["Node"] for r in t[0].rows] == ["PCRF-MUM-01", "PCRF-DEL-01", "PCRF-GUJ-01"]
    assert t[0].rows[1] == {"loc": "Sheet S, row 4", "cells": {"Node": "PCRF-DEL-01", "Circle": "Delhi"}}


def test_notes_are_kept_and_layout_is_stable():
    a = parse.parse("x.xlsx", sheet([["Node", "Circle"], ["A-1", "Mumbai"], [], ["Figures are the weekly peak, taken from the November counters."]]))
    assert len(a.tables) == 1 and any("weekly peak" in t and k == "prose" for _, t, k in a.sections)
    alone, second = tables([["Node", "Circle"], ["A-1", "Mumbai"]])[0], tables([["Feature", "Owner"], ["Gx", "Core"], [], ["Node", "Circle"], ["A-1", "Mumbai"]])[1]
    assert alone.fingerprint == second.fingerprint  # an approved layout is recognised wherever it sits


def test_two_tables_reach_the_graph_with_the_right_source(client, files):
    data = sheet([["Node", "Circle", None, "Node name", "Peak sessions"], ["PCRF-GUJ-01", "GUJ", None, "PCRF-KAR-01", 500000]])
    b = send(client, [("two.xlsx", data)], "Two tables")
    assert b["stats"]["templates_learned"] == 2
    for i in items(client, "mapping"):
        assert say(client, i).status_code == 200
    f, got = current(client, "PCRF-KAR-01")
    src = f["facts"][0]["sources"][0]
    assert src["where"] == "Sheet S, row 2, columns D-E"
    s = client.get(f"/api/sections/{src['section']}", headers=ANY).json()
    assert f"[{src['where']}] " in s["text"] and src["quote"] in s["text"]
    assert client.get(f"/api/sections/{src['section']}").status_code == 401 and client.get("/api/sections/999999", headers=ANY).status_code == 404


def test_known_names_given_to_the_model(client):
    with db.connect() as c:
        onto = Ontology.current(c)
        facts.entity(c, onto, "NetworkFunction", "PCRF-MUM-07", None)
        facts.entity(c, onto, "Circle", "MUM", None)
        got = facts.known_names(c, "Traffic from PCRF-MUM-7 and PCRF-MUM-08 in MUM. The maximum is 5.")
        assert "PCRF-MUM-7 = probably PCRF-MUM-07 (NetworkFunction)" in got and "MUM = Mumbai (Circle)" in got
        assert not any("PCRF-MUM-08" in g for g in got)            # a different node, not a spelling
        # stored under the new spelling, a person is asked
        facts.entity(c, onto, "NetworkFunction", "PCRF-MUM-7", None)
        facts.entity(c, onto, "NetworkFunction", "PCRF-MUM-08", None)
        asked = [r["payload"]["names"] for r in c.execute("SELECT payload FROM review_items WHERE kind='same_entity' AND status='open'")]
        assert ["PCRF-MUM-07", "PCRF-MUM-7"] in asked and not any("PCRF-MUM-08" in a for a in asked)
        c.rollback()


@pytest.fixture
def evaluation(client, files, tmp_path, monkeypatch):
    from tools import evaluate
    monkeypatch.setenv("CGS_EVAL_DSN", os.getenv("CGS_TEST_EVAL_DSN", "postgresql://cgs:cgs@127.0.0.1:5432/cgs_test_eval"))
    monkeypatch.setattr(settings, "DATA", tmp_path)
    main = settings.DSN
    yield lambda change=lambda t: t, *a: evaluate.main([str(write(tmp_path, files, change)), *a])
    settings.DSN = main


def write(tmp, files, change):
    p = tmp / "labels.yaml"
    p.write_text(change((ROOT / "evaluation/pcrf_demo.yaml").read_text()).replace("../samples", str(files[0].parent)))
    return p


def test_accuracy_report(client, evaluation, files, tmp_path):
    count = lambda: len(client.get("/api/batches", headers=ANY).json())
    n, kept = count(), [f.name for f in files]
    r, code = evaluation()
    assert code == 0 and r["counts"]["trapped"] == r["counts"]["wrong"] == 0
    # the stand-in model never reports the Gx interface in the HLD, and the tool must notice
    assert [m["fact"] for m in r["details"]["missed"]] == ["pcrfmum01 | uses_interface | gx"]
    assert r["scores"] == {"Published facts that are correct": 100.0, "Labelled facts found": 97.1, "Questions answered correctly": 100.0}
    settings.DSN = os.environ["CGS_DSN"]
    assert count() == n and [f.name for f in sorted(files[0].parent.iterdir())] == kept   # real data and source files untouched


def test_accuracy_tool_notices_errors(evaluation):
    # labels that disagree with the output stand in for a model that gets things wrong
    r, code = evaluation(lambda t: t.replace("redundancy_model | active-standby", "redundancy_model | active-active").replace("expect: [45]", "expect: [4]")
                         .replace('    - PCRF-DEL-01 | software_version | "15.0"', '    - PCRF-DEL-01 | software_version | "150"').replace("  - PCRF-DEL-01 | supports | Sponsored Data", "  - PCRF-MUM-01 | supports | Usage Monitoring")
                         .replace("    - PCRF-MUM-01 | supports | Usage Monitoring\n", "", 1), "--min-correct", "95")
    assert code == 1
    assert [x["fact"] for x in r["details"]["wrong"]] == ["PCRF-MUM-01 | redundancy_model | active-standby"]
    assert [x["fact"] for x in r["details"]["trapped"]] == ["PCRF-MUM-01 | supports | Usage Monitoring"]
    assert "PCRF-DEL-01 | software_version | 15.0" in [x["fact"] for x in r["details"]["review_wrong"]]
    assert [q["ok"] for q in r["questions"]] == [True, True, False, True]


def test_accuracy_tool_refuses_a_normal_database(evaluation, monkeypatch):
    monkeypatch.setenv("CGS_EVAL_DSN", os.environ["CGS_DSN"])
    with pytest.raises(SystemExit, match="_eval"):
        evaluation()
