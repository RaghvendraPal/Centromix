"""Guardrail between the hub and any language model: sensitive values are masked in everything sent to a model (and in what comes
back), whichever provider is used. It is the single chokepoint: llm.step and llm.complete call it, and every model call in the
hub (chat, routing, summaries, attention reasons) goes through those two.

Two layers:
  1. the hub's own stored secrets (plugin secrets, LLM keys): any occurrence of the exact value is masked;
  2. patterns for credentials that people paste into tickets and messages: tokens, keys, private keys, JWTs, Authorization
     headers, passwords in `name=value` pairs, passwords inside URLs, payment card numbers (Luhn-checked) and US SSNs.
Email addresses can be masked too (off by default). This lowers the risk, it does not remove it: free text can always hold
something sensitive that no pattern recognises. Only counts are ever logged, never values."""
import asyncio
import logging
import re
import time
from contextvars import ContextVar
from typing import Any

log = logging.getLogger(__name__)
SKIP_KEYS = {"id", "tool_use_id", "name", "type", "role"}  # structure, not content
MIN_SECRET = 8  # shorter stored secrets are not masked by value (too many false hits)
REFRESH_SECONDS = 120

REVERSIBLE = {"url": "URL", "hostname": "HOST", "ip-address": "IP", "username": "USER", "ssh": "SSH", "email": "MAIL", "person": "PERSON"}  # kinds the hub swaps back locally
PLACEHOLDER = re.compile(r"\[(URL|HOST|IP|USER|SSH|MAIL|PERSON)_(\d+)\]")
POLICIES = ("strict", "mask", "withhold")  # per integration: strict (default) | secrets and network details only | send nothing
DEFAULT_POLICY = "strict"
_counter: ContextVar[list[int]] = ContextVar("guard_counter", default=[0])
_withheld: ContextVar[list[str]] = ContextVar("guard_withheld", default=[])
_vault: ContextVar[dict | None] = ContextVar("guard_vault", default=None)


def _vault_now() -> dict:
    v = _vault.get()
    if v is None:
        v = {"fwd": {}, "rev": {}, "n": {}}
        _vault.set(v)
    return v


def _alias(kind: str, original: str) -> str:
    """The same original always gets the same placeholder within a request, so the model can still tell two hosts apart."""
    v = _vault_now()
    key = (kind, original)
    if key not in v["fwd"]:
        v["n"][kind] = v["n"].get(kind, 0) + 1
        ph = f"[{REVERSIBLE[kind]}_{v['n'][kind]}]"
        v["fwd"][key] = ph
        v["rev"][ph] = original
    return v["fwd"][key]


def restore(obj: Any) -> Any:
    """Put the real URLs, hosts, IPs and usernames back into what the model returned (answer text and tool-call arguments), locally.
    Placeholders the hub did not create are left alone. Secrets are never restored."""
    v = _vault.get()
    if not v or not v["rev"]:
        return obj
    if isinstance(obj, str):
        return PLACEHOLDER.sub(lambda m: v["rev"].get(m.group(0), m.group(0)), obj)
    if isinstance(obj, list):
        return [restore(x) for x in obj]
    if isinstance(obj, dict):
        return {k: (x if k in SKIP_KEYS else restore(x)) for k, x in obj.items()}
    return obj


def begin() -> None:
    """Start counting for one request (children of the request's tasks share the same counter)."""
    _counter.set([0])
    _withheld.set([])
    _vault.set({"fwd": {}, "rev": {}, "n": {}})


def total() -> int:
    return _counter.get()[0]


def withheld() -> list[str]:
    """Names of the integrations whose content was kept from the model during this request."""
    return list(dict.fromkeys(_withheld.get()))


def _bump(n: int = 1) -> None:
    _counter.get()[0] += n


def _tag(kind: str) -> str:
    return f"[REDACTED:{kind}]"


def _luhn(digits: str) -> bool:
    s, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        s += d
        alt = not alt
    return s % 10 == 0


