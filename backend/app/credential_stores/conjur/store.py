import base64
import json
import re
import time
from urllib.parse import quote

import httpx

from app.credential_stores.base import CredentialStore, StoreError, check_http_url, tls_verify

TOKEN_TTL = 300  # seconds. Conjur access tokens last 8 minutes; refresh well before that
PROBE_TTL = 300  # a successful write/read/delete probe is remembered this long (health checks stay cheap)
SAFE_REF = re.compile(r"^[A-Za-z0-9_./-]+$")


class ConjurStore(CredentialStore):
    """CyberArk Conjur (OSS / Enterprise) over its REST API, authenticating with a host or user API key.

    One Conjur *variable* per credential reference, holding the credential set as JSON:
        <policy_branch>/<ref>        e.g. agentic-hub/plugin/webex
    Variables are created (and removed) by loading small policy documents into `policy_branch`
    (append for create, modify with `!delete` for removal). Never `PUT` (that would replace the whole branch).
    Not supported: Conjur Cloud / Secrets Manager SaaS and the JWT, IAM or Kubernetes authenticators.
    """

    def __init__(self, config: dict, secrets: dict):
        self.url = check_http_url(config.get("url"), "Conjur URL")
        self.account = (config.get("account") or "").strip()
        self.login = (config.get("login") or "").strip()
        self.api_key = secrets.get("api_key") or ""
        self.branch = (config.get("policy_branch") or "agentic-hub").strip().strip("/")
        self.authn = (config.get("authn") or "authn").strip().strip("/")
        self.create_variables = str(config.get("create_variables", "true")).lower() != "false"
        self.verify = tls_verify(config.get("ca_cert"))
        if not (self.account and self.login and self.api_key):
            raise StoreError("account, login and API key are required")
        self._token: str | None = None
        self._token_until = 0.0
        self._probe_ok_until = 0.0

    # ---- HTTP plumbing --------------------------------------------------------------
    def _send(self, method: str, path: str, *, content: str | None = None, headers: dict | None = None) -> httpx.Response:
        try:
            return httpx.request(method, f"{self.url}{path}", content=content, headers=headers, timeout=10,
                                 verify=self.verify)
        except httpx.HTTPError as e:
            raise StoreError(f"cannot reach Conjur at {self.url}: {type(e).__name__}") from e

    def _auth_header(self) -> dict:
        if not self._token or time.monotonic() >= self._token_until:
            path = f"/{self.authn}/{quote(self.account, safe='')}/{quote(self.login, safe='')}/authenticate"
            r = self._send("POST", path, content=self.api_key,
                           headers={"Accept-Encoding": "base64", "Content-Type": "text/plain"})
            if r.status_code == 401:
                raise StoreError("Conjur rejected the login or API key (401)")
            if r.status_code == 404:
                raise StoreError("Conjur account, login or authenticator not found (404): check account, login and authn path")
            if r.status_code >= 400:
                raise StoreError(f"Conjur authentication failed ({r.status_code})")
            body = r.content.strip()
            # with `Accept-Encoding: base64` the body is already base64; otherwise it is the raw JSON token
            self._token = (base64.b64encode(body) if body.startswith(b"{") else body).decode()
            self._token_until = time.monotonic() + TOKEN_TTL
        return {"Authorization": f'Token token="{self._token}"'}

    def _call(self, method: str, path: str, content: str | None = None, content_type: str = "text/plain") -> httpx.Response:
        for attempt in (1, 2):
            r = self._send(method, path, content=content, headers={**self._auth_header(), "Content-Type": content_type})
            if r.status_code == 401 and attempt == 1:  # token expired early: log in again once
                self._token = None
                continue
            return r
        return r

    def _vid(self, ref: str) -> str:
        if not SAFE_REF.match(ref):
            raise StoreError(f"unsupported credential reference: {ref!r}")
        return f"{self.branch}/{ref}"

    def _secret_path(self, ref: str) -> str:
        return f"/secrets/{quote(self.account, safe='')}/variable/{quote(self._vid(ref), safe='')}"

    def _policy_path(self) -> str:
        return f"/policies/{quote(self.account, safe='')}/policy/{quote(self.branch, safe='')}"

    def _denied(self, what: str) -> StoreError:
        return StoreError(f"Conjur denied access (403) to {what}: the login needs the matching privilege "
                          f"(see conjur/agentic-hub-policy.yml)")

    # ---- CredentialStore ------------------------------------------------------------
    def get(self, ref):
        r = self._call("GET", self._secret_path(ref))
        if r.status_code == 404:
            return {}  # variable missing or has no value yet
        if r.status_code == 403:
            raise self._denied(f"variable {self._vid(ref)}")
        if r.status_code >= 400:
            raise StoreError(f"Conjur error {r.status_code} reading {self._vid(ref)}")
        try:
            data = json.loads(r.text)
        except ValueError:
            raise StoreError(f"variable {self._vid(ref)} does not hold JSON (was it edited outside the app?)") from None
        if not isinstance(data, dict):
            raise StoreError(f"variable {self._vid(ref)} does not hold a credential set")
        return {str(k): str(v) for k, v in data.items()}

    def _set(self, ref: str, value: str) -> httpx.Response:
        return self._call("POST", self._secret_path(ref), content=value)

    def _create_variable(self, ref: str) -> None:
        r = self._call("POST", self._policy_path(), content=f"- !variable\n  id: {ref}\n", content_type="application/x-yaml")
        if r.status_code == 404:
            raise StoreError(f"policy branch '{self.branch}' not found in account '{self.account}': create it first "
                             f"(see conjur/agentic-hub-policy.yml)")
        if r.status_code == 403:
            raise self._denied(f"policy branch '{self.branch}' (needed to create variables)")
        if r.status_code >= 400:
            raise StoreError(f"Conjur error {r.status_code} creating variable {self._vid(ref)}")

    def put(self, ref, data):
        if not data:
            return self.delete(ref)
        value = json.dumps(data, sort_keys=True)
        r = self._set(ref, value)
        if r.status_code == 404:  # the variable is not declared yet
            if not self.create_variables:
                raise StoreError(f"variable {self._vid(ref)} does not exist and automatic creation is off: "
                                 f"ask your Conjur admin to declare it")
            self._create_variable(ref)
            r = self._set(ref, value)
        if r.status_code == 403:
            raise self._denied(f"variable {self._vid(ref)}")
        if r.status_code >= 400:
            raise StoreError(f"Conjur error {r.status_code} writing {self._vid(ref)}")

    def delete(self, ref):
        r = self._call("PATCH", self._policy_path(), content=f"- !delete\n  record: !variable {ref}\n",
                       content_type="application/x-yaml")
        if r.status_code in (200, 201, 404):
            return  # removed, or it never existed
        if r.status_code == 403:
            # Not allowed to remove variables: neutralize the value so no credential is left behind.
            blank = self._set(ref, "{}")
            if blank.status_code in (200, 201, 404):
                return
            raise self._denied(f"variable {self._vid(ref)}")
        raise StoreError(f"Conjur error {r.status_code} deleting {self._vid(ref)}")

    def check(self):
        self._auth_header()  # login and API key are valid
        if time.monotonic() < self._probe_ok_until:
            return
        super().check()  # write, read back and delete a probe variable
        self._probe_ok_until = time.monotonic() + PROBE_TTL
