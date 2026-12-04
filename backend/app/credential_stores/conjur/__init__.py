from app.credential_stores.base import StoreField, StoreSpec

from .store import ConjurStore

spec = StoreSpec(
    id="conjur",
    label="CyberArk Conjur",
    description="Credentials are stored as JSON in Conjur variables under a policy branch. The app logs in with a "
                "host or user API key, which is kept in the built-in encrypted database. Conjur Cloud and the JWT, "
                "IAM and Kubernetes authenticators are not supported yet.",
    factory=lambda config, secrets: ConjurStore(config, secrets),
    fields=(
        StoreField("url", "Conjur URL", required=True, env="CONJUR_APPLIANCE_URL",
                   help="e.g. https://conjur.example.com"),
        StoreField("account", "Account", required=True, env="CONJUR_ACCOUNT"),
        StoreField("login", "Login", required=True, env="CONJUR_AUTHN_LOGIN",
                   help="For an app use host/<host-id>, for a user the user name."),
        StoreField("api_key", "API key", secret=True, required=True, env="CONJUR_AUTHN_API_KEY",
                   help="API key of that host or user (blank = keep the saved one)."),
        StoreField("policy_branch", "Policy branch", default="agentic-hub", env="CONJUR_POLICY_BRANCH",
                   help="An existing policy that holds the variables. The login needs create/update on it."),
        StoreField("create_variables", "Create variables automatically", kind="bool", default="true",
                   help="Declare missing variables by loading policy. Turn off if your admins provision them."),
        StoreField("authn", "Authenticator path", default="authn",
                   help="`authn` for API-key login, or e.g. `authn-ldap/my-service`."),
        StoreField("ca_cert", "CA certificate file (optional)", env="CONJUR_CERT_FILE",
                   help="Path inside the API container to the CA bundle that signed Conjur's certificate."),
    ),
)
