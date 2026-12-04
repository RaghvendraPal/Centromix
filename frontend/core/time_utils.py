"""Time helpers for timestamps returned by the API and integrations."""
from datetime import datetime, timezone


def elapsed_seconds(iso: str) -> float:
    timestamp = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - timestamp).total_seconds()
