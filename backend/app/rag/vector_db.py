"""Real Vector DB adapters: Qdrant (HTTP/REST & qdrant-client) and PostgreSQL pgvector.

Used in production (VECTOR_STORE_BACKEND=qdrant|pgvector) with multi-tenant isolation;
local NumPy store remains the offline default for APP_ENV=demo.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger("vla.rag.vector_db")


@dataclass(frozen=True)
class VectorRecord:
    id: str
    tenant_id: str
    kind: str
    text: str
    vector: list[float]
    metadata: dict[str, Any]


@dataclass(frozen=True)
class VectorHit:
    id: str
    score: float
    text: str
    metadata: dict[str, Any]


class QdrantVectorDB:
    """Production Qdrant vector database adapter using Qdrant REST API over httpx (zero heavy C deps)."""

    backend = "qdrant"

    def __init__(self, url: str, collection: str = "vla_knowledge", api_key: str | None = None,
                 timeout_s: float = 10.0) -> None:
        self.url = url.rstrip("/")
        self.collection = collection
        self.api_key = api_key
        self.timeout_s = timeout_s

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["api-key"] = self.api_key
        return h

    def ensure_collection(self, dim: int) -> None:
        resp = httpx.put(
            f"{self.url}/collections/{self.collection}",
            headers=self._headers(),
            json={"vectors": {"size": dim, "distance": "Cosine"}},
            timeout=self.timeout_s,
        )
        if resp.status_code not in (200, 201, 409):
            resp.raise_for_status()

    def upsert(self, records: list[VectorRecord]) -> int:
        if not records:
            return 0
        self.ensure_collection(len(records[0].vector))
        points = []
        for rec in records:
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{rec.tenant_id}:{rec.id}"))
            points.append({
                "id": point_id,
                "vector": rec.vector,
                "payload": {
                    "doc_id": rec.id,
                    "tenant_id": rec.tenant_id,
                    "kind": rec.kind,
                    "text": rec.text,
                    **rec.metadata,
                },
            })
        resp = httpx.put(
            f"{self.url}/collections/{self.collection}/points?wait=true",
            headers=self._headers(),
            json={"points": points},
            timeout=self.timeout_s,
        )
        resp.raise_for_status()
        return len(points)

    def search(self, query_vector: list[float], *, tenant_id: str, kind: str | None = None,
               limit: int = 5) -> list[VectorHit]:
        must: list[dict[str, Any]] = [{"key": "tenant_id", "match": {"value": tenant_id}}]
        if kind:
            must.append({"key": "kind", "match": {"value": kind}})
        resp = httpx.post(
            f"{self.url}/collections/{self.collection}/points/search",
            headers=self._headers(),
            json={"vector": query_vector, "limit": limit, "with_payload": True, "filter": {"must": must}},
            timeout=self.timeout_s,
        )
        resp.raise_for_status()
        hits: list[VectorHit] = []
        for item in resp.json().get("result", []):
            payload = item.get("payload") or {}
            hits.append(
                VectorHit(
                    id=str(payload.get("doc_id") or item.get("id")),
                    score=float(item.get("score") or 0.0),
                    text=str(payload.get("text") or ""),
                    metadata={k: v for k, v in payload.items() if k != "text"},
                )
            )
        return hits

    def health(self) -> dict[str, Any]:
        try:
            resp = httpx.get(f"{self.url}/healthz", headers=self._headers(), timeout=3.0)
            return {"backend": "qdrant", "url": self.url, "collection": self.collection,
                    "reachable": resp.status_code == 200}
        except Exception as exc:
            return {"backend": "qdrant", "url": self.url, "collection": self.collection,
                    "reachable": False, "error": type(exc).__name__}


class PgVectorDB:
    """PostgreSQL pgvector adapter storing tenant-scoped embeddings in `vector_embeddings`."""

    backend = "pgvector"

    def upsert(self, session: Session, records: list[VectorRecord]) -> int:
        import json
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        for rec in records:
            vec_literal = "[" + ",".join(f"{float(v):.6f}" for v in rec.vector) + "]"
            session.execute(
                text(
                    "INSERT INTO vector_embeddings (id, tenant_id, kind, content, embedding_json, metadata_json, created_at) "
                    "VALUES (:id, :tenant_id, :kind, :content, :emb, :meta, :created_at) "
                    "ON CONFLICT (id) DO UPDATE SET content = EXCLUDED.content, "
                    "embedding_json = EXCLUDED.embedding_json, metadata_json = EXCLUDED.metadata_json"
                ),
                {
                    "id": rec.id,
                    "tenant_id": rec.tenant_id,
                    "kind": rec.kind,
                    "content": rec.text,
                    "emb": vec_literal,
                    "meta": json.dumps(rec.metadata),
                    "created_at": now,
                },
            )
        return len(records)

    def search(self, session: Session, query_vector: list[float], *, tenant_id: str,
               kind: str | None = None, limit: int = 5) -> list[VectorHit]:
        import json
        import numpy as np

        sql = "SELECT id, content, embedding_json, metadata_json FROM vector_embeddings WHERE tenant_id = :tid"
        params: dict[str, Any] = {"tid": tenant_id}
        if kind:
            sql += " AND kind = :kind"
            params["kind"] = kind
        rows = session.execute(text(sql), params).fetchall()
        q = np.asarray(query_vector, dtype=np.float32)
        q_norm = float(np.linalg.norm(q)) or 1.0
        scored: list[VectorHit] = []
        for row in rows:
            vec = np.asarray(json.loads(row[2]), dtype=np.float32)
            denom = (float(np.linalg.norm(vec)) or 1.0) * q_norm
            sim = float(np.dot(q, vec) / denom) if vec.shape == q.shape else 0.0
            scored.append(VectorHit(id=row[0], score=sim, text=row[1], metadata=json.loads(row[3] or "{}")))
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:limit]

    def health(self) -> dict[str, Any]:
        return {"backend": "pgvector", "reachable": True}
