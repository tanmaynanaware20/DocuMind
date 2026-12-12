import pytest
from fastapi.testclient import TestClient
from fastapi import FastAPI
from backend.app.middleware.rate_limiter import RateLimiterMiddleware

def test_rate_limiter_allows_under_limit():
    test_app = FastAPI()
    test_app.add_middleware(RateLimiterMiddleware, default_limit=5, window_seconds=10)

    @test_app.get("/test")
    def sample():
        return {"ok": True}

    client = TestClient(test_app)
    for _ in range(4):
        res = client.get("/test")
        assert res.status_code == 200
        assert "X-RateLimit-Limit" in res.headers
        assert "X-RateLimit-Remaining" in res.headers

def test_rate_limiter_blocks_over_limit():
    test_app = FastAPI()
    test_app.add_middleware(RateLimiterMiddleware, default_limit=2, window_seconds=10)

    @test_app.get("/test-limit")
    def sample():
        return {"ok": True}

    client = TestClient(test_app)
    assert client.get("/test-limit").status_code == 200
    assert client.get("/test-limit").status_code == 200
    res3 = client.get("/test-limit")
    assert res3.status_code == 429
    assert "Retry-After" in res3.headers


def test_rate_limiter_exempts_health_probes():
    test_app = FastAPI()
    test_app.add_middleware(RateLimiterMiddleware, default_limit=1, window_seconds=60)

    @test_app.get("/api/health/live")
    def live():
        return {"status": "alive"}

    @test_app.get("/api/health/ready")
    def ready():
        return {"status": "ready"}

    client = TestClient(test_app)
    for _ in range(5):
        assert client.get("/api/health/live").status_code == 200
        assert client.get("/api/health/ready").status_code == 200


def test_rate_limiter_prunes_stale_clients():
    middleware = RateLimiterMiddleware(FastAPI(), default_limit=5, window_seconds=10)
    middleware.clients["10.0.0.1"] = [1.0, 2.0]
    middleware.clients["10.0.0.2"] = [1000.0]

    middleware._prune_stale_clients(window_start=500.0)
    assert "10.0.0.1" not in middleware.clients
    assert "10.0.0.2" in middleware.clients
