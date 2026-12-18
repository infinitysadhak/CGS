"""All settings come from environment variables."""
import ipaddress
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = Path(os.getenv("CGS_CONFIG", ROOT / "config"))
DATA = Path(os.getenv("CGS_DATA", ROOT / "data"))
DSN = os.getenv("CGS_DSN", "postgresql://cgs:cgs@127.0.0.1:5432/cgs")
# "proxy": trust X-Forwarded-User from the OpenShift oauth-proxy sidecar.
# "dev":   take the user from X-CGS-User. Never use dev with real data.
AUTH = os.getenv("CGS_AUTH", "proxy")
# "two-step": L1 and L2 approve as described in the README.
# "admin":    an admin alone approves everything. Meant for building the first taxonomy and ontology.
APPROVALS = os.getenv("CGS_APPROVALS", "two-step")
MAX_FILE_MB = int(os.getenv("CGS_MAX_FILE_MB", "50"))
MAX_FILES = int(os.getenv("CGS_MAX_FILES", "20"))
SECTION_CHARS = int(os.getenv("CGS_SECTION_CHARS", "9000"))  # about 3k tokens

# Encrypts saved model API keys. Create one with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
SECRET_KEY = os.getenv("CGS_SECRET_KEY", "")
# Private ranges (10/8, 172.16/12, 192.168/16) are always internal. Add public ranges your organisation uses inside.
INTERNAL_NETWORKS = [ipaddress.ip_network(n.strip()) for n in os.getenv("CGS_INTERNAL_NETWORKS", "").split(",") if n.strip()]
# Extra certificate authorities to trust for https model addresses. Files that do not exist are skipped.
CA_FILES = [f for f in os.getenv("CGS_CA_FILES", "/var/run/secrets/kubernetes.io/serviceaccount/service-ca.crt:/etc/cgs-ca/ca-bundle.crt").split(":") if f]
