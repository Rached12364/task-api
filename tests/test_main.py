import json

import fakeredis
import pytest
import redis
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client(monkeypatch):
    """Each test gets an empty fake Redis, so no server is needed."""
    monkeypatch.setattr(main, "db", fakeredis.FakeRedis(decode_responses=True))
    return TestClient(main.app)


def test_health_and_ready(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").status_code == 200


def test_task_lifecycle(client):
    task = client.post("/tasks", json={"title": "Learn Docker"}).json()
    url = f"/tasks/{task['id']}"
    assert client.get(url).json() == {"id": task["id"], "title": "Learn Docker", "done": False}
    assert client.put(url, json={"title": "Learn Docker", "done": True}).json()["done"] is True
    assert len(client.get("/tasks").json()) == 1
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404


def test_empty_title_is_rejected(client):
    assert client.post("/tasks", json={"title": ""}).status_code == 422


def test_unknown_task_returns_404(client):
    assert client.get("/tasks/nope").status_code == 404
    assert client.put("/tasks/nope", json={"title": "x"}).status_code == 404
    assert client.delete("/tasks/nope").status_code == 404


def test_metrics_count_requests(client):
    client.get("/tasks/nope")
    body = client.get("/metrics").text
    assert 'http_requests_total{method="GET",path="/tasks/{task_id}",status="404"}' in body
    assert "http_request_duration_seconds_bucket" in body


def test_logs_are_json_with_trace_id(client, caplog):
    client.get("/tasks")
    records = [r for r in caplog.records if r.name == "task-api"]
    entry = json.loads(records[-1].message)
    assert entry["path"] == "/tasks" and entry["status"] == 200
    assert int(entry["trace_id"], 16) != 0


def test_redis_down(client, monkeypatch):
    def fail(*_args):
        raise redis.ConnectionError("down")

    monkeypatch.setattr(main.db, "ping", fail)
    monkeypatch.setattr(main.db, "hvals", fail)
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 503
    assert client.get("/tasks").status_code == 500
