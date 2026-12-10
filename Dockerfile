# The helpdesk web app (React + assistant-ui), built into api/static/app.
FROM node:24-slim AS web
WORKDIR /src
COPY web/package.json web/package-lock.json ./web/
RUN cd web && npm ci --no-audit --no-fund
COPY web ./web
COPY api/static/suggestions.json ./api/static/suggestions.json
RUN cd web && npm test && npm run build

FROM python:3.12-slim
LABEL project=antara

WORKDIR /app

COPY pyproject.toml ./
COPY common ./common
COPY api ./api
COPY --from=web /src/api/static/app ./api/static/app
COPY ingest ./ingest
COPY agent ./agent
COPY gateway ./gateway
COPY reconciler ./reconciler
COPY notify ./notify
COPY governance ./governance
COPY loadtest ./loadtest
COPY scripts/warm.py ./scripts/warm.py
COPY scripts/history.py scripts/seed_history.py scripts/purge_test_accounts.py scripts/access_plan.py scripts/seed_access.py ./scripts/

RUN pip install --no-cache-dir .

CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8000"]
