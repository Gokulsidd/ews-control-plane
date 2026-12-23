"""S3 / MinIO Object Vault presigned URL helper for receipts, POs, and invoice PDFs."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

from ews_control_plane.core.config import get_settings


@dataclass(frozen=True)
class PresignedUploadResult:
    storage_key: str
    upload_url: str
    expires_in_seconds: int


def sanitize_filename(filename: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", filename.strip())
    return cleaned[:120] or "attachment.bin"


class ObjectVaultService:
    """Generates scoped storage keys and short-lived presigned upload URLs."""

    @classmethod
    def create_presigned_upload(
        cls,
        *,
        category: str,
        owner_id: str,
        filename: str,
        ttl_seconds: int = 300,
    ) -> PresignedUploadResult:
        settings = get_settings()
        safe_name = sanitize_filename(filename)
        expires = int(time.time()) + ttl_seconds
        storage_key = f"{category}/{owner_id}/{expires}_{safe_name}"

        endpoint = settings.s3_endpoint_url.rstrip("/")
        bucket = settings.s3_bucket_name
        sig = hmac.new(
            settings.s3_secret_key.encode("utf-8"),
            f"PUT\n{bucket}/{storage_key}\n{expires}".encode(),
            hashlib.sha256,
        ).hexdigest()
        upload_url = (
            f"{endpoint}/{bucket}/{quote(storage_key)}"
            f"?X-EWS-Expires={expires}&X-EWS-Signature={sig}"
        )
        return PresignedUploadResult(
            storage_key=storage_key,
            upload_url=upload_url,
            expires_in_seconds=ttl_seconds,
        )
