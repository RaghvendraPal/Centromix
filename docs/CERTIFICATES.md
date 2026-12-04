# Certificates: enabling HTTPS / TLS, generating fresh certificates, verifying them

The whole stack speaks TLS. Nothing here needs a public certificate: `just deploy` creates a **private CA** and one **server
certificate** signed by it, and the same certificate is used by the web entry point (nginx) and by Vault.

```
                 certs/ca/ca.key  (private, mode 700, NEVER mounted into a container)
                        |  signs
 certs/ca/ca.crt  ---- issues ----> certs/server/server.crt + server.key   (EC P-256, valid 397 days)
   (your browser/OS trusts this)            |                |                |
                                       nginx :443       Vault :8200     (the API trusts ca.crt, so it can reach Vault over TLS)
```

| File | What it is | Who reads it |
|---|---|---|
| `certs/ca/ca.key` | the CA's private key | only `scripts/gen-certs.sh` (to sign). Never mounted. |
| `certs/ca/ca.crt` | the CA certificate (10 years) | you (to trust it), copied to `certs/server/ca.crt` |
| `certs/server/server.crt` / `server.key` | the server certificate and its key (key mode 600) | nginx (`/certs/`, read as root), Vault (copied to a private in-memory `/vault/tls`) |
| `certs/server/ca.crt` | copy of the CA certificate | the API (`VAULT_CACERT=/certs/ca.crt`) to verify Vault |
| `certs/server/sans.txt` | the names the server certificate was issued for | `gen-certs.sh`, to notice a change |

`certs/` is in `.gitignore` (and so are `*.key` and `*.pem`). Never commit it. The certificate is for local use: it names
`localhost`, `hub.localhost`, `vault`, `127.0.0.1` and `::1`.

---

## 1. Enable HTTPS (first time)

```bash
just deploy        # creates the CA and the server certificate if they are missing, then starts everything
just trust-ca      # makes this Mac trust the CA (asks for your confirmation); restart the browser afterwards
just certs-verify  # checks everything (see section 3)
```

Open **https://localhost:8443**. Without `just trust-ca` the site works but the browser shows a certificate warning.
`http://localhost:8080` redirects to HTTPS. You can also run only the certificate step with `just certs`.

`just deploy` also **renews the server certificate by itself** when it has less than 30 days left or when the list of names changed.

---

## 2. Generate fresh certificates

| You want | Run | What happens | Re-trust the CA? |
|---|---|---|---|
| A new **server certificate**, same CA (expiring, wrong names, suspected key leak) | `just certs-renew` | deletes `server.crt`/`server.key`, issues new ones from the same CA, reloads nginx and refreshes + reloads Vault **in place** (no restart, Vault stays unsealed), then verifies | **No**, browsers keep trusting it |
| **Everything new**: a new CA and a new server certificate (CA key lost or leaked) | `just certs-reset` | removes the old CA from your keychain, deletes `certs/`, creates both again, trusts the new CA, recreates the proxy/Vault/API/UI containers, unseals Vault, verifies | done for you (asks for your confirmation) |
| **Extra names** on the certificate (for example another host name or IP) | `CERT_EXTRA_SANS="DNS:hub.example.com,IP:10.0.0.5" just certs-renew` | the new names are added to the certificate | No |

Notes:
- After `certs-reset` Vault restarts sealed. The recipe runs `just vault-unseal`; if you do it by hand, use that recipe.
- Changing the **public name** you browse to? Also set `PUBLIC_HOST` (see `.env.example`) so redirects point to it.
- To do it by hand: `rm -f certs/server/server.{crt,key,sans.txt} && scripts/gen-certs.sh`, then
  `docker compose exec proxy nginx -s reload`, then refresh Vault's copy and reload it: see the `certs-renew` recipe in the justfile.

---

## 3. Verify

### One command

```bash
just certs-verify              # same as: scripts/verify-certs.sh
scripts/verify-certs.sh --files-only   # only the files: no network, no Docker
```

It is read-only and exits with 1 if anything fails. Every failure prints the command that fixes it. It checks:

1. **Files**: all four files exist, the CA copy matches, the CA key sits outside what containers mount.
2. **The CA**: is a CA, self-signed, not expired.
3. **The server certificate**: not expired (warns under 30 days), **chains to the CA**, covers `localhost`, `127.0.0.1` and
   `vault`, is allowed for server authentication, is not itself a CA, modern signature, and **the private key matches it**.
4. **What is really served**: https://localhost:8443 verifies against the CA, the proxy serves *the file on disk* (same
   fingerprint, so a reload really happened), TLS 1.2 or 1.3, HTTP redirects to HTTPS, the API answers over HTTPS, and Vault
   (`localhost:8200`) verifies and serves the same certificate.
5. **Trust**: this Mac's login keychain has the *current* CA.

A healthy run ends like this:

```
3. The server certificate
  PASS  valid, 395 days left
  PASS  chains to the local CA (openssl verify)
  PASS  covers DNS:localhost
  PASS  the private key matches the certificate
4. What the running stack serves
  PASS  https://localhost:8443 verifies against the local CA
  PASS  the proxy serves the certificate in certs/server (same fingerprint)
  PASS  Vault serves the same certificate as the proxy
5. Does this Mac trust the CA?
  PASS  the current local CA is in your login keychain
All checks passed (0 warning(s)).
```

