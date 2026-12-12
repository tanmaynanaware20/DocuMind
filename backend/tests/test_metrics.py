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
    assert 'documind_requests_status_total{class="2xx"}' in content
    assert 'documind_requests_status_total{class="4xx"}' in content
    assert 'documind_requests_status_total{class="5xx"}' in content
    assert "documind_p50_latency_ms" in content
    assert "documind_p95_latency_ms" in content
    assert "documind_cache_connected" in content


def test_telemetry_tracker_percentiles_and_status_counts():
    from backend.app.middleware.telemetry import TelemetryTracker

    tracker = TelemetryTracker(max_samples=10)
    for lat in (10.0, 20.0, 30.0, 40.0, 100.0):
        tracker.record(lat, status_code=200)
    tracker.record(55.0, status_code=404)
    tracker.record(80.0, status_code=503)

    assert tracker.total_requests == 7
    assert tracker.p50_latency_ms() == 40.0
    assert tracker.p95_latency_ms() >= 80.0
    counts = tracker.status_counts()
    assert counts == {"2xx": 5, "4xx": 1, "5xx": 1}
