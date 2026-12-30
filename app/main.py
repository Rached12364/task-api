"""Task API: a small REST service with metrics, JSON logs and tracing."""
import json
import logging
import os
import time
import uuid

import redis
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

# --- Logs: one JSON object per line on stdout ---
logger = logging.getLogger("task-api")
logger.setLevel(logging.INFO)
logger.addHandler(logging.StreamHandler())


def log(level: int, message: str, **fields) -> None:
    trace_id = format(trace.get_current_span().get_span_context().trace_id, "032x")
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
             "level": logging.getLevelName(level), "message": message,
             "trace_id": trace_id, **fields}
    logger.log(level, json.dumps(entry))


# --- Metrics: read by Prometheus on /metrics ---
REQUESTS = Counter("http_requests_total", "Number of requests", ["method", "path", "status"])
LATENCY = Histogram("http_request_duration_seconds", "Response time", ["method", "path"])

# --- Tracing: sent to Jaeger only when an endpoint is configured ---
provider = TracerProvider()  # the service name comes from OTEL_SERVICE_NAME
if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)
tracer = trace.get_tracer("task-api")

# --- Storage: Redis is shared by all the replicas of the API ---
db = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379"),
                          decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
KEY = "tasks"

app = FastAPI(title="Task API", version="1.0.0")


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    done: bool = False


class Task(TaskIn):
    id: str


@app.middleware("http")
async def observe(request: Request, call_next):
    """Measure and log every request."""
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:  # noqa: BLE001 (every error must be logged)
        log(logging.ERROR, "unhandled error", error=type(exc).__name__, detail=str(exc))
        response = JSONResponse({"detail": "Internal server error"}, status_code=500)
    duration = time.perf_counter() - start
    # Use the route (/tasks/{task_id}), not the real URL, to keep few time series
    path = getattr(request.scope.get("route"), "path", "unmatched")
    REQUESTS.labels(request.method, path, response.status_code).inc()
    LATENCY.labels(request.method, path).observe(duration)
    log(logging.ERROR if response.status_code >= 500 else logging.INFO, "request",
        method=request.method, path=path, status=response.status_code,
        duration_ms=round(duration * 1000, 2))
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


def load(task_id: str) -> Task:
    with tracer.start_as_current_span("redis.get_task"):
        raw = db.hget(KEY, task_id)
    if raw is None:
        raise HTTPException(404, "Task not found")
    return Task.model_validate_json(raw)


def save(task: Task) -> Task:
    with tracer.start_as_current_span("redis.save_task"):
        db.hset(KEY, task.id, task.model_dump_json())
    return task


@app.get("/health")
def health():
    """Liveness: the process is running."""
    return {"status": "ok"}


@app.get("/ready")
def ready():
    """Readiness: the API can reach Redis."""
    try:
        db.ping()
    except redis.RedisError as exc:
        raise HTTPException(503, "Redis unavailable") from exc
    return {"status": "ready"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/tasks")
def list_tasks() -> list[Task]:
    with tracer.start_as_current_span("redis.list_tasks"):
        return [Task.model_validate_json(raw) for raw in db.hvals(KEY)]


@app.post("/tasks", status_code=201)
def create_task(data: TaskIn) -> Task:
    return save(Task(id=uuid.uuid4().hex, **data.model_dump()))


@app.get("/tasks/{task_id}")
def get_task(task_id: str) -> Task:
    return load(task_id)


@app.put("/tasks/{task_id}")
def update_task(task_id: str, data: TaskIn) -> Task:
    load(task_id)
    return save(Task(id=task_id, **data.model_dump()))


@app.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: str) -> None:
    if not db.hdel(KEY, task_id):
        raise HTTPException(404, "Task not found")


FastAPIInstrumentor.instrument_app(app, excluded_urls="health,ready,metrics")
