# What the app's token may do: only its own path (and renew itself, via the default policy).
path "secret/data/agentic-hub/*"     { capabilities = ["create", "read", "update", "delete"] }
path "secret/metadata/agentic-hub/*" { capabilities = ["read", "delete", "list"] }
