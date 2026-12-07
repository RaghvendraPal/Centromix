# syntax=docker/dockerfile:1
# Self-hosted Swagger UI assets: pinned, install scripts off (no telemetry), copied into the runtime image.
FROM node:20-alpine AS swaggerui
ENV SCARF_ANALYTICS=false
RUN npm install --prefix /s --ignore-scripts --no-audit --no-fund swagger-ui-dist@5.17.14

FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml .
# install only third-party deps (code is copied below, not pip-installed)
RUN python -c "import tomllib;print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > /tmp/req.txt \
 && pip install -r /tmp/req.txt

FROM base AS test
ENV CENTROMIX_APM_DIR=/app/.apm
RUN pip install pytest pytest-asyncio httpx openapi-spec-validator
COPY app ./app
COPY tests ./tests
COPY pyproject.toml .
COPY --from=plugins . /plugins
COPY --from=apm . /app/.apm
CMD ["python", "-m", "pytest", "-q"]

FROM base AS runtime
ENV CENTROMIX_APM_DIR=/app/.apm
RUN useradd -r -u 10001 hub && mkdir -p /app/.data && chown hub /app/.data
# Git MCP (stdio, started by the hub on demand): `git` plus mcp-server-git in its own venv, so its `mcp` version
# can never clash with the hub's. Repositories are mounted at /repos (see docker-compose.yml, GIT_REPOS_DIR).
RUN apt-get update && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/* \
 && python -m venv /opt/mcp-git && /opt/mcp-git/bin/pip install --no-cache-dir mcp-server-git \
 && ln -s /opt/mcp-git/bin/mcp-server-git /usr/local/bin/mcp-server-git \
 && git config --system --add safe.directory '*'
COPY app ./app
COPY --from=plugins . /plugins
COPY --from=apm . /app/.apm
COPY --from=swaggerui /s/node_modules/swagger-ui-dist/swagger-ui-bundle.js /s/node_modules/swagger-ui-dist/swagger-ui.css /s/node_modules/swagger-ui-dist/favicon-32x32.png /app/app/static/swagger/
USER hub
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=12 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/healthz')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
