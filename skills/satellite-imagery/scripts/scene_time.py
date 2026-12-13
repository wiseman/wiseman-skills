"""Track and scene timestamps shared by the Sentinel tools."""

from datetime import datetime, timezone


def parse_time(s):
    """Epoch seconds or ISO 8601. Only naive timestamps default to UTC."""
    try:
        return float(s)
    except ValueError:
        parsed = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
