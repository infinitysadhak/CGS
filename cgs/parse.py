"""Turns a file into sections of text and, for structured files, tables read by code."""
import datetime as dt
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field

import yaml
from defusedxml import ElementTree

from . import mask, pictures, settings

TYPES = {".docx", ".pdf", ".xlsx", ".json", ".yaml", ".yml", ".xml", ".txt", ".md", ".cfg", ".conf", ".csv", ".log", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
READER = 2                       # goes up when files are read in a new way, so the same file can be uploaded again
WITH_PICTURES = {".docx", ".xlsx", ".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


class Unreadable(ValueError):
    """Shown to the user as is."""


@dataclass
class Table:
    path: str
    columns: list
    rows: list                       # [{"loc": "row 3", "cells": {column: value or [values]}}]
    parent: str | None = None
    kind: str = "sheet"

    @property
    def fingerprint(self):
        shape = [self.kind, re.sub(r"\d+", "#", self.path) if self.kind == "config" else "", sorted(self.columns)]
        return hashlib.sha256(json.dumps(shape).encode()).hexdigest()[:24]


@dataclass
class Parsed:
    sections: list = field(default_factory=list)      # (locator, text, kind)
    tables: list = field(default_factory=list)
    pictures: dict = field(default_factory=dict)      # index of a section -> Picture
    masked: int = 0
    note: str = ""


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()[:10]
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _split(locator, text):
    """Keep sections small enough for the extractor, breaking on line ends."""
    limit, part, buf, size = settings.SECTION_CHARS, 1, [], 0
    lines = [l[i:i + limit] for l in text.splitlines() for i in range(0, max(len(l), 1), limit)]
    out = []
    for l in lines:
        if size + len(l) > limit and buf:
            out.append("\n".join(buf)); buf, size = [], 0
        buf.append(l); size += len(l) + 1
    if buf:
        out.append("\n".join(buf))
    return [(locator if len(out) == 1 else f"{locator}, part {i + 1}", t) for i, t in enumerate(out) if t.strip()]


def _docx(data):
    import docx
    d = docx.Document(io.BytesIO(data))
    sections, head, buf = [], "Start", []
    for b in d.iter_inner_content():
        if hasattr(b, "rows"):
            for r in b.rows:
                cells = []
                for c in r.cells:                      # merged cells repeat, keep one
                    if not cells or cells[-1] != c.text.strip():
                        cells.append(c.text.strip())
                buf.append(" | ".join(cells))
        elif b.style is not None and (b.style.name or "").startswith(("Heading", "Title")) and b.text.strip():
            if buf:
                sections.append((head, "\n".join(buf)))
            head, buf = b.text.strip(), [b.text.strip()]
        elif b.text.strip():
            buf.append(b.text.strip())
    if buf:
        sections.append((head, "\n".join(buf)))
    pics, drawings = pictures.in_docx(d)
    return [(f'Section "{h[:80]}"', t) for h, t in sections] + drawings, pics


def _pdf(data):
    import pdfplumber
    out, pics = [], []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, p in enumerate(pdf.pages, 1):
            t = p.extract_text() or ""
            if t.strip():
                out.append((f"Page {i}", t))
            if len(pics) <= pictures.MOST and (p.images or not t.strip()):
                pics += pictures.in_pdf_page(p, i, not t.strip())
            p.close()
    return out, pics


def _runs(flags):
    """[T,T,F,T] -> [(0,2),(3,4)]"""
    out, start = [], None
    for i, f in enumerate([*flags, False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i)); start = None
    return out


def _shape(v):
    return re.sub(r"\d+", "9", re.sub(r"[^\W\d_]+", "a", v))


def _letter(i):
    s, i = "", i + 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _header(grid, r0, r1, c0, c1):
    """The first row with 2 or more filled, unique, non-numeric cells, and something below it."""
    for r in range(r0, min(r1, r0 + 15)):
        names = {c: grid[r][c] for c in range(c0, c1) if grid[r][c]}
        v = list(names.values())
        if len(v) >= 2 and len(set(v)) == len(v) and not any(re.fullmatch(r"[\d.,%-]+", n) for n in v):
            return r, names
    return None, None


def _tables(title, rows):
    """Find every table on a sheet. Blank rows and blank columns separate tables; a block that looks like
    more of the same data continues the table above it. Anything else is kept as text."""
    width = max((len(r) for r in rows), default=0)
    grid = [[_cell(c) for c in r] + [""] * (width - len(r)) for r in rows]
    found, text = [], []              # found: {names: {column index: name}, rows, seen, title}

    def add(t, r0, r1):
        for r in range(r0, r1):
            cells = {n: grid[r][c] for c, n in t["names"].items() if grid[r][c]}
            if not cells or cells == {n: n for n in cells}:
                continue              # blank, or the header printed again on a new page
            t["rows"].append((r, cells))
            for c, n in t["names"].items():
                if n in cells:
                    t["seen"].setdefault(c, set()).update({_shape(cells[n]), "=" + cells[n]})

    def continues(t, r, c0, c1):
        """Does row r look like data of table t?"""
        used = [c for c in range(c0, c1) if grid[r][c]]
        if not used or not set(used) <= set(t["names"]):
            return False
        if all(grid[r][c] == t["names"][c] for c in used) or not t["rows"]:
            return True
        return any("=" + grid[r][c] in t["seen"].get(c, ()) or ("9" in _shape(grid[r][c]) and _shape(grid[r][c]) in t["seen"].get(c, ())) for c in used)

    for r0, r1 in _runs([any(r) for r in grid]):
        blocks = _runs([any(grid[r][c] for r in range(r0, r1)) for c in range(width)])
        # the whole band first: a blank column here may only be a column with no values in these rows
        whole = next((t for t in reversed(found) if continues(t, r0, 0, width)), None)
        if whole:
            add(whole, r0, r1)
            continue
        for c0, c1 in blocks:
            t = next((t for t in reversed(found) if continues(t, r0, c0, c1)), None)
            if t:
                add(t, r0, r1)
                continue
            h, names = _header(grid, r0, r1, c0, c1)
            lines = [" | ".join(filter(None, grid[r][c0:c1])) for r in range(r0, r1 if h is None else h)]
            if h is None:
                text += lines
                continue
            t = {"names": names, "rows": [], "seen": {}, "cols": (c0, c1), "title": " ".join(lines) or (text[-1] if text else "")}
            text += lines
            found.append(t)
            add(t, h + 1, r1)
    out, good = [], [t for t in found if t["rows"]]
    text += [" | ".join(t["names"].values()) for t in found if not t["rows"]]
    for i, t in enumerate(good, 1):
        beside = any(o is not t and o["cols"] != t["cols"] and {r for r, _ in o["rows"]} & {r for r, _ in t["rows"]} for o in good)
        where = f", columns {_letter(t['cols'][0])}-{_letter(t['cols'][1] - 1)}" if beside else ""
        path = title if len(good) == 1 else f"{title}, table {i}" + (f" ({t['title'][:60]})" if t["title"] else "")
        out.append(Table(path, list(t["names"].values()), [{"loc": f"{title}, row {r + 1}{where}", "cells": c} for r, c in t["rows"]]))
    return out, [l for l in text if l]


def _xlsx(data):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    tables, text = [], []
    for ws in wb.worksheets:
        t, rest = _tables(f"Sheet {ws.title}", list(ws.iter_rows(values_only=True)))
        tables += t
        if len(" ".join(rest)) > 40 or (rest and not t):      # a short title needs no section of its own
            text.append((f"Sheet {ws.title}, notes" if t else f"Sheet {ws.title}", "\n".join(rest)))
    pics, drawings = pictures.in_xlsx(data)
    return tables, text + drawings, pics


def _xml(el):
    kids = list(el)
    out = {f"@{k}": v for k, v in el.attrib.items()}
    for k in kids:
        tag, v = k.tag.split("}")[-1], _xml(k)
        if tag in out:
            out[tag] = (out[tag] if isinstance(out[tag], list) else [out[tag]]) + [v]
        else:
            out[tag] = v
    txt = (el.text or "").strip()
    if not out:
        return txt
    if txt:
        out["text"] = txt
    return out


def _tree(obj):
    """A config becomes one table for its single values and one for each list of records."""
    tables = {}

    def record(path, d, parent):
        cells, later = {}, []
        def walk(prefix, d):
            for k, v in d.items():
                name = f"{prefix}{k}"
                if isinstance(v, dict):
                    walk(name + ".", v)
                elif isinstance(v, list) and any(isinstance(x, dict) for x in v):
                    later.append((name, [x for x in v if isinstance(x, dict)]))
                elif isinstance(v, list):
                    cells[name] = [_cell(x) for x in v if not isinstance(x, list) and _cell(x)]
                elif _cell(v):
                    cells[name] = _cell(v)
        walk("", d)
        t = tables.setdefault(path, Table(path, [], [], parent, "config"))
        t.rows.append({"loc": path if path == "root" else f"{path}[{len(t.rows)}]", "cells": cells})
        for name, items in later:
            for x in items:
                record(name if path == "root" else f"{path}.{name}", x, "root")

    for d in (obj if isinstance(obj, list) else [obj]):
        if isinstance(d, dict):
            record("root", d, None)
    for t in tables.values():
        t.columns = list(dict.fromkeys(k for r in t.rows for k in r["cells"]))
    return [t for t in tables.values() if t.columns]


def _mask_table(t):
    n = 0
    for r in t.rows:
        for k, v in r["cells"].items():
            if mask.is_secret_name(k):
                r["cells"][k] = mask.HIDDEN; n += 1
            elif isinstance(v, list):
                done = [mask.text(x) for x in v]
                r["cells"][k] = [x for x, _ in done]; n += sum(c for _, c in done)
            else:
                r["cells"][k], c = mask.text(v); n += c
    return n


def parse(filename: str, data: bytes) -> Parsed:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in TYPES:
        raise Unreadable(f"{ext or 'This file type'} is not supported. Save .doc or .xls files as .docx or .xlsx.")
    if ext in (".docx", ".xlsx"):
        try:
            if sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(data)).infolist()) > 1_000_000_000:
                raise Unreadable("The file expands to more than 1 GB.")
        except zipfile.BadZipFile:
            raise Unreadable(f"This is not a valid {ext} file, or it is password protected.") from None
    text, tables, found = [], [], []
    try:
        if ext == ".docx":
            text, found = _docx(data)
        elif ext == ".pdf":
            text, found = _pdf(data)
        elif ext == ".xlsx":
            tables, text, found = _xlsx(data)
        elif ext in WITH_PICTURES:
            found = [("Picture", data)]
        else:
            raw = data.decode("utf-8-sig", errors="replace")
            obj = None
            if ext == ".csv":
                import csv
                tables, rest = _tables(filename, list(csv.reader(io.StringIO(raw))))
                if tables and len(" ".join(rest)) > 40:
                    text = [("Notes", "\n".join(rest))]
            elif ext == ".json":
                obj = json.loads(raw)
            elif ext in (".yaml", ".yml"):
                docs = [d for d in yaml.safe_load_all(raw) if d is not None]
                obj = docs[0] if len(docs) == 1 else docs
            elif ext == ".xml":
                obj = _xml(ElementTree.fromstring(raw.encode()))
            if obj is not None:
                tables = _tree(obj)
            if not tables and not text:
                text = [("Text", raw)]
        read, note = pictures.read_all(found)
    except Unreadable:
        raise
    except Exception as e:
        raise Unreadable(f"Could not read the file: {type(e).__name__}: {str(e)[:150]}") from e
    p = Parsed(note=note)
    for loc, t in text:
        t, n = mask.text(t.replace("\x00", ""))
        p.masked += n
        p.sections += [(l, s, "prose") for l, s in _split(loc, t)]
    for t in tables:
        p.masked += _mask_table(t)
        p.tables.append(t)
        for i in range(0, len(t.rows), 40):
            chunk = t.rows[i:i + 40]
            body = "\n".join(f"[{r['loc']}] " + "; ".join(line(k, v) for k, v in r["cells"].items()) for r in chunk)
            p.sections.append((t.path if len(t.rows) <= 40 else f"{t.path}, rows {i + 1}-{i + len(chunk)}", body, "table"))
    for pic in read:
        p.masked += pic.masked
        p.pictures[len(p.sections)] = pic
        p.sections.append((pic.locator, pic.text[:settings.SECTION_CHARS], "picture"))
    if not p.sections:
        raise Unreadable("No readable text was found, also not in pictures." + (f" {note}" if note else ""))
    return p


def line(column, value) -> str:
    return f"{column} = {', '.join(value) if isinstance(value, list) else value}"
