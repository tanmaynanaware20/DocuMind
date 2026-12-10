import pytest
from fastapi.testclient import TestClient
from backend.app.main import app

client = TestClient(app)

def test_metrics_prometheus_exposition():
    # Trigger a request first so rolling latency and request counters are populated
    health_res = client.get("/api/health/live")
    assert health_res.status_code == 200
    assert "X-Response-Time-Ms" in health_res.headers

    res = client.get("/api/metrics")
    assert res.status_code == 200
    assert "text/plain" in res.headers["content-type"]
    content = res.text
    assert "# HELP documind_documents_total" in content
    assert "# TYPE documind_documents_total gauge" in content
    assert "documind_documents_total" in content
    assert "documind_pages_total" in content
    assert "documind_chunks_total" in content
    assert "documind_conversations_total" in content
    assert "documind_uptime_seconds" in content
    assert "documind_requests_total" in content
    assert "documind_p95_latency_ms" in content
    assert "documind_cache_connected" in content
