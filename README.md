# Task API

A small REST API to manage tasks, used to practice DevOps end to end: tests, CI/CD, Docker, Kubernetes, observability and security scans.

**Stack:** Python (FastAPI), Redis, Docker, Kubernetes (kind), GitHub Actions, Prometheus, Grafana, OpenTelemetry, Jaeger, Bandit, OWASP ZAP.

## Run with Docker Compose

```bash
docker compose up --build
```

| Service | URL |
|---|---|
| API documentation | http://localhost:8000/docs |
| Metrics | http://localhost:8000/metrics |
| Prometheus | http://localhost:9090 |
| Grafana dashboard | http://localhost:3000/d/task-api |
| Jaeger traces | http://localhost:16686 |

Read the JSON logs with `docker compose logs api`.

## Run locally without Compose

Requires Python 3.13 and Docker (for Redis).

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
docker run -d --name redis -p 6379:6379 redis:7-alpine
uvicorn app.main:app --reload
```

## Tests and static scan

```bash
pytest -v
ruff check .
bandit -r app
```

## API examples

| Method | Path | Description |
|---|---|---|
| GET | `/tasks` | List tasks |
| POST | `/tasks` | Create a task |
| GET | `/tasks/{id}` | Read a task |
| PUT | `/tasks/{id}` | Update a task |
| DELETE | `/tasks/{id}` | Delete a task |
| GET | `/health`, `/ready` | Kubernetes probes |

```bash
curl -X POST localhost:8000/tasks -H "Content-Type: application/json" -d '{"title":"Learn Docker"}'
curl localhost:8000/tasks
```

On Windows, use Git Bash for these commands, or the `/docs` page.

## Deploy to Kubernetes with kind

```bash
docker build -t task-api:local .
kind create cluster --name devops
kind load docker-image task-api:local --name devops
kubectl apply -f k8s/
kubectl rollout status deployment/task-api
kubectl port-forward service/task-api 8080:80
```

The API is then on http://localhost:8080/docs. Delete the cluster with `kind delete cluster --name devops`.

## CI/CD

Each pull request runs lint, unit tests, the SAST scan, the image build, a deployment to a temporary kind cluster and the DAST scan. A push to `main` also publishes the image to Docker Hub. The scan reports are in the artifacts of each run.

Repository secrets needed: `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`.

## Known limits

- Redis has no persistent volume, so tasks are lost when it restarts.
- The API has no authentication.
- Prometheus, Grafana and Jaeger run with Docker Compose, not in Kubernetes.
