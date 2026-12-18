from __future__ import annotations

import socket
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import boto3
from botocore.client import Config
from botocore.exceptions import BotoCoreError, ClientError

from quorum_integrations.base import AdapterHealthStatus


@dataclass(frozen=True)
class S3StorageConfig:
    endpoint_url: str
    bucket: str
    access_key_id: str
    secret_access_key: str
    region: str = "us-east-1"


class S3StorageClient:
    """S3-compatible object storage adapter (works with MinIO, RustFS, or AWS S3)."""

    adapter_name = "s3_storage"

    def __init__(self, config: S3StorageConfig) -> None:
        self._config = config
        self._client = boto3.client(
            "s3",
            endpoint_url=config.endpoint_url or None,
            aws_access_key_id=config.access_key_id,
            aws_secret_access_key=config.secret_access_key,
            region_name=config.region,
            config=Config(
                s3={"addressing_style": "path"},
                connect_timeout=0.8,
                read_timeout=2,
                retries={"max_attempts": 1},
            ),
        )

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self._config.bucket)
        except ClientError:
            self._client.create_bucket(Bucket=self._config.bucket)

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self._client.put_object(
            Bucket=self._config.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key

    def get_bytes(self, key: str) -> bytes:
        obj = self._client.get_object(Bucket=self._config.bucket, Key=key)
        return bytes(obj["Body"].read())

    def health_check(self) -> AdapterHealthStatus:
        started = time.perf_counter()
        try:
            if self._config.endpoint_url:
                parsed = urlparse(self._config.endpoint_url)
                if parsed.hostname:
                    host = "127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname
                    port = parsed.port or (443 if parsed.scheme == "https" else 80)
                    with socket.create_connection((host, port), timeout=0.25):
                        pass
            self._client.head_bucket(Bucket=self._config.bucket)
            latency = round((time.perf_counter() - started) * 1000, 2)
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=True,
                latency_ms=latency,
                detail=f"bucket={self._config.bucket}",
            )
        except (BotoCoreError, ClientError, OSError) as exc:
            latency = round((time.perf_counter() - started) * 1000, 2)
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=False,
                latency_ms=latency,
                detail=str(exc),
            )
