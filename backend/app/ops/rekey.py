"""Re-encrypt personal data under the newest key after rotating DATA_ENCRYPTION_KEYS (prepend the new key first):

    python -m app.ops.rekey [--dry-run]

Also encrypts any legacy plaintext rows/documents written before encryption was enabled. Run as the owner role.
Remove an old key from DATA_ENCRYPTION_KEYS only after this reports zero remaining rows for it."""

import argparse
import json
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.bootstrap import configure_runtime, store_from_settings
from app.config import Settings
from app.infrastructure import crypto
from app.infrastructure.db import make_engine, make_session_factory, session_scope
from app.infrastructure.models import ApplicationDocument, Base, LoanContract, ModelVersion, PolicySourceDocument
from app.infrastructure.storage import EncryptingStore


def encrypted_columns() -> list[tuple[str, str]]:
    return [(table.name, col.name) for table in Base.metadata.sorted_tables for col in table.columns
            if isinstance(col.type, crypto.EncryptedText)]


def _rekey_columns(s: Session, dry_run: bool) -> dict[str, int]:
    active = crypto.active_kid()
    counts: dict[str, int] = {}
    for table, column in encrypted_columns():
        rows = s.execute(text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL"))  # noqa: S608
        changed = 0
        for row_id, value in rows.all():
            if crypto.text_kid(value) == active:
                continue
            changed += 1
            if not dry_run:
                fresh = crypto.encrypt_text(crypto.decrypt_text(value))
                s.execute(text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),  # noqa: S608
                          {"v": fresh, "id": row_id})
        counts[f"{table}.{column}"] = changed
    return counts


def _blob_kid(data: bytes) -> str | None:
    if not data.startswith(crypto.BLOB_MAGIC):
        return None
    return data[len(crypto.BLOB_MAGIC):].partition(b":")[0].decode()


def _rekey_blobs(s: Session, store: EncryptingStore, dry_run: bool) -> int:
    keys: set[str] = set(s.scalars(select(ApplicationDocument.storage_key)))
    keys |= set(s.scalars(select(PolicySourceDocument.storage_key)))
    keys |= {k for k in s.scalars(select(LoanContract.agreement_key)) if k}
    keys |= {k for k in s.scalars(select(ModelVersion.dataset_key)) if k}
    keys |= {k for k in s.scalars(select(ModelVersion.artifact_key)) if k}
    active, changed = crypto.active_kid(), 0
    for key in sorted(keys):
        raw = store.inner.get(key)
        if _blob_kid(raw) == active:
            continue
        changed += 1
        if not dry_run:
            store.inner.delete(key)
            store.inner.put_key(key, crypto.encrypt_bytes(crypto.decrypt_bytes(raw)))
    return changed


def run(settings: Settings, dry_run: bool, store: EncryptingStore | None = None) -> dict[str, Any]:
    configure_runtime(settings)
    if not crypto.enabled():
        raise SystemExit("DATA_ENCRYPTION_KEYS is not configured")
    engine = make_engine(settings.database_admin_url or settings.database_url)
    store = store or store_from_settings(settings)
    try:
        with session_scope(make_session_factory(engine)) as s:
            columns = _rekey_columns(s, dry_run)
            blobs = _rekey_blobs(s, store, dry_run)
            if dry_run:
                s.rollback()
    finally:
        engine.dispose()
    return {"dry_run": dry_run, "active_key": crypto.active_kid(), "rows": columns, "documents": blobs}


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.ops.rekey")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(Settings(), args.dry_run), indent=2))


if __name__ == "__main__":
    main()