def _secret_like(v: str) -> bool:
    """A value that looks like a credential, not a word: it has a digit or symbol, or mixed upper and lower case."""
    return not v.startswith(("[REDACTED", "${", "<", "{{")) and (
        bool(re.search(r"[\d_\-+/=!@#$%^&*]", v)) or (v != v.lower() and v != v.upper()))


SIMPLE = (  # (kind, pattern)
    ("private-key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)")),
    ("ssh-key", re.compile(r"PuTTY-User-Key-File-\d+:[\s\S]*?(?:Private-MAC:\s*\S+|\Z)")),
    ("ssh-key", re.compile(r"-----BEGIN (?:SSH2 PUBLIC KEY|OPENSSH PUBLIC KEY|PUBLIC KEY|RSA PUBLIC KEY|CERTIFICATE|CERTIFICATE REQUEST)-----[\s\S]*?(?:-----END [A-Z0-9 ]+-----|\Z)")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[A-Z0-9]{16}\b")),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("api-key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("atlassian-token", re.compile(r"\bATATT[A-Za-z0-9_=+/-]{30,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("url-credentials", re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)")),
    ("ssn", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")),
)
AUTH = re.compile(r"(?i)\b(bearer|basic)(\s+)([A-Za-z0-9._~+/=-]{16,})")
PAIR = re.compile(r"(?i)\b([a-z0-9_.-]*(?:pass(?:word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)[a-z0-9_.-]*)"
                  r"([\"']?)(\s*[:=]\s*|\s+is\s+)([\"']?)([^\s\"',;]{8,})\4")
# any password, whatever it looks like: after a password-type name and ":" or "=", every value is masked (after "is", only credential-looking ones)
PASSWORD = re.compile(r"(?i)\b([a-z0-9_.-]*(?:pass(?:word|wd|code)?|pwd|passphrase)[a-z0-9_.-]*)([\"']?\s*[:=]\s*[\"']?)([^\s\"',;]{3,})")
PASSWORD_IS = re.compile(r"(?i)\b(pass(?:word|wd|code)?|pwd|pin)(\s+is\s+)([\"']?)([^\s\"',;]{4,})\3")
USERNAME = re.compile(r"(?i)\b((?:user[_-]?name|user[_-]?id|login[_-]?name|logon[_-]?name|account[_-]?name|uname|uid)[\"']?\s*[:=]\s*[\"']?)([A-Za-z0-9][A-Za-z0-9._@\\-]{2,})")
USER_EQ = re.compile(r"(?i)\b(user[\"']?\s*=\s*[\"']?)([A-Za-z0-9][A-Za-z0-9._@\\-]{2,})")
USER_IS = re.compile(r"(?i)\b(user(?:name)?\s+is\s+)([A-Za-z0-9][A-Za-z0-9._@\\-]{2,})")
URL = re.compile(r"(?i)\b(?:https?|ftp|ftps|sftp|ssh|git|ws|wss|s3|smb|ldaps?|rdp|jdbc:[a-z0-9]+|postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?)://(?:\[REDACTED:[a-z-]+\]@)?[^\s<>\"'`)\]}]+")
FILE_EXT = {"py", "js", "ts", "tsx", "jsx", "md", "txt", "json", "yaml", "yml", "java", "go", "rs", "c", "h", "cpp", "hpp", "sh", "html", "css", "xml", "toml", "ini", "cfg", "log",
            "sql", "csv", "png", "jpg", "jpeg", "gif", "svg", "pdf", "zip", "gz", "tar", "doc", "docx", "xls", "xlsx", "pptx", "rb", "php", "swift", "kt", "tf", "lock", "env",
            "conf", "properties", "gradle", "bat", "ps1", "pyc", "so", "dll", "exe", "bin", "dat", "tmp", "bak", "mjs", "cjs", "vue", "scss", "less", "ipynb", "whl", "jar", "war"}
HOSTNAME = re.compile(r"(?i)(?<![\w@/.-])((?=[a-z0-9-]*[a-z])[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\.([a-z]{2,24}))(?![\w-])")
HOST_KEY = re.compile(r"(?i)\b((?:host(?:name)?|server|node|machine|fqdn|endpoint|vm|instance)[\"']?\s*[:=]\s*[\"']?)([A-Za-z0-9][A-Za-z0-9._-]{1,62})")
SSH_TOKEN = re.compile(r"[A-Za-z0-9._-]{1,64}@[A-Za-z0-9][A-Za-z0-9.-]*(?::[\w./~-]*)?")
SSH_CMD = re.compile(r"(?i)\b(?:ssh|scp|sftp|rsync|mosh|ssh-copy-id)\b")
SCP_URL = re.compile(r"\b[A-Za-z0-9._-]{1,64}@[A-Za-z0-9][A-Za-z0-9.-]*:[\w./~-]+")  # git@host:org/repo.git
SSH_KEY_PATH = re.compile(r"(?i)(?:~|/[\w.-]+)*/\.ssh/[\w./-]*|\b[\w.-]+\.(?:pem|ppk)\b|\bid_(?:rsa|ed25519|ecdsa|dsa)(?:\.pub)?\b|\b(?:known_hosts|authorized_keys)\b")
SSH_PUBKEY = re.compile(r"\b(?:(?:ssh-(?:rsa|ed25519|dss)|ecdsa-sha2-[a-z0-9]+|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com)(?:-cert-v01@openssh\.com)?\s+)?"
                        r"AAAA[A-Za-z0-9+/]{40,}={0,3}(?:[ \t]+[^\s]+@[^\s]+)?")  # every SSH public key blob (any key type) starts with AAAA
SSH_FINGERPRINT = re.compile(r"\bSHA256:[A-Za-z0-9+/]{43}=?|\b(?:[0-9a-f]{2}:){15}[0-9a-f]{2}\b", re.I)
UID_NAME = re.compile(r"(?i)\b((?:uid|gid)=\d+)\(([^)\s]{2,})\)")
IPV6 = re.compile(r"(?i)(?<![\w:])(?:(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}|(?:[0-9a-f]{1,4}:){1,6}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,5})?|::(?:[0-9a-f]{1,4}:){0,5}[0-9a-f]{1,4})(?![\w:])")
CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE = re.compile(r"(?<![\w.])\+?\d[\d ().-]{7,}\d(?![\w])")
IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")

_known: list[str] = []
_pnames: dict[str, str] = {}  # integration id -> the name shown to people
_policy: dict[str, str] = {}
_terms: list[str] = []
_loaded = 0.0


def _collect_known() -> list[str]:
    """Every secret value the hub stores: plugin secrets, LLM provider keys and secret settings (best effort, cached)."""
    from . import llm, runtime_settings as rs, secret_store
    from .db import SessionLocal
    from .models import Plugin
    from ..llm_providers import all_specs

    found: set[str] = set()
    try:
        with SessionLocal() as db:
            ids = [p.id for p in db.query(Plugin).all()]
        for pid in ids:
            try:
                found.update(v for v in secret_store.get(secret_store.PLUGIN_REF.format(pid)).values() if isinstance(v, str))
            except Exception:  # noqa: BLE001
                continue
        for key, meta in rs.SCHEMA.items():
            if meta.get("secret") and isinstance(rs.get(key), str):
                found.add(rs.get(key))
        for pid in list(all_specs()):
            try:
                spec_vals = llm.saved_values(pid)
                found.update(v for k, v in spec_vals.items() if isinstance(v, str) and re.search(r"key|secret|token|password", k, re.I))
            except Exception:  # noqa: BLE001
                continue
    except Exception as e:  # noqa: BLE001  the pattern layer still works
        log.warning("guard: could not read the stored secrets (%s)", type(e).__name__)
    return sorted((v for v in found if len(v) >= MIN_SECRET), key=len, reverse=True)


def _collect_policy() -> tuple[dict[str, str], dict[str, str]]:
    from .db import SessionLocal
    from .models import Plugin

    try:
        with SessionLocal() as db:
            rows = db.query(Plugin).all()
        return ({p.id: (p.config or {}).get("model_data") for p in rows if (p.config or {}).get("model_data") in POLICIES},
                {p.id: p.name.split(" (")[0] for p in rows})
    except Exception:  # noqa: BLE001
        return {}, {}


def _collect_terms() -> list[str]:
    from .runtime_settings import rt

    raw = rt.llm_custom_terms or ""
    return sorted({t.strip() for t in re.split(r"[;\n]", raw) if len(t.strip()) >= 3}, key=len, reverse=True)


async def refresh(force: bool = False) -> None:
    """Reload the stored secret values off the event loop when the cache is older than two minutes."""
    global _known, _policy, _pnames, _terms, _loaded
    if force or time.monotonic() - _loaded > REFRESH_SECONDS:
        _known = await asyncio.to_thread(_collect_known)
        _policy, _pnames = await asyncio.to_thread(_collect_policy)
        _terms = _collect_terms()
        _loaded = time.monotonic()


# ---- people's names: learned from the fields integrations put them in, then masked wherever they appear --------------------------
PERSON_KEYS = {"display_name", "displayname", "persondisplayname", "person_name", "full_name", "fullname", "real_name", "realname", "author", "assignee",
               "reporter", "creator", "owner", "sender", "by", "from", "host", "participants", "attendees", "requester", "reviewer", "reviewers", "user",
               "login", "lead", "approver", "committer", "mentioned", "watchers"}
ID_MARKERS = {"email", "emailaddress", "email_address", "personemail", "account_id", "accountid", "personid", "person_id", "login"}
NAME_FIELDS = {"display_name", "displayname", "name", "full_name", "fullname", "persondisplayname", "real_name", "realname", "login", "username"}
NOT_NAMES = {"me", "none", "null", "unknown", "admin", "system", "bot", "user", "you", "n/a", "unassigned", "anonymous", "true", "false", "nobody"}


def _name_ok(v: str) -> bool:
    v = v.strip()
    return (2 <= len(v) <= 60 and any(c.isalpha() for c in v) and "@" not in v and "://" not in v and "\n" not in v
            and v.lower() not in NOT_NAMES and not v.lower().startswith("[redacted"))


def _people(obj: Any, key: str = "", out: dict | None = None) -> dict:
    """Names in the fields that hold a person (an assignee, a comment author, a sender, a participant, a meeting host), in the order they
    appear, so the placeholder numbers are the same every time the same conversation is sent."""
    out = {} if out is None else out
    k = key.lower()
    if isinstance(obj, dict):
        marker = any(x.lower() in ID_MARKERS for x in obj)
        for kk, v in obj.items():
            lk = kk.lower()
            if isinstance(v, str):
                if (lk in PERSON_KEYS or (lk in NAME_FIELDS and (marker or k in PERSON_KEYS))) and _name_ok(v):
                    out[v.strip()] = None
            else:
                _people(v, kk, out)
    elif isinstance(obj, list):
        for x in obj:
            if isinstance(x, str) and k in PERSON_KEYS:
                if _name_ok(x):
                    out[x.strip()] = None
            else:
                _people(x, key, out)
    return out


def _names_on() -> bool:
    from .runtime_settings import rt

    return bool(rt.llm_redaction and rt.llm_mask_names)


def learn_people(text: str) -> None:
    """Remember the names an integration's result holds (it must be JSON; plain text names nothing)."""
    if not _names_on() or not text or text[0] not in "[{":
        return
    try:
        import json as _json

        found = _people(_json.loads(text))
    except ValueError:
        return
    for name in found:
        _alias("person", name)


def _mask_people(text: str, n_hit) -> str:
    v = _vault.get()
    if not v:
        return text
    people = sorted((o for (k, o) in v["fwd"] if k == "person"), key=len, reverse=True)
    for name in people:
        text = re.sub(rf"(?<![\w]){re.escape(name)}(?![\w])", lambda m, nm=name: (n_hit(), _alias("person", nm))[1], text, flags=re.I)
    return text


def _network_on() -> bool:
    from .runtime_settings import rt

    return bool(rt.llm_mask_network)


def redact_text(text: str, emails: bool = False, strict: bool = False, network: bool | None = None) -> tuple[str, int]:
    """(masked text, number of values masked). `strict` also masks phone numbers and IP addresses, and email addresses."""
    n = 0
    net = _network_on() if network is None else network

    def swap(kind: str):
        def f(m: re.Match, group: int = 0) -> str:
            nonlocal n
            n += 1
            return _alias(kind, m.group(group)) if kind in REVERSIBLE else _tag(kind)
        return f

    for value in _known:
        if value in text:
            n += text.count(value)
            text = text.replace(value, _tag("stored-secret"))
    if _names_on():
        def hit() -> None:
            nonlocal n
            n += 1

        text = _mask_people(text, hit)
    for term in _terms:  # the administrator's own list: project code names, customers, anything the patterns cannot know
        hit = re.compile(re.escape(term), re.I)
        text = hit.sub(swap("custom"), text)
    for kind, pat in SIMPLE:
        text = pat.sub(swap(kind), text)
    def auth(m: re.Match) -> str:
        v = m.group(3)
        if not (re.search(r"\d", v) or (v != v.lower() and v != v.upper())):  # "basic authentication/authorization" is prose
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}{swap('credential')(m)}"

    text = AUTH.sub(auth, text)

    def pair(m: re.Match) -> str:
        nonlocal n
        if not _secret_like(m.group(5)):
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)}{m.group(3)}{m.group(4)}{_tag('credential')}{m.group(4)}"

    text = PAIR.sub(pair, text)

    def password(m: re.Match) -> str:
        nonlocal n
        if m.group(3).startswith(("[REDACTED", "${", "<", "{{")):
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)}{_tag('password')}"

    text = PASSWORD.sub(password, text)

    def password_is(m: re.Match) -> str:
        nonlocal n
        if not _secret_like(m.group(4)):
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)}{m.group(3)}{_tag('password')}{m.group(3)}"

    text = PASSWORD_IS.sub(password_is, text)

    def user(m: re.Match) -> str:
        nonlocal n
        if m.group(2).startswith("REDACTED"):
            return m.group(0)
        n += 1
        return f"{m.group(1)}{_alias('username', m.group(2))}"

    def uid_name(m: re.Match) -> str:
        nonlocal n
        n += 1
        return f"{m.group(1)}({_alias('username', m.group(2))})"

    text = UID_NAME.sub(uid_name, text)
    for pat in (USERNAME, USER_EQ, USER_IS):
        text = pat.sub(user, text)
    if net:
        text = _network(text, swap)

    def card(m: re.Match) -> str:
        nonlocal n
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            n += 1
            return _tag("card-number")
        return m.group(0)

    text = CARD.sub(card, text)
    if emails or strict:
        text = EMAIL.sub(swap("email"), text)
    if strict:
        text = PHONE.sub(lambda m: swap("phone")(m) if 9 <= len(re.sub(r"\D", "", m.group(0))) <= 15 and not re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", m.group(0)) else m.group(0), text)
    return text, n


def _network(text: str, swap) -> str:
    """SSH details, URLs, hostnames and IP addresses: replaced by placeholders the hub swaps back locally. SSH keys, key paths and
    fingerprints are replaced for good."""
    text = SSH_PUBKEY.sub(swap("ssh-key"), text)
    text = SSH_FINGERPRINT.sub(swap("ssh-fingerprint"), text)
    text = SSH_KEY_PATH.sub(swap("ssh-key-path"), text)
    text = SCP_URL.sub(swap("ssh"), text)

    def ssh_target(m: re.Match) -> str:  # user@host after ssh / scp / rsync on the same line
        line = m.string[:m.start()].rsplit("\n", 1)[-1]
        return swap("ssh")(m) if SSH_CMD.search(line) else m.group(0)

    text = SSH_TOKEN.sub(ssh_target, text)
    text = URL.sub(swap("url"), text)
    text = HOST_KEY.sub(lambda m: f"{m.group(1)}{swap('hostname')(m, 2)}" if not m.group(2).startswith("[") else m.group(0), text)
    text = HOSTNAME.sub(lambda m: m.group(0) if m.group(2).lower() in FILE_EXT or re.fullmatch(r"[\d.]+", m.group(1)) else swap("hostname")(m), text)
    text = IPV4.sub(swap("ip-address"), text)
    return IPV6.sub(swap("ip-address"), text)


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _apply_source(source: str, content: Any) -> Any:
    name = _pnames.get(source, source)
    if isinstance(content, str):
        return for_model(source, name, content)
    if isinstance(content, list):
        return [{**b, "text": for_model(source, name, b["text"])} if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) else b
                for b in content]
    return content


