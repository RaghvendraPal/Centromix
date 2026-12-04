# Single-node Vault with persistent file storage and TLS. Certificates come from scripts/gen-certs.sh
# (private local CA). For production use certificates from your own CA, a real storage backend/HA and auto-unseal.
ui            = true
disable_mlock = true
api_addr      = "https://vault:8200"

storage "file" {
  path = "/vault/file"
}

listener "tcp" {
  address         = "0.0.0.0:8200"
  tls_cert_file   = "/vault/tls/server.crt"
  tls_key_file    = "/vault/tls/server.key"
  tls_min_version = "tls12"
}
