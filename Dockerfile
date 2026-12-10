FROM python:3.12-alpine AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/
WORKDIR /app
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_NO_DEV=1 UV_NO_CACHE=1
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-install-project
COPY README.md LICENSE ./
COPY backend backend
RUN uv sync --locked --no-editable

FROM python:3.12-alpine

RUN apk add --no-cache git \
    && adduser -D -u 10001 graphlab \
    && mkdir -p /var/lib/graphlab \
    && chown graphlab:graphlab /var/lib/graphlab
WORKDIR /app
ENV PYTHONUNBUFFERED=1 SDLC_WORK_ROOT=/var/lib/graphlab
COPY --from=build /opt/venv /opt/venv
COPY workflows workflows

USER graphlab
EXPOSE 8000
CMD ["/opt/venv/bin/uvicorn", "sdlc_graph.api:app", "--host", "0.0.0.0", "--port", "8000"]