def prepare(messages: list[dict]) -> list[dict]:
    """The conversation as the model may see it. Each tool result carries the integration it came from (`source`): what the model may see
    of that integration (strict masking, or nothing) is applied here, every time the conversation is sent, and the people it names are
    learned first so their names are masked everywhere, even in what the user typed earlier."""
    from .runtime_settings import rt

    def strip(m: dict) -> dict:
        if not isinstance(m.get("content"), list):
            return m
        return {**m, "content": [{k: v for k, v in b.items() if k != "source"} if isinstance(b, dict) and b.get("type") == "tool_result" else b for b in m["content"]]}

    if not rt.llm_redaction:
        return [strip(m) for m in messages]
    for m in messages:  # first pass: learn the names
        if isinstance(m.get("content"), list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("source") and policy(b["source"]) != "withhold":
                    learn_people(_text_of(b.get("content")))
    out = []
    for m in messages:
        if isinstance(m.get("content"), list):
            blocks = []
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("source"):
                    b = {**b, "content": _apply_source(b["source"], b.get("content"))}
                blocks.append(b)
            m = {**m, "content": blocks}
        out.append(strip(m))
    return clean(out)


def clean(obj: Any, emails: bool | None = None) -> Any:
    """The same structure with every string masked (structure keys such as ids and names are left alone)."""
    from .runtime_settings import rt

    if not rt.llm_redaction:
        return obj
    em = rt.llm_redact_emails if emails is None else emails
    return _walk(obj, em)


def _walk(o: Any, em: bool) -> Any:
    if isinstance(o, str):
        out, n = redact_text(o, em)
        if n:
            _bump(n)
        return out
    if isinstance(o, list):
        return [_walk(x, em) for x in o]
    if isinstance(o, dict):
        return {k: (v if k in SKIP_KEYS else _walk(v, em)) for k, v in o.items()}
    return o


def policy(plugin_id: str) -> str:
    return _policy.get(plugin_id, DEFAULT_POLICY)


def for_model(plugin_id: str, name: str, text: str) -> str:
    """Content an integration returned, as the model may see it: withheld, masked strictly (the default: also emails and phone numbers),
    or left to the model call's own masking. Used where the content first enters a conversation or a summary."""
    mode = policy(plugin_id)
    if mode != "withhold":
        learn_people(text)
    if mode == "withhold":
        _withheld.get().append(name)
        return f"[The content of {name} is not sent to the language model: the administrator's data policy for this integration is 'send nothing'.]"
    if mode == "strict" and text:
        out, n = redact_text(text, strict=True)
        _bump(n)
        return out
    return text


def allowed(plugin_id: str) -> bool:
    return policy(plugin_id) != "withhold"
