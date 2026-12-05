"""Content-addressed original-document storage. Local filesystem (development) or S3 with SSE-KMS (production).

Every store is wrapped in `EncryptingStore`, so documents are also encrypted with the application keyring before
they leave the process (defence in depth on top of disk/bucket encryption)."""

import re
from pathlib import Path
from typing import Any, Protocol

from app.infrastructure import crypto

_TENANT = re.compile(r"^[A-Za-z0-9\-]{1,64}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_KIND = re.compile(r"^[a-z]{1,16}$")


class DocumentStore(Protocol):
    def put(self, tenant_id: str, sha256: str, data: bytes) -> str: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...


def _split(key: str) -> tuple[str, str]:
    tenant_id, _, rest = key.partition("/")
    # Keys are built only from validated ids, so no client-supplied text reaches a path or object key.
    kind, _, digest = rest.rpartition("/") if "/" in rest else ("", "", rest)
    if not _TENANT.match(tenant_id) or not _DIGEST.match(digest) or (kind and not _KIND.match(kind)):
        raise ValueError("invalid storage key")
    return tenant_id, rest


def make_key(tenant_id: str, sha256: str, kind: str = "") -> str:
    key = f"{tenant_id}/{kind}/{sha256}" if kind else f"{tenant_id}/{sha256}"
    _split(key)
    return key


class LocalDocumentStore:
    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        tenant_id, rest = _split(key)
        return self._root / tenant_id / rest

    def put(self, tenant_id: str, sha256: str, data: bytes) -> str:
        key = make_key(tenant_id, sha256)
        self.put_key(key, data)
        return key

    def put_key(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3DocumentStore:
    """S3 objects under `prefix`; server-side encryption with KMS when a key id is configured."""

    def __init__(self, bucket: str, prefix: str = "documents/", region: str | None = None,
                 endpoint_url: str | None = None, kms_key_id: str | None = None, client: Any = None) -> None:
        if client is None:
            import boto3  # imported lazily so local development does not need AWS libraries

            client = boto3.client("s3", region_name=region, endpoint_url=endpoint_url)
        self._s3 = client
        self._bucket = bucket
        self._prefix = prefix if prefix.endswith("/") or not prefix else prefix + "/"
        self._kms_key_id = kms_key_id

    def _object(self, key: str) -> str:
        _split(key)
        return f"{self._prefix}{key}"

    def put(self, tenant_id: str, sha256: str, data: bytes) -> str:
        key = make_key(tenant_id, sha256)
        self.put_key(key, data)
        return key

    def put_key(self, key: str, data: bytes) -> None:
        extra: dict[str, str] = {}
        if self._kms_key_id:
            extra = {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": self._kms_key_id}
        self._s3.put_object(Bucket=self._bucket, Key=self._object(key), Body=data, **extra)

    def get(self, key: str) -> bytes:
        return bytes(self._s3.get_object(Bucket=self._bucket, Key=self._object(key))["Body"].read())

    def delete(self, key: str) -> None:
        self._s3.delete_object(Bucket=self._bucket, Key=self._object(key))


class EncryptingStore:
    def __init__(self, inner: LocalDocumentStore | S3DocumentStore) -> None:
        self.inner = inner

    def put(self, tenant_id: str, sha256: str, data: bytes) -> str:
        return self.put_kind(tenant_id, sha256, data, "")

    def put_kind(self, tenant_id: str, sha256: str, data: bytes, kind: str) -> str:
        key = make_key(tenant_id, sha256, kind)
        self.inner.put_key(key, crypto.encrypt_bytes(data))
        return key

    def get(self, key: str) -> bytes:
        return crypto.decrypt_bytes(self.inner.get(key))

    def delete(self, key: str) -> None:
        self.inner.delete(key)


def build_store(backend: str, local_dir: str, bucket: str | None = None, prefix: str = "documents/",
                region: str | None = None, endpoint_url: str | None = None,
                kms_key_id: str | None = None) -> EncryptingStore:
    if backend == "s3":
        if not bucket:
            raise RuntimeError("STORAGE_BACKEND=s3 requires S3_BUCKET")
        return EncryptingStore(S3DocumentStore(bucket, prefix, region, endpoint_url, kms_key_id))
    if backend != "local":
        raise RuntimeError(f"Unknown STORAGE_BACKEND {backend!r} (expected local or s3)")
    return EncryptingStore(LocalDocumentStore(local_dir))
