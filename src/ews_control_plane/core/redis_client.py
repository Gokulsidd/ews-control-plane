"""Redis-backed OTP vault and sliding-window rate limiter with in-memory test fallback."""

from __future__ import annotations

import json
import secrets
import time
from typing import Any

from redis.asyncio import Redis

from ews_control_plane.core.config import Settings, get_settings
from ews_control_plane.core.errors import BadRequestError, RateLimitedError
from ews_control_plane.core.security import constant_time_equals, generate_otp_code, hash_otp


class EphemeralStore:
    """Manages OTP challenges and rate-limit buckets in Redis (or memory when disabled)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._redis: Redis | None = None
        if self._settings.redis_enabled:
            self._redis = Redis.from_url(
                self._settings.redis_url, encoding="utf-8", decode_responses=True
            )
        # In-memory fallback for isolated unit tests / offline runs
        self._mem_kv: dict[str, tuple[str, float]] = {}
        self._mem_counters: dict[str, tuple[int, float]] = {}

    async def ping(self) -> bool:
        if self._redis is None:
            return True
        return bool(await self._redis.ping())

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()

    async def _set_ex(self, key: str, value: str, ttl_seconds: int) -> None:
        if self._redis is not None:
            await self._redis.set(key, value, ex=ttl_seconds)
            return
        self._mem_kv[key] = (value, time.monotonic() + ttl_seconds)

    async def _get(self, key: str) -> str | None:
        if self._redis is not None:
            result = await self._redis.get(key)
            return str(result) if result is not None else None
        entry = self._mem_kv.get(key)
        if entry is None:
            return None
        val, expires_at = entry
        if time.monotonic() > expires_at:
            self._mem_kv.pop(key, None)
            return None
        return val

    async def _delete(self, key: str) -> None:
        if self._redis is not None:
            await self._redis.delete(key)
            return
        self._mem_kv.pop(key, None)

    async def check_rate_limit(self, bucket_key: str, *, limit: int, window_seconds: int) -> None:
        """Enforce fixed/sliding window rate limit; raises 429 on breach."""
        key = f"rl:{bucket_key}"
        if self._redis is not None:
            count = await self._redis.incr(key)
            if count == 1:
                await self._redis.expire(key, window_seconds)
            if count > limit:
                raise RateLimitedError(
                    "Rate limit exceeded. Please wait before retrying.",
                    code="RATE_LIMITED",
                )
            return

        now = time.monotonic()
        current, expires_at = self._mem_counters.get(key, (0, now + window_seconds))
        if now > expires_at:
            current = 0
            expires_at = now + window_seconds
        current += 1
        self._mem_counters[key] = (current, expires_at)
        if current > limit:
            raise RateLimitedError(
                "Rate limit exceeded. Please wait before retrying.",
                code="RATE_LIMITED",
            )

    async def create_otp_challenge(
        self, *, channel: str, target: str, purpose: str
    ) -> tuple[str, str, int]:
        """Create and store a salted SHA-256 OTP challenge.

        Returns (challenge_id, raw_code_for_delivery, ttl_seconds).
        """
        cooldown_key = f"otp:cooldown:{channel}:{purpose}:{target}"
        if await self._get(cooldown_key):
            raise RateLimitedError(
                "Please wait before requesting another verification code.",
                code="OTP_COOLDOWN_ACTIVE",
            )

        challenge_id = secrets.token_urlsafe(24)
        code = generate_otp_code(6)
        salt = secrets.token_hex(16)
        ttl = self._settings.otp_ttl_seconds
        payload = {
            "channel": channel,
            "target": target,
            "purpose": purpose,
            "salt": salt,
            "otp_hash": hash_otp(code, salt),
            "attempts": 0,
            "max_attempts": self._settings.otp_max_attempts,
        }
        await self._set_ex(f"otp:challenge:{challenge_id}", json.dumps(payload), ttl)
        await self._set_ex(cooldown_key, "1", self._settings.otp_resend_cooldown_seconds)
        return challenge_id, code, ttl

    async def verify_otp_challenge(
        self, *, challenge_id: str, target: str, code: str
    ) -> dict[str, Any]:
        """Verify an OTP challenge with attempt limits and constant-time comparison."""
        key = f"otp:challenge:{challenge_id}"
        raw = await self._get(key)
        if raw is None:
            raise BadRequestError(
                "Verification code expired or not found.",
                code="VERIFICATION_EXPIRED",
            )

        data: dict[str, Any] = json.loads(raw)
        if data["target"] != target:
            raise BadRequestError("Verification target mismatch.", code="INVALID_OTP")

        if data["attempts"] >= data["max_attempts"]:
            await self._delete(key)
            raise RateLimitedError(
                "Maximum verification attempts exceeded. Request a new code.",
                code="OTP_MAX_ATTEMPTS",
            )

        expected = hash_otp(code, data["salt"])
        if not constant_time_equals(expected, data["otp_hash"]):
            data["attempts"] += 1
            await self._set_ex(key, json.dumps(data), self._settings.otp_ttl_seconds)
            raise BadRequestError("Invalid verification code.", code="INVALID_OTP")

        await self._delete(key)
        return data


_ephemeral_store: EphemeralStore | None = None


def get_ephemeral_store() -> EphemeralStore:
    global _ephemeral_store
    if _ephemeral_store is None:
        _ephemeral_store = EphemeralStore()
    return _ephemeral_store


def set_ephemeral_store(store: EphemeralStore | None) -> None:
    global _ephemeral_store
    _ephemeral_store = store
