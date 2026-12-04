from app.credential_stores.base import StoreSpec

from .store import DatabaseStore

spec = StoreSpec(
    id="database",
    label="Built-in encrypted database",
    description="Credentials are encrypted (Fernet) in this app's database. The master key is stored locally "
                "and protected by Windows DPAPI in the desktop edition.",
    factory=lambda config, secrets: DatabaseStore(),
    builtin=True,
)
