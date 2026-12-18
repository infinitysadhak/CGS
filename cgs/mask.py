"""Removes credentials before any text is stored. IP addresses and FQDNs stay."""
import re

HIDDEN = "[MASKED]"
_WORDS = (r"pass(?:word|wd|phrase)|pwd|secret|shared[ _-]?secret|api[ _-]?key|access[ _-]?key|secret[ _-]?key|"
          r"private[ _-]?key|client[ _-]?secret|auth[ _-]?key|priv[ _-]?key|encryption[ _-]?key|token|"
          r"community(?:[ _-]?string)?|credentials?|psk|pre[ _-]?shared[ _-]?key")
KEY = re.compile(rf"(?:^|[^a-z])(?:{_WORDS})(?:$|[^a-z])", re.I)
_PAIR = re.compile(rf"((?:\b|_)(?:{_WORDS})[\"']?\s*(?:[:=]|\bis\b)\s*)(\"[^\"\n]+\"|'[^'\n]+'|[^\s,;|<]+)", re.I)
_CLI = re.compile(r"(\b(?:password|secret|community)\s+(?:[057]\s+)?)(?!(?:is|for|and|or|to|the|of|must|should|policy|will|in|on|rotation|change)\b)(\S*[\d$!@#%^&*]\S*)", re.I)
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)
_URL = re.compile(r"(\w+://[^\s:/@]+:)([^\s@/]+)(@)")
_JWT = re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}")


def text(s: str) -> tuple[str, int]:
    total = 0
    for rx, rep in ((_PEM, HIDDEN), (_JWT, HIDDEN), (_URL, rf"\1{HIDDEN}\3"), (_PAIR, rf"\1{HIDDEN}"), (_CLI, rf"\1{HIDDEN}")):
        s, n = rx.subn(lambda m, r=rep: m.group(0) if HIDDEN in m.group(0) else m.expand(r), s)
        total += n
    return s, total


def is_secret_name(name: str) -> bool:
    # camelCase and dotted names are split so "sharedSecret" and "db.password" both match
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name)).replace(".", " . ")
    return bool(KEY.search(spaced))
