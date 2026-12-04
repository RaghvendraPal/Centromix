from app.credential_stores.base import StoreField, StoreSpec

from .store import VaultStore

spec = StoreSpec(
    id="vault",
    label="HashiCorp Vault (KV v2)",
    description="Credentials are stored in Vault. The Vault token itself is kept in the built-in encrypted "
                "database, because it must be available to reach Vault.",
    factory=lambda config, secrets: VaultStore(config, secrets),
    fields=(
        StoreField("address", "Vault address", required=True, env="VAULT_ADDR", help="e.g. https://vault.example.com:8200"),
        StoreField("token", "Vault token", secret=True, required=True, env="VAULT_TOKEN",
                   help="Needs create/read/update/delete on the path below (blank = keep the saved one)."),
        StoreField("mount", "KV v2 mount", default="secret", env="VAULT_MOUNT"),
        StoreField("path_prefix", "Path prefix", default="agentic-hub", env="VAULT_PATH_PREFIX"),
        StoreField("ca_cert", "CA certificate file (optional)", env="VAULT_CACERT",
                   help="Path inside the API container to the CA bundle that signed Vault's HTTPS certificate."),
        StoreField("namespace", "Namespace (Vault Enterprise, optional)", env="VAULT_NAMESPACE"),
    ),
)
