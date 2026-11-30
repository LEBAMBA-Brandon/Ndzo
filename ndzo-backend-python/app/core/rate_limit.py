import time
from collections import defaultdict, deque

from app.config import settings

_active: dict[str, int] = defaultdict(int)
_total = 0
_hits: dict[str, deque[float]] = defaultdict(deque)


def acquire_slot(ip: str) -> bool:
    global _total
    if _total >= settings.max_total_sessions or _active[ip] >= settings.max_sessions_per_ip:
        return False
    _active[ip] += 1
    _total += 1
    return True


def release_slot(ip: str) -> None:
    global _total
    if _active[ip] > 0:
        _active[ip] -= 1
        _total -= 1
    if _active[ip] == 0:
        del _active[ip]


def allow_request(ip: str) -> bool:
    now = time.monotonic()
    hits = _hits[ip]
    while hits and now - hits[0] > 60:
        hits.popleft()
    if len(hits) >= settings.session_rate_per_minute:
        return False
    hits.append(now)
    return True
