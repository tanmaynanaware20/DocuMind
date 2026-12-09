import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, StateGraph

from ..schemas import ChatMessageSchema, CitationSchema
from .hyde_service import HyDEService
from .llm_provider import LLMProvider
from .redis_cache import redis_cache


class LegalAgentState(TypedDict, total=False):
    query: str
    chunks: List[Dict[str, Any]]
    target_documents: List[Any]
    intent: str
    expanded_query: str
    retrieved: List[Tuple[Dict[str, Any], float]]
    clause_findings: List[str]
    answer: str
    citations: List[CitationSchema]
    suggested_questions: List[str]
    agent_trace: List[str]
    model_used: str


class LegalAgentGraph:
    """
    LangGraph-powered multi-step agentic workflow for legal document analysis:
    1. classify_and_expand -> detects legal intent & applies HyDE query expansion
    2. retrieve_evidence -> executes hybrid Dense + BM25 + RRF retrieval
    3. analyze_clauses_and_risks -> extracts risk signals & contractual obligations
    4. synthesize_response -> produces grounded, citation-backed legal answers via LLM
    """

    RISK_PATTERNS = [
        (r"uncapped|unlimited liability", "Uncapped or unlimited liability exposure detected"),
        (r"liability.{0,60}(?:cap|exceed|limit)", "Limitation of liability monetary cap clause"),
        (r"indemnif", "Indemnification obligations present"),
        (r"auto(?:matic)?(?:ally)?\s+renew|notice\s+(?:prior|written)", "Renewal / termination notice requirement"),
        (r"arbitration|governing law|jurisdiction", "Dispute resolution / governing law provision"),
        (r"uptime|service\s+credit|sla", "Service Level Agreement (SLA) & penalty terms"),
        (r"gdpr|standard contractual clauses|scc|hipaa|pii|data residency", "Data privacy & regulatory compliance obligations"),
        (r"net\s*\d+|late\s+payment|interest", "Payment schedule & late-fee terms"),
    ]

    def __init__(self):
        self._graph = self._build_graph()

    def _build_graph(self):
        workflow = StateGraph(LegalAgentState)
        workflow.add_node("classify_and_expand", self._classify_and_expand)
        workflow.add_node("retrieve_evidence", self._retrieve_evidence)
        workflow.add_node("analyze_clauses_and_risks", self._analyze_clauses_and_risks)
        workflow.add_node("synthesize_response", self._synthesize_response)

        workflow.set_entry_point("classify_and_expand")
        workflow.add_edge("classify_and_expand", "retrieve_evidence")
        workflow.add_edge("retrieve_evidence", "analyze_clauses_and_risks")
        workflow.add_edge("analyze_clauses_and_risks", "synthesize_response")
        workflow.add_edge("synthesize_response", END)
        return workflow.compile()

    @staticmethod
    def _classify_and_expand(state: LegalAgentState) -> LegalAgentState:
        query = state["query"]
        lower_q = query.lower()

        if any(k in lower_q for k in ("risk", "red flag", "uncapped", "penalt", "exposure", "issue")):
            intent = "risk_analysis"
        elif any(k in lower_q for k in ("compare", "difference", "versus", "vs", "changed")):
            intent = "comparison"
        elif any(k in lower_q for k in ("summarize", "summary", "overview", "key points")):
            intent = "summary"
        elif any(k in lower_q for k in ("clause", "section", "obligation", "term", "liability", "sla", "payment")):
            intent = "clause_lookup"
        else:
            intent = "general_qa"

        domain = HyDEService.detect_domain(query)
        expanded_obj = HyDEService.expand_query(query, domain=domain)
        expanded = expanded_obj.get("search_text", query) if isinstance(expanded_obj, dict) else str(expanded_obj)
        trace = list(state.get("agent_trace", []))
        trace.append(f"classify_and_expand:intent={intent}")
        return {
            "intent": intent,
            "expanded_query": expanded,
            "agent_trace": trace,
        }

    @staticmethod
    def _retrieve_evidence(state: LegalAgentState) -> LegalAgentState:
        from .rag_service import RAGService

        chunks = state.get("chunks", [])
        query = state["query"]
        expanded = state.get("expanded_query", query)

        retrieved = RAGService.search_chunks(chunks, expanded, search_type="hybrid", top_k=5)
        if not retrieved and chunks:
            # Fallback to direct query search without expansion noise
            retrieved = RAGService.search_chunks(chunks, query, search_type="hybrid", top_k=5)
        if not retrieved and chunks:
            # Last resort: supply leading chunks so synthesis remains grounded in workspace docs
            retrieved = [(c, 0.35) for c in chunks[:3]]

        trace = list(state.get("agent_trace", []))
        trace.append(f"retrieve_evidence:chunks={len(retrieved)}")
        return {
            "retrieved": retrieved,
            "agent_trace": trace,
        }

    @classmethod
    def _analyze_clauses_and_risks(cls, state: LegalAgentState) -> LegalAgentState:
        retrieved = state.get("retrieved", [])
        findings: List[str] = []
        seen = set()

        for chunk, _ in retrieved:
            content = chunk.get("content", "")
            doc_title = chunk.get("document_title", "Document")
            page = chunk.get("page_number", 1)
            for pattern, label in cls.RISK_PATTERNS:
                if re.search(pattern, content, re.IGNORECASE) and label not in seen:
                    seen.add(label)
                    findings.append(f"{label} ({doc_title}, p.{page})")

        trace = list(state.get("agent_trace", []))
        trace.append(f"analyze_clauses_and_risks:signals={len(findings)}")
        return {
            "clause_findings": findings,
            "agent_trace": trace,
        }

    @staticmethod
    def _build_citations(retrieved: List[Tuple[Dict[str, Any], float]]) -> List[CitationSchema]:
        citations: List[CitationSchema] = []
        for chunk, score in retrieved[:4]:
            snippet_raw = chunk.get("content", "").replace("\n", " ").strip()
            snippet = snippet_raw[:240]
            citations.append(
                CitationSchema(
                    documentId=str(chunk.get("document_id", "")),
                    documentTitle=str(chunk.get("document_title", "Document")),
                    page=int(chunk.get("page_number", 1)),
                    snippet=f"...{snippet}..." if len(snippet_raw) > 240 else snippet,
                    matchScore=round(min(0.99, max(0.55, float(score) + 0.35)), 2),
                )
            )
        return citations

    @staticmethod
    def _extractive_fallback(
        query: str,
        retrieved: List[Tuple[Dict[str, Any], float]],
        clause_findings: List[str],
        intent: str,
    ) -> Tuple[str, List[str]]:
        if not retrieved:
            return (
                "No matching passages were found in the selected documents. "
                "Please upload a contract or select relevant documents to analyze.",
                [
                    "What are the limitation of liability and indemnification terms?",
                    "Summarize key obligations and payment deadlines.",
                    "Identify termination and governing law clauses.",
                ],
            )

        lines = [f"Grounded findings from your documents ({intent.replace('_', ' ')}):"]
        for chunk, _ in retrieved[:3]:
            title = chunk.get("document_title", "Document")
            page = chunk.get("page_number", 1)
            excerpt = chunk.get("content", "").replace("\n", " ").strip()
            lines.append(f"- **[{title}, Page {page}]**: {excerpt[:320]}")

        if clause_findings:
            lines.append("\n**Detected Contractual Signals & Risks:**")
            for finding in clause_findings[:4]:
                lines.append(f"- {finding}")

        doc_name = retrieved[0][0].get("document_title", "this document")
        follow_ups = [
            f"What are the key risks and liability caps in {doc_name}?",
            f"List all payment terms and renewal deadlines in {doc_name}.",
            f"What compliance or data privacy obligations apply in {doc_name}?",
        ]
        return "\n".join(lines), follow_ups

    @classmethod
    def _synthesize_response(cls, state: LegalAgentState) -> LegalAgentState:
        query = state["query"]
        intent = state.get("intent", "general_qa")
        retrieved = state.get("retrieved", [])
        clause_findings = state.get("clause_findings", [])
        citations = cls._build_citations(retrieved)

        cache_key = redis_cache.build_key(
            "agent_qa",
            json.dumps(
                {
                    "q": query.strip().lower(),
                    "docs": [c.get("document_id") for c, _ in retrieved],
                    "snippets": [c.get("content", "")[:80] for c, _ in retrieved],
                },
                sort_keys=True,
            ),
        )
        cached = redis_cache.get_json(cache_key)
        if cached and isinstance(cached, dict) and cached.get("answer"):
            trace = list(state.get("agent_trace", []))
            trace.append("synthesize_response:cache_hit")
            return {
                "answer": cached["answer"],
                "suggested_questions": cached.get("suggested_questions", []),
                "citations": citations,
                "agent_trace": trace,
                "model_used": cached.get("model_used", "cache"),
            }

        llm = LLMProvider.get_chat_model(temperature=0.1)
        answer: Optional[str] = None
        suggested_questions: List[str] = []
        model_used = "extractive_fallback"

        if llm is not None and retrieved:
            context_blocks = []
            for idx, (chunk, score) in enumerate(retrieved[:5], start=1):
                context_blocks.append(
                    f"[Source {idx} | Title: {chunk.get('document_title', 'Document')} | "
                    f"Page: {chunk.get('page_number', 1)} | Score: {round(score, 3)}]\n"
                    f"{chunk.get('content', '')}"
                )

            signals_block = "\n".join(f"- {f}" for f in clause_findings) if clause_findings else "None flagged automatically."
            system_prompt = (
                "You are DocuMind Legal AI, an enterprise legal document analysis and contract assistant.\n"
                "Rules:\n"
                "1. Answer strictly from the provided source passages. Never invent clauses, numbers, dates, or parties.\n"
                "2. Cite exact document titles and page numbers inline like [Document Title, Page X].\n"
                "3. When analyzing contracts, highlight obligations, monetary caps, deadlines, and potential legal risks.\n"
                "4. Respond as valid JSON with keys:\n"
                '   - "answer": string (well-formatted markdown answer)\n'
                '   - "suggested_questions": array of 3 concise, relevant follow-up questions'
            )
            human_prompt = (
                f"Detected Intent: {intent}\n"
                f"Automated Clause/Risk Signals:\n{signals_block}\n\n"
                f"Source Passages:\n" + "\n\n".join(context_blocks) + "\n\n"
                f"User Question: {query}"
            )
            try:
                resp = llm.invoke([SystemMessage(content=system_prompt), HumanMessage(content=human_prompt)])
                raw_text = LLMProvider.extract_text(resp)
                parsed = cls._parse_json_payload(raw_text)
                if parsed and parsed.get("answer"):
                    answer = str(parsed["answer"]).strip()
                    sq = parsed.get("suggested_questions")
                    if isinstance(sq, list):
                        suggested_questions = [str(x).strip() for x in sq if str(x).strip()][:3]
                elif raw_text.strip():
                    answer = raw_text.strip()
                model_used = LLMProvider.active_provider() or "llm"
            except Exception as exc:
                LLMProvider.mark_temporarily_unavailable(exc)
                answer = None

        if not answer:
            answer, suggested_questions = cls._extractive_fallback(query, retrieved, clause_findings, intent)

        if not suggested_questions:
            suggested_questions = [
                "What are the main legal risks or uncapped liabilities?",
                "What termination notice and renewal deadlines apply?",
                "Summarize the key obligations for each party.",
            ]

        redis_cache.set_json(
            cache_key,
            {
                "answer": answer,
                "suggested_questions": suggested_questions,
                "model_used": model_used,
            },
            ttl_seconds=900,
        )

        trace = list(state.get("agent_trace", []))
        trace.append(f"synthesize_response:model={model_used}")
        return {
            "answer": answer,
            "citations": citations,
            "suggested_questions": suggested_questions,
            "agent_trace": trace,
            "model_used": model_used,
        }

    @staticmethod
    def _parse_json_payload(raw_text: str) -> Optional[Dict[str, Any]]:
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            data = json.loads(cleaned)
            return data if isinstance(data, dict) else None
        except Exception:
            match = re.search(r"\{.*\}", cleaned, re.DOTALL)
            if match:
                try:
                    data = json.loads(match.group(0))
                    return data if isinstance(data, dict) else None
                except Exception:
                    return None
            return None

    def run(
        self,
        query: str,
        chunks: List[Dict[str, Any]],
        target_documents: Optional[List[Any]] = None,
    ) -> Tuple[ChatMessageSchema, Dict[str, Any]]:
        final_state = self._graph.invoke(
            {
                "query": query,
                "chunks": chunks,
                "target_documents": target_documents or [],
                "agent_trace": [],
            }
        )
        msg = ChatMessageSchema(
            id=f"msg_{int(time.time() * 1000)}",
            role="assistant",
            content=final_state["answer"],
            timestamp=datetime.now(timezone.utc).isoformat(),
            citations=final_state.get("citations") or None,
            suggestedQuestions=final_state.get("suggested_questions") or None,
        )
        meta = {
            "intent": final_state.get("intent", "general_qa"),
            "agent_trace": final_state.get("agent_trace", []),
            "clause_findings": final_state.get("clause_findings", []),
            "model_used": final_state.get("model_used", "extractive_fallback"),
        }
        return msg, meta


legal_agent_graph = LegalAgentGraph()
