"""Ingest policy and vehicle markdown documents into Qdrant or PostgreSQL pgvector.

Run during deployment or via BullMQ `vector.reindex` jobs:
    python -m app.ops.ingest_vectors --tenant t-northwind
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from app.ai.langchain_rag import split_policy_text
from app.bootstrap import configure_runtime
from app.config import Settings, assets_dir
from app.infrastructure.db import make_engine, make_session_factory, session_scope
from app.rag.embeddings import HuggingFaceEmbedder, LocalEmbedder
from app.rag.vector_db import PgVectorDB, QdrantVectorDB, VectorRecord

log = logging.getLogger("vla.ops.ingest_vectors")
TOPIC_VECTOR_REINDEX = "vector.reindex"


def _build_embedder(settings: Settings):
    if settings.embedding_provider in ("huggingface", "auto"):
        hf = HuggingFaceEmbedder(model=settings.hf_embedding_model, api_token=settings.hf_api_token)
        if hf.mode != "unavailable":
            return hf
    return LocalEmbedder(dim=384)


def ingest_directory(settings: Settings, tenant_id: str, docs_root: Path | None = None) -> int:
    root = docs_root or (assets_dir() / "data" / "documents")
    embedder = _build_embedder(settings)
    records: list[VectorRecord] = []
    for kind in ("policy", "vehicles"):
        folder = root / kind
        if not folder.exists():
            continue
        for md in sorted(folder.glob("*.md")):
            text = md.read_text(encoding="utf-8", errors="ignore")
            chunks = split_policy_text(text)
            if not chunks:
                continue
            vecs = embedder.embed([c.page_content for c in chunks], "document")
            for idx, (doc, vec) in enumerate(zip(chunks, vecs)):
                records.append(
                    VectorRecord(
                        id=f"{tenant_id}:{kind}:{md.stem}:{idx}",
                        tenant_id=tenant_id,
                        kind="policy" if kind == "policy" else "vehicle",
                        text=doc.page_content,
                        vector=[float(x) for x in vec],
                        metadata={"source": md.name, "section": f"chunk-{idx}", "embedder": embedder.name},
                    )
                )

    if not records:
        return 0

    if settings.vector_store_backend == "qdrant" and settings.qdrant_url:
        qdb = QdrantVectorDB(settings.qdrant_url, settings.qdrant_collection, settings.qdrant_api_key)
        return qdb.upsert(records)

    engine = make_engine(settings.database_admin_url or settings.database_url)
    sessions = make_session_factory(engine)
    try:
        with session_scope(sessions) as s:
            return PgVectorDB().upsert(s, records)
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest policy & vehicle documents into Vector DB")
    parser.add_argument("--tenant", default="t-northwind", help="Tenant ID to index under")
    args = parser.parse_args()
    settings = Settings()
    configure_runtime(settings)
    count = ingest_directory(settings, tenant_id=args.tenant)
    print(f"ingested {count} vectors for tenant={args.tenant} backend={settings.vector_store_backend}")


if __name__ == "__main__":
    main()
