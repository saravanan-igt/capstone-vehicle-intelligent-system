"""Snowflake Data Warehouse analytics sync (Zero-PII) + BullMQ outbox publisher.

In production (SNOWFLAKE_ENABLED=true), rows are synced asynchronously via the transactional outbox
and BullMQ worker (`snowflake.sync` topic) into Snowflake tables defined in `deploy/snowflake/schema.sql`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.infrastructure.models import OutboxEvent

log = logging.getLogger("vla.snowflake")

TOPIC_SNOWFLAKE_SYNC = "snowflake.sync"
ALLOWED_TABLES = frozenset({"VLA_DECISIONS", "VLA_B2C_SUBSCRIPTIONS", "VLA_AI_TRACES"})


def hash_pii_id(raw: str) -> str:
    """One-way SHA-256 pseudonym for Zero-PII warehouse analytics."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def enqueue_snowflake_sync(session: Session, tenant_id: str, table: str, record: dict[str, Any],
                           correlation_id: str | None = None) -> str:
    """Writes a transactional outbox event so BullMQ delivers the analytics row to Snowflake."""
    if table not in ALLOWED_TABLES:
        raise ValueError(f"Unsupported Snowflake table: {table}")
    event_id = f"sf-{uuid.uuid4().hex[:16]}"
    payload = {
        "v": 1,
        "tenant_id": tenant_id,
        "table": table,
        "record": {
            **record,
            "tenant_id": tenant_id,
            "ingested_at": datetime.now(timezone.utc).isoformat(),
        },
        "correlation_id": correlation_id,
    }
    session.add(
        OutboxEvent(
            id=event_id,
            tenant_id=tenant_id,
            topic=TOPIC_SNOWFLAKE_SYNC,
            payload_json=json.dumps(payload, default=str),
        )
    )
    return event_id


class SnowflakeWarehouse:
    """Direct Snowflake connector used by the BullMQ worker to stream analytics rows."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def configured(self) -> bool:
        s = self.settings
        return bool(s.snowflake_enabled and s.snowflake_account and s.snowflake_user and s.snowflake_password)

    def write_record(self, table: str, record: dict[str, Any]) -> dict[str, Any]:
        if table not in ALLOWED_TABLES:
            raise ValueError(f"Unsupported Snowflake table: {table}")
        if not self.configured:
            log.info("snowflake disabled/unconfigured; skipped sync to %s", table)
            return {"synced": False, "mode": "noop", "table": table}
        try:
            import snowflake.connector
        except ImportError as exc:
            log.warning("snowflake-connector-python not installed: %s", exc)
            return {"synced": False, "mode": "connector_missing", "table": table}

        s = self.settings
        conn = snowflake.connector.connect(
            account=s.snowflake_account,
            user=s.snowflake_user,
            password=s.snowflake_password,
            warehouse=s.snowflake_warehouse,
            database=s.snowflake_database,
            schema=s.snowflake_schema,
            role=s.snowflake_role,
        )
        try:
            cur = conn.cursor()
            cols = list(record.keys())
            placeholders = ", ".join(["%s"] * len(cols))
            col_sql = ", ".join(cols)
            sql = f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})"
            cur.execute(sql, [json.dumps(v) if isinstance(v, (dict, list)) else v for v in record.values()])
            conn.commit()
            return {"synced": True, "mode": "snowflake", "table": table}
        finally:
            conn.close()

    def health(self) -> dict[str, Any]:
        return {
            "enabled": self.settings.snowflake_enabled,
            "configured": self.configured,
            "warehouse": self.settings.snowflake_warehouse,
            "database": self.settings.snowflake_database,
            "schema": self.settings.snowflake_schema,
        }
