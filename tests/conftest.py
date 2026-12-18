"""Needs an empty PostgreSQL database in CGS_TEST_DSN. All tables in it are dropped."""
import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import uvicorn

ROOT = Path(__file__).resolve().parent.parent
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]
os.environ["CGS_DSN"] = os.getenv("CGS_TEST_DSN", "postgresql://cgs:cgs@127.0.0.1:5432/cgs_test")
os.environ["CGS_AUTH"] = "dev"
os.environ["CGS_DATA"] = "/tmp/cgs-test-data"
for r in ("EXTRACTOR", "VERIFIER", "REASONER"):
    os.environ[f"CGS_{r}_URL"] = f"http://127.0.0.1:{PORT}/v1"

from fastapi.testclient import TestClient

from cgs import db
from cgs.api import app
from tests.stub_models import app as stub



@pytest.fixture(scope="session")
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp("s")
    subprocess.run([sys.executable, ROOT / "tools/make_samples.py", d], check=True, capture_output=True)
    return sorted(d.iterdir())


@pytest.fixture(scope="session")
def client():
    shutil.rmtree(os.environ["CGS_DATA"], ignore_errors=True)
    with db.connect() as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    srv = uvicorn.Server(uvicorn.Config(stub, port=PORT, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        pass
    with TestClient(app) as c:
        yield c


