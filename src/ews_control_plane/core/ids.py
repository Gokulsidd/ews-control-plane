"""RFC 9562 time-ordered UUIDv7 generator (monotonic within same millisecond)."""

from __future__ import annotations

import secrets
import threading
import time
import uuid

_lock = threading.Lock()
_last_ms = 0
_last_seq = 0


def new_uuid7() -> uuid.UUID:
    """Generate a monotonically ordered RFC 9562 UUIDv7."""
    global _last_ms, _last_seq

    with _lock:
        now_ms = time.time_ns() // 1_000_000
        if now_ms > _last_ms:
            _last_ms = now_ms
            _last_seq = secrets.randbits(12)
        else:
            _last_seq = (_last_seq + 1) & 0xFFF
            if _last_seq == 0:
                _last_ms += 1
        ts_ms = _last_ms
        seq = _last_seq

    rand_b = secrets.randbits(62)

    # 48-bit unix_ts_ms | 4-bit version (7) | 12-bit rand_a/seq | 2-bit variant (10) | 62-bit rand_b
    value = (ts_ms & 0xFFFFFFFFFFFF) << 80
    value |= 0x7 << 76
    value |= (seq & 0xFFF) << 64
    value |= 0x2 << 62
    value |= rand_b & ((1 << 62) - 1)
    return uuid.UUID(int=value)
