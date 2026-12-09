import hashlib
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from ..schemas import ChatMessageSchema
from .llm_provider import LLMProvider
from .redis_cache import redis_cache


class RAGService:
    """
    Retrieval-Augmented Generation service combining Hybrid search
    (Dense Semantic Similarity + Sparse BM25 Keyword Matching with RRF)
    and LangGraph agentic synthesis with verifiable page citations.
    """

    @staticmethod
    def compute_embedding(text: str, allow_remote: bool = False) -> List[float]:
        """
        Generates an L2-normalized embedding vector.
        Uses OpenAI/Gemini embeddings via LangChain when allow_remote=True and configured,
        falling back to a deterministic 128-dim SHA-256 feature hash for offline/CI execution.
        """
        if allow_remote and text.strip():
            cache_key = redis_cache.build_key("emb", text[:2000])
            cached_vec = redis_cache.get_json(cache_key)
            if isinstance(cached_vec, list) and cached_vec:
                return cached_vec
            remote_vec = LLMProvider.embed_query(text[:4000])
            if remote_vec:
                redis_cache.set_json(cache_key, remote_vec, ttl_seconds=86400)
                return remote_vec

        # Deterministic 128-dim stable SHA-256 hash vector (safe across Python processes)
        vec = [0.0] * 128
        words = re.findall(r"\b\w+\b", text.lower())
        if not words:
            return vec

        for w in words:
            digest = hashlib.sha256(w.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % 128
            vec[idx] += 1.0

        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0:
            vec = [x / norm for x in vec]
        return vec

    @classmethod
    def cosine_similarity(cls, vec_a: List[float], vec_b: List[float]) -> float:
        if len(vec_a) != len(vec_b) or not vec_a:
            return 0.0
        return sum(a * b for a, b in zip(vec_a, vec_b))

    @classmethod
    def search_chunks(
        cls,
        chunks: List[Dict[str, Any]],
        query: str,
        search_type: str = "hybrid",
        top_k: int = 5,
        dense_weight: float = 0.6,
        sparse_weight: float = 0.4,
        rrf_k: int = 60,
        bm25_k1: float = 1.5,
        bm25_b: float = 0.75,
    ) -> List[Tuple[Dict[str, Any], float]]:
        """
        Tunable hybrid search combining Dense Cosine Similarity and Sparse BM25
        with Reciprocal Rank Fusion (RRF).
        """
        if not chunks:
            return []

        stopwords = {
            "the", "is", "at", "which", "on", "a", "an", "and", "or",
            "what", "of", "to", "in", "for", "with", "this", "that",
            "are", "be", "by", "as", "from", "it",
        }
        raw_words = re.findall(r"\b\w{2,}\b", query.lower())
        query_words = {w for w in raw_words if w not in stopwords} or set(raw_words)

        # Match embedding space to stored chunk embeddings (1536-dim OpenAI vs 128-dim local)
        sample_emb = next((c.get("embedding") for c in chunks if c.get("embedding")), None)
        use_remote_dim = isinstance(sample_emb, list) and len(sample_emb) > 128
        query_vec_remote = cls.compute_embedding(query, allow_remote=True) if use_remote_dim else None
        query_vec_local = cls.compute_embedding(query, allow_remote=False)

        avg_doc_len = sum(len(c.get("content", "").split()) for c in chunks) / max(1, len(chunks))

        dense_ranked: List[Tuple[int, float]] = []
        sparse_ranked: List[Tuple[int, float]] = []

        for idx, chunk in enumerate(chunks):
            content = chunk.get("content", "").lower()
            words = content.split()
            doc_len = len(words)

            chunk_emb = chunk.get("embedding")
            if chunk_emb and query_vec_remote and len(chunk_emb) == len(query_vec_remote):
                dense_sim = cls.cosine_similarity(query_vec_remote, chunk_emb)
            else:
                local_chunk_vec = (
                    chunk_emb
                    if (isinstance(chunk_emb, list) and len(chunk_emb) == len(query_vec_local))
                    else cls.compute_embedding(content, allow_remote=False)
                )
                dense_sim = cls.cosine_similarity(query_vec_local, local_chunk_vec)
            dense_ranked.append((idx, dense_sim))

            tf_score = 0.0
            for qw in query_words:
                tf = content.count(qw)
                if tf > 0:
                    denom = tf + bm25_k1 * (1.0 - bm25_b + bm25_b * (doc_len / max(1.0, avg_doc_len)))
                    tf_score += (tf * (bm25_k1 + 1.0)) / max(0.001, denom)
            sparse_ranked.append((idx, tf_score))

        dense_ranked.sort(key=lambda x: x[1], reverse=True)
        sparse_ranked.sort(key=lambda x: x[1], reverse=True)

        dense_rank_map = {item[0]: rank + 1 for rank, item in enumerate(dense_ranked)}
        sparse_rank_map = {item[0]: rank + 1 for rank, item in enumerate(sparse_ranked)}
        dense_score_map = dict(dense_ranked)
        sparse_score_map = dict(sparse_ranked)

        scored_chunks: List[Tuple[Dict[str, Any], float]] = []
        for idx, chunk in enumerate(chunks):
            dense_sim = dense_score_map[idx]
            sparse_sim = sparse_score_map[idx]

            if search_type == "semantic":
                final_score = dense_sim
            elif search_type == "keyword":
                final_score = sparse_sim
            else:
                r_dense = dense_rank_map[idx]
                r_sparse = sparse_rank_map[idx]
                rrf_dense = dense_weight / (rrf_k + r_dense)
                rrf_sparse = sparse_weight / (rrf_k + r_sparse)
                final_score = (dense_weight * dense_sim) + (sparse_weight * sparse_sim) + (rrf_dense + rrf_sparse) * 10.0

            content = chunk.get("content", "").lower()
            has_keyword = any(qw in content for qw in query_words)
            if final_score > 0.01 or has_keyword:
                scored_chunks.append((chunk, final_score))

        scored_chunks.sort(key=lambda x: x[1], reverse=True)
        return scored_chunks[:top_k]

    @classmethod
    def synthesize_answer(
        cls,
        query: str,
        retrieved_results: List[Tuple[Dict[str, Any], float]],
        target_documents: List[Any],
    ) -> ChatMessageSchema:
        """
        Synthesizes a grounded legal response using the LangGraph LegalAgentGraph
        over the provided retrieved chunks.
        """
        from .legal_agent import legal_agent_graph

        # Pass retrieved chunks directly so callers passing pre-retrieved results preserve exact scope
        chunks = [c for c, _ in retrieved_results]
        msg, _ = legal_agent_graph.run(query=query, chunks=chunks, target_documents=target_documents)
        return msg

    @classmethod
    def answer_with_agent(
        cls,
        query: str,
        chunks: List[Dict[str, Any]],
        target_documents: Optional[List[Any]] = None,
    ) -> Tuple[ChatMessageSchema, Dict[str, Any]]:
        """Full LangGraph agentic pipeline from raw chunks to grounded response + trace."""
        from .legal_agent import legal_agent_graph

        return legal_agent_graph.run(query=query, chunks=chunks, target_documents=target_documents)
