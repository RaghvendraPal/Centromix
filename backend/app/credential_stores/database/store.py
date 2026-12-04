from datetime import datetime

from app.core.db import SessionLocal
from app.core.models import SecretBlob
from app.core.secrets import decrypt, encrypt
from app.credential_stores.base import CredentialStore


class DatabaseStore(CredentialStore):
    """One Fernet-encrypted JSON blob per ref in Postgres. The master key is supplied from the OS keychain."""

    def get(self, ref):
        with SessionLocal() as db:
            blob = db.get(SecretBlob, ref)
        return decrypt(blob.ciphertext) if blob else {}

    def put(self, ref, data):
        if not data:
            return self.delete(ref)
        with SessionLocal() as db:
            blob = db.get(SecretBlob, ref) or SecretBlob(ref=ref)
            blob.ciphertext, blob.updated_at = encrypt(data), datetime.utcnow()
            db.add(blob)
            db.commit()

    def delete(self, ref):
        with SessionLocal() as db:
            blob = db.get(SecretBlob, ref)
            if blob:
                db.delete(blob)
                db.commit()
