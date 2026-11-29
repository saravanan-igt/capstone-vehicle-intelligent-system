"""Application-level encryption of personal data at rest (AES-256-GCM, versioned keyring for rotation).

Configured once per process from DATA_ENCRYPTION_KEYS ("kid:base64key,kid2:base64key"); the first key encrypts and
every key decrypts. Without a keyring (local development only) values are stored as plaintext; the production
startup guard refuses to run without one. Rotate by prepending a new key and running `python -m app.ops.rekey`."""

import base64
import os
import re
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

TEXT_PREFIX = "enc:v1:"
BLOB_MAGIC = b"VLAENC1:"
_KID = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")


class EncryptionError(Exception):
    pass


class Keyring:
    def __init__(self, spec: str) -> None:
        self.keys: dict[str, bytes] = {}
        self.active_kid = ""
        for part in (p.strip() for p in spec.split(",") if p.strip()):
            kid, _, raw = part.partition(":")
            if not _KID.match(kid):
                raise EncryptionError(f"invalid key id {kid!r}")
            try:
                key = base64.b64decode(raw, validate=True)
            except ValueError as exc:
                raise EncryptionError(f"key {kid!r} is not valid base64") from exc
            if len(key) != 32:
                raise EncryptionError(f"key {kid!r} must be 32 bytes (AES-256)")
            self.keys[kid] = key
            self.active_kid = self.active_kid or kid
        if not self.keys:
            raise EncryptionError("DATA_ENCRYPTION_KEYS contains no keys")

    def encrypt(self, data: bytes, aad: bytes = b"") -> tuple[str, bytes]:
        nonce = os.urandom(12)
        return self.active_kid, nonce + AESGCM(self.keys[self.active_kid]).encrypt(nonce, data, aad)

    def decrypt(self, kid: str, payload: bytes, aad: bytes = b"") -> bytes:
        key = self.keys.get(kid)
        if key is None:
            raise EncryptionError(f"no key {kid!r} in DATA_ENCRYPTION_KEYS (was it removed before re-keying?)")
        try:
            return AESGCM(key).decrypt(payload[:12], payload[12:], aad)
        except Exception as exc:
            raise EncryptionError("decryption failed (tampered data or wrong key)") from exc


_keyring: Keyring | None = None


def configure(spec: str | None) -> None:
    global _keyring
    _keyring = Keyring(spec) if spec else None


def enabled() -> bool:
    return _keyring is not None


def active_kid() -> str | None:
    return _keyring.active_kid if _keyring else None


def generate_key_spec(kid: str = "k1") -> str:
    return f"{kid}:{base64.b64encode(os.urandom(32)).decode()}"


def encrypt_text(value: str) -> str:
    if _keyring is None or value.startswith(TEXT_PREFIX):
        return value
    kid, payload = _keyring.encrypt(value.encode("utf-8"))
    return f"{TEXT_PREFIX}{kid}:{base64.urlsafe_b64encode(payload).decode()}"


def decrypt_text(value: str) -> str:
    if not value.startswith(TEXT_PREFIX):
        return value  # legacy plaintext row (written before encryption was enabled)
    if _keyring is None:
        raise EncryptionError("encrypted data found but DATA_ENCRYPTION_KEYS is not configured")
    kid, _, body = value[len(TEXT_PREFIX):].partition(":")
    return _keyring.decrypt(kid, base64.urlsafe_b64decode(body.encode())).decode("utf-8")


def is_encrypted_text(value: str | None) -> bool:
    return bool(value and value.startswith(TEXT_PREFIX))


def text_kid(value: str) -> str | None:
    return value[len(TEXT_PREFIX):].partition(":")[0] if is_encrypted_text(value) else None


def encrypt_bytes(data: bytes) -> bytes:
    if _keyring is None:
        return data
    kid, payload = _keyring.encrypt(data, BLOB_MAGIC)
    return BLOB_MAGIC + kid.encode() + b":" + payload


def decrypt_bytes(data: bytes) -> bytes:
    if not data.startswith(BLOB_MAGIC):
        return data
    if _keyring is None:
        raise EncryptionError("encrypted document found but DATA_ENCRYPTION_KEYS is not configured")
    kid, _, payload = data[len(BLOB_MAGIC):].partition(b":")
    return _keyring.decrypt(kid.decode(), payload, BLOB_MAGIC)


class EncryptedText(TypeDecorator[str]):
    """Text column that is transparently encrypted on write and decrypted on read."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> str | None:
        return None if value is None else encrypt_text(str(value))

    def process_result_value(self, value: Any, dialect: Any) -> str | None:
        return None if value is None else decrypt_text(value)
