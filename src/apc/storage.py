"""Object storage through the plain S3 API (boto3). Works with MinIO, SeaweedFS, Garage or AWS.

Originals are write-once: keys are content-addressed (`raw/{ticker}/{fy}/{sha256}.pdf`), and
`put_immutable` refuses to overwrite an existing key whose bytes differ.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from apc.config import Settings


class ImmutableObjectError(RuntimeError):
    """An existing object would be overwritten with different content."""


@dataclass(frozen=True)
class PutResult:
    key: str
    created: bool  # False = identical object already existed (idempotent re-run)


def raw_pdf_key(ticker: str, fiscal_year: int, sha256: str) -> str:
    return f"raw/{ticker}/{fiscal_year}/{sha256}.pdf"


def quarantine_pdf_key(ticker: str, fiscal_year: int, sha256: str) -> str:
    """Downloaded but not registered (failed identity check): kept for inspection."""
    return f"quarantine/{ticker}/{fiscal_year}/{sha256}.pdf"


class ObjectStore:
    def __init__(self, client: Any, bucket: str):
        self._s3 = client
        self.bucket = bucket

    @classmethod
    def from_settings(cls, s: Settings) -> ObjectStore:
        client = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url,
            aws_access_key_id=s.s3_access_key.get_secret_value(),
            aws_secret_access_key=s.s3_secret_key.get_secret_value(),
            region_name=s.s3_region,
            config=Config(
                s3={"addressing_style": "path"},
                retries={"max_attempts": 5, "mode": "standard"},
                connect_timeout=5,
                read_timeout=60,
            ),
        )
        return cls(client, s.s3_bucket)

    def ensure_bucket(self) -> None:
        try:
            self._s3.head_bucket(Bucket=self.bucket)
        except ClientError as e:
            if e.response["Error"]["Code"] not in {"404", "NoSuchBucket", "NotFound"}:
                raise
            self._s3.create_bucket(Bucket=self.bucket)

    def head(self, key: str) -> dict[str, Any] | None:
        try:
            return self._s3.head_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if e.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise

    def exists(self, key: str) -> bool:
        return self.head(key) is not None

    def list_keys(self, prefix: str) -> list[dict[str, Any]]:
        """Objects under a prefix: Key, Size, LastModified (paginated)."""
        out: list[dict[str, Any]] = []
        for page in self._s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        ):
            out.extend(page.get("Contents", []))
        return out

    def get_bytes(self, key: str) -> bytes:
        return self._s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def put_immutable(
        self, key: str, data: bytes, *, content_type: str, metadata: dict[str, str] | None = None
    ) -> PutResult:
        """Write once. Re-putting identical bytes is a no-op; different bytes raise."""
        sha = hashlib.sha256(data).hexdigest()
        existing = self.head(key)
        if existing is not None:
            if existing.get("Metadata", {}).get("sha256") == sha:
                return PutResult(key, created=False)
            raise ImmutableObjectError(f"refusing to overwrite {key} with different content")
        self._s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            Metadata={"sha256": sha, **(metadata or {})},
        )
        return PutResult(key, created=True)

    def put_overwrite(self, key: str, data: bytes, *, content_type: str) -> None:
        """For derived artifacts (parsed output) that are rebuilt deterministically."""
        if key.startswith(("raw/", "quarantine/")):
            raise ImmutableObjectError("raw/ originals are never overwritten")
        self._s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)
