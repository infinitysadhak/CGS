"""Where each model runs. Set in the portal by an admin; CGS_<ROLE>_URL variables are a fallback for development."""
import ipaddress
import os
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from . import db, settings

ROLES = {"extractor": "Reads documents and answers questions. Does most of the work.",
         "verifier": "Checks doubtful facts. Best from a different model family than the extractor.",
         "reasoner": "Proposes ontology changes, about one call per batch. Use your largest model.",
         "vision": "Optional. Reads diagrams and call flows in pictures. The model must accept images.",
         "embedder": "Optional. Finds text by meaning, and similar names for the taxonomy. This is an embedding model, not a chat model."}
OPTIONAL = {"vision", "embedder"}


class Invalid(ValueError):
    """Shown to the user as is."""


@dataclass(frozen=True)
class Model:
    role: str
    url: str
    name: str
    context: int
    key: str = ""
    no_thinking: bool = False
    parallel: int = 4


def _box():
    if not settings.SECRET_KEY:
        raise Invalid("API keys cannot be stored because CGS_SECRET_KEY is not set.")
    return Fernet(settings.SECRET_KEY.encode())


def clean_url(url: str) -> str:
    url = (url or "").strip().rstrip("/").removesuffix("/chat/completions")
    try:
        u = urlsplit(url)
        u.port
    except ValueError:
        raise Invalid("The address is not valid.") from None
    if u.scheme not in ("http", "https") or not u.hostname:
        raise Invalid("The address must start with http:// or https://")
    if u.username or u.password or u.query or u.fragment:
        raise Invalid("Put the API key in its own field, not in the address.")
    return url if u.path not in ("", "/") else url + "/v1"


def check_internal(url: str):
    """Documents must stay inside the organisation, so only internal addresses are allowed."""
    u = urlsplit(url)
    try:
        found = {a[4][0].split("%")[0] for a in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), type=socket.SOCK_STREAM)}
    except (socket.gaierror, UnicodeError):
        raise Invalid(f"{u.hostname} cannot be found from this cluster. Check the service name and project.") from None
    for a in found:
        ip = ipaddress.ip_address(a)
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if ip.is_loopback and settings.AUTH == "dev":
            continue
        ours = any(ip in n for n in settings.INTERNAL_NETWORKS if n.version == ip.version)
        private = ip.is_private and not (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved)
        if not (ours or private):
            raise Invalid(f"{u.hostname} points to {ip}, which is not an internal address. Documents must not leave the organisation.")


def make(role, d) -> Model:
    """Check what an admin typed. A blank key keeps the saved one, but only for the same address."""
    if role not in ROLES:
        raise Invalid("Unknown model role.")
    url, name = clean_url(d.get("url")), str(d.get("name") or "").strip()
    try:
        context, parallel = int(d.get("context") or 0), int(d.get("parallel") or 4)
    except (TypeError, ValueError):
        raise Invalid("Context length and parallel requests must be whole numbers.") from None
    need = {"extractor": 8000, "vision": 6000, "embedder": 256}.get(role, 2000)
    if not need <= context <= 2_000_000:
        raise Invalid(f"The {role} needs a context length of at least {need}. Enter the model's max model length.")
    if not 1 <= parallel <= 64:
        raise Invalid("Parallel requests must be between 1 and 64.")
    if not name or len(name) > 200:
        raise Invalid("Enter the model name.")
    check_internal(url)
    return Model(role, url, name, context, key_for(role, url, d), bool(d.get("no_thinking")), parallel)


def key_for(role, url, d) -> str:
    key = str(d.get("key") or "").strip()
    if key or d.get("clear_key"):
        return key
    old = get(role)
    return old.key if old and old.url == url else ""


def get(role) -> Model | None:
    with db.connect() as c:
        r = c.execute("SELECT * FROM model_settings WHERE role=%s", (role,)).fetchone()
    if r:
        try:
            key = _box().decrypt(r["key_enc"].encode()).decode() if r["key_enc"] else ""
        except InvalidToken:
            raise Invalid(f"The saved API key for the {role} cannot be read. Enter it again in Settings.") from None
        return Model(role, r["url"], r["name"], r["context"], key, r["no_thinking"], r["parallel"])
    p = f"CGS_{role.upper()}_"
    if os.getenv(p + "URL"):
        name = os.getenv(p + "MODEL", "model")
        return Model(role, clean_url(os.environ[p + "URL"]), name, int(os.getenv(p + "CONTEXT", "16384")), os.getenv(p + "KEY", ""),
                     "qwen3" in name.lower(), int(os.getenv(p + "PARALLEL", "4")))


def save(conn, m: Model, actor):
    conn.execute("""INSERT INTO model_settings VALUES(%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT(role) DO UPDATE SET url=EXCLUDED.url,name=EXCLUDED.name,
        context=EXCLUDED.context,key_enc=EXCLUDED.key_enc,no_thinking=EXCLUDED.no_thinking,parallel=EXCLUDED.parallel,updated_by=EXCLUDED.updated_by,updated_at=now()""",
        (m.role, m.url, m.name, m.context, _box().encrypt(m.key.encode()).decode() if m.key else None, m.no_thinking, m.parallel, actor))
    db.audit(conn, actor, "model settings", role=m.role, url=m.url, name=m.name, context=m.context, has_key=bool(m.key))


def missing() -> list:
    return [r for r in ROLES if r not in OPTIONAL and not get(r)]


def listing() -> list:
    out = []
    for r, about in ROLES.items():
        m = get(r)
        out.append({"role": r, "about": about, "optional": r in OPTIONAL, "set": bool(m), **({"url": m.url, "name": m.name, "context": m.context, "has_key": bool(m.key),
                    "no_thinking": m.no_thinking, "parallel": m.parallel} if m else {})})
    return out
