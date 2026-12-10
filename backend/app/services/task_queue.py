import uuid
import time
from typing import Dict, Any, Optional
from enum import Enum
from .redis_cache import redis_cache


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class TaskQueueDispatcher:
    """
    Asynchronous task queue state dispatcher backed by Redis
    with automatic in-memory fallback when Redis is unreachable.
    """

    def __init__(self):
        self._tasks: Dict[str, Dict[str, Any]] = {}

    def _persist(self, task_id: str, payload: Dict[str, Any]) -> None:
        self._tasks[task_id] = payload
        redis_cache.set_json(f"documind:task:{task_id}", payload, ttl_seconds=3600)

    def enqueue_document_ingestion(self, document_id: str, file_name: str, file_size: int) -> str:
        task_id = f"task_ingest_{uuid.uuid4().hex[:10]}"
        payload = {
            "task_id": task_id,
            "task_type": "document_ingestion",
            "document_id": document_id,
            "file_name": file_name,
            "file_size": file_size,
            "status": TaskStatus.PENDING.value,
            "progress": 0,
            "enqueued_at": time.time(),
            "completed_at": None,
            "result": None,
            "error": None,
        }
        self._persist(task_id, payload)
        return task_id

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        cached = redis_cache.get_json(f"documind:task:{task_id}")
        if cached:
            return cached
        return self._tasks.get(task_id)

    def update_progress(self, task_id: str, progress: int, status: TaskStatus = TaskStatus.PROCESSING):
        task = self.get_task(task_id)
        if task:
            task["progress"] = min(100, max(0, progress))
            task["status"] = status.value if isinstance(status, TaskStatus) else str(status)
            if progress >= 100:
                task["status"] = TaskStatus.SUCCESS.value
                task["completed_at"] = time.time()
            self._persist(task_id, task)

    def complete_task(self, task_id: str, result: Optional[Dict[str, Any]] = None) -> None:
        """Mark an ingestion task as completed and persist optional result telemetry."""
        task = self.get_task(task_id)
        if task:
            task["progress"] = 100
            task["status"] = TaskStatus.SUCCESS.value
            task["completed_at"] = time.time()
            if result is not None:
                task["result"] = result
            self._persist(task_id, task)

    def fail_task(self, task_id: str, error_message: str):
        task = self.get_task(task_id)
        if task:
            task["status"] = TaskStatus.FAILED.value
            task["error"] = error_message
            task["completed_at"] = time.time()
            self._persist(task_id, task)


task_dispatcher = TaskQueueDispatcher()