`just validate` also checks HTTPS (health endpoints, redirect, TLS) together with Postgres, Redis and Vault.

### By hand

```bash
# who issued it, names, dates
openssl x509 -in certs/server/server.crt -noout -subject -issuer -dates
openssl x509 -in certs/server/server.crt -noout -text | grep -A1 "Subject Alternative Name"

# does it chain to the CA?  (expect: certs/server/server.crt: OK)
openssl verify -CAfile certs/ca/ca.crt certs/server/server.crt

# does the key belong to the certificate?  (the two hashes must be equal)
openssl x509 -in certs/server/server.crt -noout -pubkey | openssl sha256
openssl pkey -in certs/server/server.key -pubout | openssl sha256

# what is the running proxy really serving?  (expect: Verify return code: 0 (ok))
echo | openssl s_client -connect localhost:8443 -servername localhost -CAfile certs/ca/ca.crt 2>/dev/null | grep -E "Verify return|Protocol|Cipher"

# the same with curl (a failure here means a client without the CA will fail too)
curl --cacert certs/ca/ca.crt https://localhost:8443/healthz

# days left (exit status 1 = less than 30 days)
openssl x509 -in certs/server/server.crt -noout -checkend 2592000 && echo "more than 30 days left"
```

---

## 4. Trusting the CA on other machines

`just trust-ca` does this on macOS (login keychain). Elsewhere, import `certs/ca/ca.crt` (the CA, never the key):

- **Linux (Debian/Ubuntu):** `sudo cp certs/ca/ca.crt /usr/local/share/ca-certificates/agentic-hub-ca.crt && sudo update-ca-certificates`
- **Windows:** double-click `ca.crt` > Install Certificate > Local Machine > "Trusted Root Certification Authorities".
- **Firefox** has its own store: Settings > Privacy & Security > Certificates > View Certificates > Authorities > Import.
- **curl / Python / scripts:** pass the CA explicitly (`curl --cacert certs/ca/ca.crt`, `requests.get(url, verify="certs/ca/ca.crt")`)
  instead of switching verification off.

Remove it again with `just untrust-ca`.

---

## 5. Using your own (company or public) certificate instead

Put the files in place with these exact names and keep the permissions, then reload:

```bash
cp my-fullchain.pem  certs/server/server.crt   # server certificate FIRST, then any intermediates
cp my-private-key.pem certs/server/server.key
cp my-root-ca.pem    certs/server/ca.crt       # the CA that signed it (the API uses it to verify Vault)
printf 'external' > certs/server/sans.txt      # stops gen-certs.sh from replacing your certificate
just certs-renew   # NOTE: this regenerates; for your own files run only the reload and copy steps of that recipe
scripts/verify-certs.sh
```

Requirements: it must name `localhost` or the host name you browse to, **and `vault`** (the API connects to `https://vault:8200`;
otherwise add it, or set `VAULT_ADDR` and the CA accordingly). Set `PUBLIC_HOST`/`PUBLIC_URL` to your real name. The verifier's
CA checks assume the private CA layout; the "chains to the local CA" check should be pointed at your own CA file.

---

## 6. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Browser: "Your connection is not private" | the CA is not trusted yet (or an old one is) | `just trust-ca` (or `just untrust-ca && just trust-ca`), restart the browser |
| `curl: (60) SSL certificate problem` | the client does not know the CA | add `--cacert certs/ca/ca.crt` |
| `certificate verify failed` in the API log when talking to Vault | the API's CA copy is out of date (CA was replaced) | `just certs-reset` (recreates the API with the new CA) |
| Verifier: "the proxy serves an OLD certificate" | files changed but nginx was not reloaded | `just certs-renew` (or `docker compose exec proxy nginx -s reload`) |
| Verifier: "does not cover DNS:..." / name mismatch error | the name you use is not on the certificate | `CERT_EXTRA_SANS="DNS:yourname" just certs-renew` |
| "private key does NOT match the certificate" | `server.crt` and `server.key` come from different runs | `just certs-renew` |
| Vault is sealed after recreating containers | Vault always starts sealed | `just vault-unseal` |
| Verifier: "expires in under 30 days" | normal | `just deploy` or `just certs-renew` |
| `nginx: [emerg] cannot load certificate` at start | missing or unreadable file | `just certs`, then `just deploy` |

## 7. Security notes

- The CA key never leaves `certs/ca/` (mode 700) and is not mounted into any container. Back it up if you want to keep the same CA;
  if it is lost, use `just certs-reset`.
- `server.key` and `ca.key` are mode **600** (owner only); `just certs-verify` fails if either is readable by other users. nginx's master
  process runs as root and reads the key directly. Vault's own user could not read a 600 file from the mount, so at start Vault copies the
  certificate files into a private in-memory directory owned by `vault` (`/vault/tls`, mode 600 for the key). `just certs-renew` refreshes
  that copy and reloads Vault with SIGHUP (no restart, no unseal). The certificate only protects `https://localhost` on your own
  machine: do not reuse the key anywhere else.
- Anyone who has `ca.key` can issue certificates your machine trusts. Treat it like a password.
- The certificate is valid for 397 days, the CA for 10 years.
