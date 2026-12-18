"""The ontology drives the extraction format, the prompt and the rule checks."""
import re


def norm(s) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s).casefold())


class Ontology:
    def __init__(self, version: int, body: dict):
        self.version, self.body = version, body
        self.classes, self.relations, self.attributes = body["classes"], body["relations"], body["attributes"]

    @classmethod
    def current(cls, conn):
        r = conn.execute("SELECT version, body FROM ontology_versions ORDER BY version DESC LIMIT 1").fetchone()
        return cls(r["version"], r["body"])

    def is_a(self, child, parent) -> bool:
        seen = set()
        while child and child not in seen:
            if child == parent:
                return True
            seen.add(child)
            child = self.classes.get(child, {}).get("parent")
        return False

    def rule(self, predicate) -> dict:
        return self.relations.get(predicate) or self.attributes.get(predicate) or {}

    def problem(self, kind, predicate, subject_class, object_class=None):
        """Why a fact breaks the ontology, or None."""
        pool = self.relations if kind == "relation" else self.attributes
        r = pool.get(predicate)
        if not r:
            return f"'{predicate}' is not a known {kind}"
        if subject_class not in self.classes:
            return f"'{subject_class}' is not a known class"
        if not self.is_a(subject_class, r["domain"]):
            return f"{predicate} applies to {r['domain']}, not {subject_class}"
        if kind == "relation" and not self.is_a(object_class, r["range"]):
            return f"{predicate} should point to {r['range']}, not {object_class}"
        return None

    def prompt(self) -> str:
        def line(name, r, extra):
            syn = f" (also called: {', '.join(r['synonyms'])})" if r.get("synonyms") else ""
            return f"- {name}{extra}: {r.get('description', '')}{syn}"
        out = ["Classes:"] + [line(n, r, "") for n, r in self.classes.items()]
        out += ["Relations:"] + [line(n, r, f" [{r['domain']} -> {r['range']}]") for n, r in self.relations.items()]
        out += ["Attributes:"] + [line(n, r, f" [{r['domain']}, {r['type']}{', ' + r['unit'] if r.get('unit') else ''}]")
                                  for n, r in self.attributes.items()]
        return "\n".join(out)

    MOST = 25      # rows per list in one answer. A full list means there may be more, so the text is read again in halves.

    def extraction_schema(self) -> dict:
        # limits stop a small model from repeating itself until it runs out of tokens
        s, classes = {"type": "string", "maxLength": 300}, {"type": "string", "enum": list(self.classes)}
        fact = {"subject": s, "subject_class": classes, "quote": s}
        def arr(props):
            return {"type": "array", "maxItems": self.MOST, "items": {"type": "object", "properties": props,
                                               "required": list(props), "additionalProperties": False}}
        props = {
            "relations": arr({**fact, "predicate": {"type": "string", "enum": list(self.relations)}, "object": s, "object_class": classes}),
            "attributes": arr({**fact, "predicate": {"type": "string", "enum": list(self.attributes)}, "value": s, "unit": s}),
            "unknown": arr({"term": s, "kind": {"type": "string", "enum": ["class", "relation", "attribute"]}, "definition": s, "quote": s})}
        return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
