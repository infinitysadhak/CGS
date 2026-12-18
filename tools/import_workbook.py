"""Builds config/taxonomy.yaml from your document inventory workbook. Run it before the first start.

python tools/import_workbook.py Inventory.xlsx --sheet "Document Inventory" --levels Subdomain Component
The columns in --levels go from broad to narrow. Circles, vendors and existing aliases are kept."""
import argparse
import re
from pathlib import Path

import openpyxl
import yaml

a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
a.add_argument("workbook"); a.add_argument("--sheet", required=True); a.add_argument("--levels", nargs="+", required=True)
a.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "config/taxonomy.yaml"))
o = a.parse_args()
wb = openpyxl.load_workbook(o.workbook, read_only=True, data_only=True)
if o.sheet not in wb.sheetnames:
    raise SystemExit(f"No sheet '{o.sheet}'. Sheets: {', '.join(wb.sheetnames)}")
rows = [[("" if c is None else str(c).strip()) for c in r] for r in wb[o.sheet].iter_rows(values_only=True)]
head = next((i for i, r in enumerate(rows[:20]) if all(l in r for l in o.levels)), None)
if head is None:
    raise SystemExit(f"No header row with all of: {', '.join(o.levels)}")
cols = [rows[head].index(l) for l in o.levels]
old = yaml.safe_load(Path(o.out).read_text())
core = next(t for t in old if t["id"] == "core")
aliases, key = {}, lambda s: re.sub(r"[^a-z0-9]+", "", s.casefold())


def remember(ts):
    for t in ts:
        aliases[key(t["label"])] = t.get("aliases", [])
        remember(t.get("children", []))


remember(core.get("children", []))
tree, count = {}, 0
for r in rows[head + 1:]:
    at = tree
    for c in cols:
        v = r[c] if c < len(r) else ""
        if not key(v):
            break
        at = at.setdefault(key(v), (v, {}))[1]
        count += 1


def build(t, prefix):
    out = []
    for k, (label, kids) in sorted(t.items()):
        n = {"id": f"{prefix}-{k}", "label": label}
        if aliases.get(k):
            n["aliases"] = aliases[k]
        if kids:
            n["children"] = build(kids, n["id"])
        out.append(n)
    return out


if not count:
    raise SystemExit("The chosen columns are empty. Nothing was changed.")
core["children"] = build(tree, "core")
Path(o.out).write_text(yaml.safe_dump(old, sort_keys=False, allow_unicode=True))
print(f"Wrote {o.out} with {len(core['children'])} top-level groups. Check it before the first start.")
