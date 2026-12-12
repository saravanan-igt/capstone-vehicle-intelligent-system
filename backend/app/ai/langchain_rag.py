"""LangChain-compatible RAG retriever, text splitter, and grounded generation chain.

Uses real `langchain_core` / `langchain_text_splitters` primitives when installed, and exposes the exact
same `.invoke()` / `.get_relevant_documents()` contract with zero runtime breakage when optional packages
are absent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.rag.knowledge import KnowledgeBase

log = logging.getLogger("vla.ai.langchain")

try:
    from langchain_core.documents import Document as LCDocument

    LANGCHAIN_AVAILABLE = True
except ImportError:  # pragma: no cover
    LANGCHAIN_AVAILABLE = False

    @dataclass
    class LCDocument:  # type: ignore[no-redef]
        page_content: str
        metadata: dict[str, Any]


def split_policy_text(text: str, chunk_size: int = 800, chunk_overlap: int = 120) -> list[LCDocument]:
    """Splits long policy or brochure text using LangChain RecursiveCharacterTextSplitter when available."""
    try:
        from langchain_text_splitters import RecursiveCharacterTextSplitter

        splitter = RecursiveCharacterTextSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        return [LCDocument(page_content=c, metadata={"splitter": "langchain"}) for c in splitter.split_text(text)]
    except ImportError:
        chunks: list[LCDocument] = []
        step = max(chunk_size - chunk_overlap, 1)
        for i in range(0, len(text), step):
            segment = text[i:i + chunk_size].strip()
            if segment:
                chunks.append(LCDocument(page_content=segment, metadata={"splitter": "fallback", "offset": i}))
        return chunks


class PolicyVectorRetriever:
    """LangChain-style retriever backed by live Vector DB (Qdrant or PostgreSQL pgvector)
    with automatic fallback to the local KnowledgeBase index."""

    def __init__(
        self,
        knowledge: KnowledgeBase | None,
        k: int = 4,
        *,
        vector_db: Any | None = None,
        session: Any | None = None,
    ) -> None:
        self.knowledge = knowledge
        self.k = k
        self.vector_db = vector_db
        self.session = session

    def _query_vector(self, query: str) -> list[float] | None:
        if self.knowledge is not None:
            for _, embedder in filter(None, (self.knowledge.primary, self.knowledge.fallback)):
                try:
                    return [float(x) for x in embedder.embed([query], "query")[0]]
                except Exception:
                    continue
        from app.rag.embeddings import LocalEmbedder

        return [float(x) for x in LocalEmbedder(dim=384).embed([query], "query")[0]]

    def invoke(self, query: str, *, kind: str = "policy", tenant_id: str | None = None) -> list[LCDocument]:
        # 1. Live Vector DB (Qdrant or PostgreSQL pgvector) when configured
        if self.vector_db is not None and tenant_id:
            try:
                qvec = self._query_vector(query)
                if qvec:
                    if getattr(self.vector_db, "backend", "") == "qdrant":
                        hits = self.vector_db.search(qvec, tenant_id=tenant_id, kind=kind, limit=self.k)
                    elif getattr(self.vector_db, "backend", "") == "pgvector" and self.session is not None:
                        hits = self.vector_db.search(self.session, qvec, tenant_id=tenant_id, kind=kind, limit=self.k)
                    else:
                        hits = []
                    if hits:
                        return [
                            LCDocument(
                                page_content=h.text,
                                metadata={
                                    **h.metadata,
                                    "chunk_id": h.id,
                                    "score": round(float(h.score), 4),
                                    "tenant_id": tenant_id,
                                    "vector_backend": getattr(self.vector_db, "backend", "vector_db"),
                                },
                            )
                            for h in hits
                        ]
            except Exception as exc:
                log.warning("Live Vector DB search failed (%s); falling back to local index", type(exc).__name__)

        # 2. Local KnowledgeBase fallback
        if self.knowledge is None:
            return []
        hits, _threshold, _index_name = self.knowledge.search(query, k=self.k, where={"kind": kind})
        docs: list[LCDocument] = []
        for hit in hits:
            chunk = hit.chunk
            docs.append(
                LCDocument(
                    page_content=chunk.text,
                    metadata={
                        "chunk_id": chunk.id,
                        "source": chunk.source,
                        "title": chunk.title,
                        "section": chunk.section,
                        "score": round(float(hit.score), 4),
                        "tenant_id": tenant_id,
                        "vector_backend": "local",
                    },
                )
            )
        return docs


def run_grounded_chain(query: str, docs: list[LCDocument], gemini_api_key: str | None = None,
                       model_name: str = "gemini-2.5-flash") -> dict[str, Any]:
    """Runs a LangChain RAG prompt chain (Gemini via langchain-google-genai or grounded deterministic synthesis)."""
    context_lines = [
        f"[{d.metadata.get('section') or d.metadata.get('source')}] {d.page_content[:400]}"
        for d in docs
    ]
    context = "\n".join(context_lines)
    if gemini_api_key and LANGCHAIN_AVAILABLE:
        try:
            from langchain_core.prompts import ChatPromptTemplate
            from langchain_google_genai import ChatGoogleGenerativeAI

            prompt = ChatPromptTemplate.from_messages([
                ("system", "You are a regulated vehicle-loan advisor. Cite only the policy excerpts provided."),
                ("human", "Question: {query}\n\nPolicy Context:\n{context}"),
            ])
            llm = ChatGoogleGenerativeAI(model=model_name, google_api_key=gemini_api_key, temperature=0.1)
            chain = prompt | llm
            resp = chain.invoke({"query": query, "context": context})
            return {
                "answer": str(getattr(resp, "content", resp)),
                "engine": "langchain+gemini",
                "langchain_installed": True,
                "citations": [d.metadata for d in docs],
            }
        except Exception as exc:
            log.warning("LangChain LLM call fell back to deterministic synthesis: %s", type(exc).__name__)
    summary = (
        f"Grounded policy review for '{query}': "
        + (" ".join(d.page_content[:180].strip() for d in docs[:2]) if docs else "No matching policy excerpts found.")
    )
    return {
        "answer": summary,
        "engine": "langchain-retriever+deterministic" if LANGCHAIN_AVAILABLE else "retriever+deterministic",
        "langchain_installed": LANGCHAIN_AVAILABLE,
        "citations": [d.metadata for d in docs],
    }
