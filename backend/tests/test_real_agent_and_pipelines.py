import io
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services.diff_engine import WordLevelDiffEngine
from backend.app.services.extraction_service import ExtractionService
from backend.app.services.legal_agent import legal_agent_graph
from backend.app.services.redis_cache import RedisCacheService

client = TestClient(app)


def test_health_reports_langgraph_and_cache():
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["agentFramework"] == "LangGraph + LangChain"
    assert "cache" in data
    assert "databaseDialect" in data


def test_legal_agent_graph_grounded_on_custom_contract():
    chunks = [
        {
            "document_id": "doc_custom_nda",
            "document_title": "Acme Mutual NDA 2026",
            "page_number": 2,
            "content": (
                "Section 5. Limitation of Liability: Neither party's liability under this NDA "
                "shall exceed $250,000, except for uncapped breaches of Confidentiality under Section 3."
            ),
        },
        {
            "document_id": "doc_custom_nda",
            "document_title": "Acme Mutual NDA 2026",
            "page_number": 4,
            "content": (
                "Section 8. Governing Law: This Agreement is governed by the laws of the State of California, "
                "and disputes shall be resolved in San Francisco County."
            ),
        },
    ]
    msg, meta = legal_agent_graph.run(
        query="What is the liability cap and governing law in Acme Mutual NDA?",
        chunks=chunks,
    )
    assert msg.role == "assistant"
    assert len(msg.content) > 20
    # Must reference the actual custom contract rather than hardcoded MSA text
    assert "Acme Mutual NDA" in msg.content or "$250,000" in msg.content or "California" in msg.content
    assert msg.citations and msg.citations[0].documentId == "doc_custom_nda"
    assert any(step.startswith("classify_and_expand") for step in meta["agent_trace"])
    assert any(step.startswith("analyze_clauses_and_risks") for step in meta["agent_trace"])


def test_dynamic_extraction_without_hardcoded_demo_names():
    contract = (
        "SOFTWARE LICENSE AGREEMENT\n"
        "Effective Date: March 15, 2026.\n"
        "Between Horizon Robotics Corp. and Apex Manufacturing LLC.\n"
        "Authorized Signatory: Elena Alvarez (VP Legal).\n"
        "Section 2. License Fee: Customer shall pay $180,000 USD annually, Net 15 days.\n"
        "Section 6. Indemnification: Vendor provides uncapped IP indemnification.\n"
    )
    res = ExtractionService.extract_structured_data("doc_horizon", "Horizon License", contract)
    assert "Elena Alvarez" in res.person_names
    assert any("Horizon Robotics" in org for org in res.organization_names)
    assert not any("DocuMind AI Inc." in org for org in res.organization_names)
    assert any("$180,000" in m["amount"] for m in res.monetary_values)
    assert any(c.get("risk_level") == "high" for c in res.critical_clauses)


def test_dynamic_contract_comparison_reflects_actual_inputs():
    text_a = (
        "Section 1. Term: Initial term is 12 months.\n"
        "Section 2. Liability: Capped at $100,000.\n"
    )
    text_b = (
        "Section 1. Term: Initial term is 24 months.\n"
        "Section 2. Liability: Capped at $750,000 with uncapped indemnification.\n"
        "Section 3. Governing Law: Governed by Texas law.\n"
    )
    comp = WordLevelDiffEngine.compare_documents(
        "doc_a", "Vendor Draft A", text_a,
        "doc_b", "Vendor Draft B", text_b,
    )
    assert comp["docA"]["title"] == "Vendor Draft A"
    assert comp["docB"]["title"] == "Vendor Draft B"
    assert comp["totalChanges"] >= 2
    assert comp["additionsCount"] >= 1
    assert comp["modificationsCount"] >= 1
    # Verify summary & differences reflect actual documents, not hardcoded MSA v1/v2
    joined_diffs = " ".join(comp["keyDifferences"])
    assert "DocuMind" not in comp["aiExecutiveSummary"]
    assert "750,000" in joined_diffs or "Texas" in joined_diffs or "24 months" in joined_diffs


def test_upload_chunks_and_chat_query_end_to_end():
    contract_bytes = (
        b"VENDOR DATA PROCESSING ADDENDUM\n\n"
        b"Section 1. Scope: Applies to Zenith BioLabs Ltd. data processing.\n\n"
        b"Section 2. Breach Notification: Processor must notify Controller within 48 hours of any security incident.\n\n"
        b"Section 3. Liability Cap: Maximum aggregate liability is $900,000 USD.\n"
    )
    upload_res = client.post(
        "/api/documents/upload",
        files={"file": ("zenith_dpa.txt", io.BytesIO(contract_bytes), "text/plain")},
        data={"title": "Zenith BioLabs DPA"},
    )
    assert upload_res.status_code == 200
    payload = upload_res.json()
    doc_id = payload["document"]["id"]
    assert payload["chunksIndexed"] >= 1
    assert "Zenith" in payload["document"]["summary"] or "48 hours" in payload["document"]["summary"] or payload["document"]["wordCount"] > 20

    chat_res = client.post(
        "/api/chat/query",
        json={
            "query": "What is the breach notification window and liability cap in Zenith BioLabs DPA?",
            "documentIds": [doc_id],
        },
    )
    assert chat_res.status_code == 200
    chat_data = chat_res.json()
    assert chat_data["assistantMessage"]["citations"][0]["documentId"] == doc_id
    assert "agentMeta" in chat_data


def test_redis_cache_service_fallback_roundtrip():
    cache = RedisCacheService(redis_url="redis://127.0.0.1:6399/0", ttl_seconds=60)
    key = cache.build_key("test", "sample_query")
    cache.set_json(key, {"answer": "ok", "score": 0.99})
    assert cache.get_json(key) == {"answer": "ok", "score": 0.99}
    cache.delete(key)
    assert cache.get_json(key) is None
