"""Cryptography, Entra ID / Dev JWT verification, Ed25519 JWKS, and AES-GCM encryption."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ews_control_plane.core.config import Settings, get_settings
from ews_control_plane.core.errors import UnauthorizedError


def normalize_email(email: str) -> str:
    """Normalize email address consistently."""
    return email.strip().lower()


def sha256_bytes(data: str | bytes) -> bytes:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).digest()


def sha256_hex(data: str | bytes) -> str:
    return sha256_bytes(data).hex()


def generate_otp_code(length: int = 6) -> str:
    """Generate a cryptographically random numeric OTP."""
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def hash_otp(code: str, salt: str) -> str:
    """Hash OTP with per-challenge salt using HMAC-SHA256."""
    return hmac.new(salt.encode("utf-8"), code.encode("utf-8"), hashlib.sha256).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


class EnvelopeCipher:
    """AES-256-GCM authenticated cipher for encrypting tenant IdP secrets at rest."""

    def __init__(self, key_b64: str | None = None) -> None:
        if key_b64:
            raw = base64.urlsafe_b64decode(key_b64.encode("ascii"))
            if len(raw) != 32:
                raise ValueError("ENVELOPE_ENCRYPTION_KEY must decode to exactly 32 bytes.")
            self._key = raw
        else:
            # Deterministic dev-only fallback derived from settings secret (blocked in prod)
            settings = get_settings()
            self._key = hashlib.sha256(settings.auth_dev_jwt_secret.encode("utf-8")).digest()
        self._aes = AESGCM(self._key)

    def encrypt_json(self, payload: dict[str, Any]) -> bytes:
        nonce = secrets.token_bytes(12)
        plaintext = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ciphertext = self._aes.encrypt(nonce, plaintext, None)
        return nonce + ciphertext

    def decrypt_json(self, blob: bytes) -> dict[str, Any]:
        if len(blob) < 28:
            raise ValueError("Encrypted blob is malformed.")
        nonce, ciphertext = blob[:12], blob[12:]
        plaintext = self._aes.decrypt(nonce, ciphertext, None)
        result: dict[str, Any] = json.loads(plaintext.decode("utf-8"))
        return result


class Ed25519KeyManager:
    """Manages Ed25519 signing keys for zero-SPOF DMS Entitlement Capability Tokens."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self.kid = self._settings.entitlement_signing_kid
        pem = self._settings.entitlement_signing_private_key_pem
        if pem:
            loaded = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
            if not isinstance(loaded, Ed25519PrivateKey):
                raise ValueError("ENTITLEMENT_SIGNING_PRIVATE_KEY_PEM must be an Ed25519 key.")
            self._private_key = loaded
        else:
            self._private_key = Ed25519PrivateKey.generate()
        self._public_key: Ed25519PublicKey = self._private_key.public_key()

    def sign_capability_token(self, claims: dict[str, Any], *, ttl_seconds: int = 86400) -> str:
        now = datetime.now(UTC)
        payload = {
            **claims,
            "iss": "ews-control-plane",
            "iat": int(now.timestamp()),
            "nbf": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        }
        return jwt.encode(
            payload,
            self._private_key,
            algorithm="EdDSA",
            headers={"kid": self.kid, "typ": "JWT"},
        )

    def verify_capability_token(self, token: str) -> dict[str, Any]:
        decoded: dict[str, Any] = jwt.decode(
            token,
            self._public_key,
            algorithms=["EdDSA"],
            issuer="ews-control-plane",
        )
        return decoded

    def public_jwks(self) -> dict[str, Any]:
        raw_pub = self._public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        x_b64 = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("ascii")
        return {
            "keys": [
                {
                    "kty": "OKP",
                    "crv": "Ed25519",
                    "use": "sig",
                    "alg": "EdDSA",
                    "kid": self.kid,
                    "x": x_b64,
                }
            ]
        }


