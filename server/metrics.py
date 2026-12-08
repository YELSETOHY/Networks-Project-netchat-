"""Live counters shown on the server dashboard (/dashboard and /api/metrics)."""

import time
from collections import Counter, deque


class RateMeter:
    """Events per second, averaged over a sliding window."""

    def __init__(self, window: float = 5.0):
        self.window = window
        self._samples: deque[tuple[float, int]] = deque()

    def add(self, amount: int = 1) -> None:
        self._samples.append((time.monotonic(), amount))

    def rate(self) -> float:
        cutoff = time.monotonic() - self.window
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
        return sum(n for _, n in self._samples) / self.window


class Metrics:
    def __init__(self):
        self.started = time.time()
        self.totals = Counter()
        self.msgs_in = RateMeter()
        self.msgs_out = RateMeter()
        self.bytes_in = RateMeter()
        self.bytes_out = RateMeter()
        self.rtt_samples: deque[float] = deque(maxlen=50)
        self.handling_samples: deque[float] = deque(maxlen=200)
        self.events: deque[dict] = deque(maxlen=40)

    def received(self, nbytes: int) -> None:
        self.totals["bytes_in"] += nbytes
        self.bytes_in.add(nbytes)

    def sent(self, nbytes: int) -> None:
        self.totals["bytes_out"] += nbytes
        self.bytes_out.add(nbytes)

    def message_accepted(self, handling_ms: float) -> None:
        self.totals["messages_in"] += 1
        self.msgs_in.add()
        self.handling_samples.append(handling_ms)

    def message_delivered(self) -> None:
        self.totals["messages_out"] += 1
        self.msgs_out.add()

    def duplicate_dropped(self) -> None:
        self.totals["duplicates_dropped"] += 1

    def rtt(self, ms: float) -> None:
        self.rtt_samples.append(ms)

    def log(self, text: str) -> None:
        self.events.appendleft({"t": time.time(), "text": text})

    def snapshot(self, hub) -> dict:
        sessions = hub.sessions.values()
        by_protocol = Counter(s.protocol for s in sessions)
        return {
            "uptime_s": round(time.time() - self.started),
            "active_connections": len(hub.sessions),
            "connections_by_protocol": {"ws": by_protocol["ws"], "http": by_protocol["http"]},
            "online_users": sorted(hub.online_users()),
            "rates": {
                "msgs_in_per_s": round(self.msgs_in.rate(), 2),
                "msgs_out_per_s": round(self.msgs_out.rate(), 2),
                "bytes_in_per_s": round(self.bytes_in.rate()),
                "bytes_out_per_s": round(self.bytes_out.rate()),
            },
            "latency": {
                "avg_rtt_ms": _avg(self.rtt_samples),
                "avg_handling_ms": _avg(self.handling_samples, digits=2),
            },
            "totals": dict(self.totals),
            "stored": {
                "users": hub.storage.count("users"),
                "messages": hub.storage.count("messages"),
                "groups": hub.storage.count("groups"),
            },
            "sessions": [s.describe() for s in sorted(sessions, key=lambda s: s.connected_at)],
            "events": list(self.events),
        }


def _avg(samples, digits: int = 1):
    return round(sum(samples) / len(samples), digits) if samples else None
