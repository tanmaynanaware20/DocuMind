from collections import deque
import threading
import time
from typing import Deque, Dict
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi import Request


class TelemetryTracker:
    """Thread-safe rolling window request counter, status breakdown, and latency percentile calculator."""

    def __init__(self, max_samples: int = 500):
        self._latencies_ms: Deque[float] = deque(maxlen=max_samples)
        self._total_requests: int = 0
        self._status_counts: Dict[str, int] = {"2xx": 0, "4xx": 0, "5xx": 0}
        self._lock = threading.Lock()

    def record(self, latency_ms: float, status_code: int = 200) -> None:
        with self._lock:
            self._total_requests += 1
            self._latencies_ms.append(max(0.0, latency_ms))
            if 200 <= status_code < 300:
                self._status_counts["2xx"] += 1
            elif 400 <= status_code < 500:
                self._status_counts["4xx"] += 1
            elif status_code >= 500:
                self._status_counts["5xx"] += 1

    @property
    def total_requests(self) -> int:
        with self._lock:
            return self._total_requests

    def status_counts(self) -> Dict[str, int]:
        with self._lock:
            return dict(self._status_counts)

    def percentile_latency_ms(self, percentile: float) -> float:
        with self._lock:
            if not self._latencies_ms:
                return 0.0
            ordered = sorted(self._latencies_ms)
        idx = min(len(ordered) - 1, max(0, int(percentile * (len(ordered) - 1))))
        return round(ordered[idx], 2)

    def p50_latency_ms(self) -> float:
        return self.percentile_latency_ms(0.50)

    def p95_latency_ms(self) -> float:
        return self.percentile_latency_ms(0.95)


telemetry_tracker = TelemetryTracker()


class TelemetryMiddleware(BaseHTTPMiddleware):
    """Records API request durations, status classes, and emits X-Response-Time-Ms headers."""

    def __init__(self, app, tracker: TelemetryTracker = telemetry_tracker):
        super().__init__(app)
        self.tracker = tracker

    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self.tracker.record(elapsed_ms, status_code=response.status_code)
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.2f}"
        return response
