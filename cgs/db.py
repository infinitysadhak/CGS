import json
from pathlib import Path

import psycopg
import yaml
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import settings


def connect():
    return psycopg.connect(settings.DSN, row_factory=dict_row)


def lock(conn):
    """Changes to facts are made one at a time, so reviews and batches never race."""
    conn.execute("SELECT pg_advisory_xact_lock(4747)")


def audit(conn, actor, action, **detail):
    conn.execute("INSERT INTO audit_log(actor,action,detail) VALUES(%s,%s,%s)",
                 (actor, action, Jsonb(json.loads(json.dumps(detail, default=str)))))


def init():
    with connect() as c:
        lock(c)
        c.execute((Path(__file__).parent / "schema.sql").read_text())
        if not c.execute("SELECT 1 FROM ontology_versions LIMIT 1").fetchone():
            body = yaml.safe_load((settings.CONFIG / "ontology.yaml").read_text())
            c.execute("INSERT INTO ontology_versions(body,change,created_by) VALUES(%s,'Seed','system')", (Jsonb(body),))
        if not c.execute("SELECT 1 FROM taxonomy_terms LIMIT 1").fetchone():
            def add(terms, parent):
                for t in terms:
                    c.execute("INSERT INTO taxonomy_terms VALUES(%s,%s,%s,%s)",
                              (t["id"], t["label"], parent, Jsonb(t.get("aliases", []))))
                    add(t.get("children", []), t["id"])
            add(yaml.safe_load((settings.CONFIG / "taxonomy.yaml").read_text()), None)
