"""A small in-process fake of the Conjur REST API (just the calls the adapter uses).

It encodes the adapter authors' reading of the Conjur docs: login via /authn/{account}/{login}/authenticate (API key as
the body, base64 token with `Accept-Encoding: base64`), `Authorization: Token token="..."`, variables read/written via
/secrets/{account}/variable/{id}, and variables created/removed by loading policy (POST append, PATCH with !delete).
It is NOT Conjur: passing these tests proves the adapter's own logic, not compatibility with a real server.
"""
import base64
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote


class FakeConjur:
    def __init__(self, account="dev", login="host/agentic-hub-app", api_key="api-key-123", branch="agentic-hub",
                 can_delete=True):
        self.account, self.login, self.api_key, self.branch, self.can_delete = account, login, api_key, branch, can_delete
        self.variables: dict[str, str | None] = {}  # full id -> value (None = declared, no value yet)
        self.calls: list[tuple[str, str]] = []
        self.logins = 0
        self.tokens: set[str] = set()
        self._server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def expire_tokens(self):
        self.tokens.clear()

    def start(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _reply(self, code, body="", ctype="text/plain"):
                data = body.encode() if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n).decode() if n else ""
                method, path = self.command, self.path
                fake.calls.append((method, path))
                m = re.match(r"^/authn/([^/]+)/([^/]+)/authenticate$", path)
                if m and method == "POST":
                    if unquote(m[1]) != fake.account or unquote(m[2]) != fake.login or body != fake.api_key:
                        return self._reply(401, "")
                    fake.logins += 1
                    raw = json.dumps({"protected": "p", "payload": uuid.uuid4().hex, "signature": "s"})
                    tok = base64.b64encode(raw.encode()).decode()
                    fake.tokens.add(tok)
                    if "base64" in (self.headers.get("Accept-Encoding") or ""):
                        return self._reply(200, tok)
                    return self._reply(200, raw, "application/json")
                t = re.match(r'^Token token="(.+)"$', self.headers.get("Authorization") or "")
                if not t or t[1] not in fake.tokens:
                    return self._reply(401, "")
                m = re.match(r"^/secrets/([^/]+)/variable/(.+)$", path)
                if m:
                    vid = unquote(m[2])
                    if method == "GET":
                        if fake.variables.get(vid) is None:
                            return self._reply(404, "")
                        return self._reply(200, fake.variables[vid])
                    if method == "POST":
                        if vid not in fake.variables:
                            return self._reply(404, "")
                        fake.variables[vid] = body
                        return self._reply(201, "")
                m = re.match(r"^/policies/([^/]+)/policy/(.+)$", path)
                if m:
                    branch = unquote(m[2])
                    if branch != fake.branch:
                        return self._reply(404, "")
                    if method == "POST":  # append: creates only
                        for rel in re.findall(r"!variable\s*\n\s*id:\s*(\S+)", body):
                            fake.variables.setdefault(f"{branch}/{rel}", None)
                        return self._reply(201, "{}", "application/json")
                    if method == "PATCH":  # modify: may delete
                        if not fake.can_delete:
                            return self._reply(403, "")
                        for rel in re.findall(r"!delete\s*\n\s*record:\s*!variable\s+(\S+)", body):
                            fake.variables.pop(f"{branch}/{rel}", None)
                        return self._reply(201, "{}", "application/json")
                return self._reply(404, "")

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _handle

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