class TokenVerifier:
    """Verifies Entra ID Ops JWTs (RS256 via JWKS) and dev/customer session JWTs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._jwk_client: jwt.PyJWKClient | None = None
        if self._settings.resolved_entra_jwks_url:
            self._jwk_client = jwt.PyJWKClient(
                self._settings.resolved_entra_jwks_url,
                cache_keys=True,
                lifespan=3600,
            )

    def issue_dev_ops_token(
        self,
        *,
        entra_oid: str,
        email: str,
        name: str = "Dev Admin",
        ttl_minutes: int = 60,
    ) -> str:
        """Issue a local dev/test Ops JWT (blocked when auth_allow_dev_tokens=False)."""
        if not self._settings.auth_allow_dev_tokens:
            raise UnauthorizedError("Development tokens are disabled in this environment.")
        now = datetime.now(UTC)
        payload = {
            "sub": entra_oid,
            "oid": entra_oid,
            "tid": self._settings.entra_ops_tenant_id or "dev-tenant",
            "preferred_username": normalize_email(email),
            "email": normalize_email(email),
            "name": name,
            "token_kind": "ops_dev",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
        }
        return jwt.encode(payload, self._settings.auth_dev_jwt_secret, algorithm="HS256")

    def verify_ops_token(self, token: str) -> dict[str, Any]:
        """Verify an internal Ops Bearer JWT (Entra RS256 in prod; HS256 dev fallback in dev)."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise UnauthorizedError("Malformed bearer token.") from exc

        alg = header.get("alg")
        if alg == "RS256" and self._jwk_client is not None:
            try:
                signing_key = self._jwk_client.get_signing_key_from_jwt(token)
                decoded: dict[str, Any] = jwt.decode(
                    token,
                    signing_key.key,
                    algorithms=["RS256"],
                    audience=self._settings.entra_ops_audience,
                    issuer=(
                        f"https://login.microsoftonline.com/"
                        f"{self._settings.entra_ops_tenant_id}/v2.0"
                    ),
                )
                return decoded
            except jwt.PyJWTError as exc:
                raise UnauthorizedError("Invalid or expired Entra ID token.") from exc

        if alg == "HS256" and self._settings.auth_allow_dev_tokens:
            try:
                decoded = jwt.decode(
                    token,
                    self._settings.auth_dev_jwt_secret,
                    algorithms=["HS256"],
                )
                if decoded.get("token_kind") != "ops_dev":
                    raise UnauthorizedError("Invalid Ops token kind.")
                return decoded
            except jwt.PyJWTError as exc:
                raise UnauthorizedError("Invalid or expired dev Ops token.") from exc

        raise UnauthorizedError("Unsupported or unverified bearer token.")

    def issue_customer_session_token(
        self,
        *,
        user_id: str,
        email: str,
        scope: str = "console",
        ttl_minutes: int = 30,
    ) -> str:
        now = datetime.now(UTC)
        payload = {
            "sub": user_id,
            "email": normalize_email(email),
            "scope": scope,
            "token_kind": "customer_session",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
        }
        return jwt.encode(payload, self._settings.auth_status_jwt_secret, algorithm="HS256")

    def verify_customer_session_token(self, token: str) -> dict[str, Any]:
        try:
            decoded: dict[str, Any] = jwt.decode(
                token,
                self._settings.auth_status_jwt_secret,
                algorithms=["HS256"],
            )
            if decoded.get("token_kind") != "customer_session":
                raise UnauthorizedError("Invalid customer session token.")
            return decoded
        except jwt.PyJWTError as exc:
            raise UnauthorizedError("Invalid or expired customer session token.") from exc


_key_manager: Ed25519KeyManager | None = None
_envelope_cipher: EnvelopeCipher | None = None


def get_ed25519_manager() -> Ed25519KeyManager:
    global _key_manager
    if _key_manager is None:
        _key_manager = Ed25519KeyManager()
    return _key_manager


def get_envelope_cipher() -> EnvelopeCipher:
    global _envelope_cipher
    if _envelope_cipher is None:
        _envelope_cipher = EnvelopeCipher(get_settings().envelope_encryption_key or None)
    return _envelope_cipher
