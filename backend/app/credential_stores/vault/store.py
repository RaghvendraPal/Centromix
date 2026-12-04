import httpx

from app.credential_stores.base import CredentialStore, StoreError, check_http_url, tls_verify


class VaultStore(CredentialStore):
    """HashiCorp Vault KV version 2 over its HTTP API."""

    def __init__(self, config: dict, secrets: dict):
        addr = check_http_url(config.get("address"), "Vault address")
        self.verify = tls_verify(config.get("ca_cert"))
        self.addr = addr
        self.mount = (config.get("mount") or "secret").strip("/")
        self.prefix = (config.get("path_prefix") or "agentic-hub").strip("/")
        self.headers = {"X-Vault-Token": secrets["token"]}
        if config.get("namespace"):
            self.headers["X-Vault-Namespace"] = config["namespace"]

    def _url(self, kind: str, ref: str) -> str:
        return f"{self.addr}/v1/{self.mount}/{kind}/{self.prefix}/{ref}"

    def _req(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            r = httpx.request(method, url, headers=self.headers, timeout=10, verify=self.verify, **kw)
        except httpx.HTTPError as e:
            raise StoreError(f"cannot reach Vault at {self.addr}: {type(e).__name__}") from e
        if r.status_code == 403:
            raise StoreError("Vault denied access (403): check the token and its policy for this mount/path")
        if r.status_code >= 400 and r.status_code != 404:
            try:
                errs = "; ".join(r.json().get("errors", []))
            except ValueError:
                errs = ""
            raise StoreError(f"Vault error {r.status_code}: {errs or r.text[:150]}")
        return r

    def get(self, ref):
        r = self._req("GET", self._url("data", ref))
        return r.json()["data"]["data"] if r.status_code == 200 else {}

    def put(self, ref, data):
        if not data:
            return self.delete(ref)
        self._req("POST", self._url("data", ref), json={"data": data})

    def delete(self, ref):
        self._req("DELETE", self._url("metadata", ref))  # removes every version, not just the latest

    def renew(self):
        """Keep a periodic app token alive. Non-renewable tokens (e.g. root) are left alone."""
        r = httpx.post(f"{self.addr}/v1/auth/token/renew-self", headers=self.headers, timeout=10, verify=self.verify)
        if r.status_code >= 500:
            raise StoreError(f"Vault error {r.status_code} while renewing the token")

    def check(self):
        self._req("GET", f"{self.addr}/v1/auth/token/lookup-self")  # token valid?
        super().check()  # mount exists and the token can write/read/delete under the prefix
