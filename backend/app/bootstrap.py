"""Process-wide setup shared by the API and the worker: environment guard, encryption keyring, document store."""

from app.config import Settings, production_problems
from app.infrastructure import crypto
from app.infrastructure.storage import EncryptingStore, build_store


class UnsafeConfiguration(RuntimeError):
    pass


def configure_runtime(settings: Settings) -> None:
    problems = production_problems(settings)
    if problems:
        raise UnsafeConfiguration(f"Refusing to start with APP_ENV={settings.app_env}:\n- " + "\n- ".join(problems))
    crypto.configure(settings.data_encryption_keys)


def store_from_settings(settings: Settings) -> EncryptingStore:
    return build_store(settings.storage_backend, settings.document_storage_dir, settings.s3_bucket,
                       settings.s3_prefix, settings.s3_region, settings.s3_endpoint_url, settings.s3_kms_key_id)
