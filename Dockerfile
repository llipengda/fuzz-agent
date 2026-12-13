# syntax=docker/dockerfile:1.19
ARG UV_VERSION=0.12.24
ARG PEACH_IMAGE=pdli/llm-peach:modern-sdk
FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv
FROM node:22-bookworm-slim AS node
FROM ${PEACH_IMAGE} AS peach-runtime

# Generation compiles C# at runtime, so the final image also needs the SDK.
FROM mcr.microsoft.com/dotnet/sdk:8.0-bookworm-slim AS base
ENV UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_PYTHON_PREFERENCE=only-managed \
    UV_LINK_MODE=copy \
    UV_NO_PROGRESS=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYRIGHT_PYTHON_IGNORE_WARNINGS=1 \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1 \
    DOTNET_NOLOGO=1 \
    NUGET_XMLDOC_MODE=skip
RUN apt-get update \
    && apt-get install -y --no-install-recommends libxml2-utils libgomp1 libpcap0.8 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN --mount=type=cache,target=/root/.cache/uv uv python install 3.13

FROM base AS peach-install
WORKDIR /build
COPY setup.sh ./
COPY shared/agent-reference/llm-peach-sdk.md ./agent-reference/llm-peach-sdk.md
COPY --from=peach-runtime /opt/peach/ /tmp/peach-runtime/
RUN ./setup.sh --runtime-dir /tmp/peach-runtime

FROM base AS dependencies
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY shared/.python-version ./.python-version
# The two editable package directories contain relative links into shared/.
COPY shared/chat-backend/ ./shared/chat-backend/
COPY shared/peach_dsl/ ./shared/peach_dsl/
COPY chat-backend/ ./chat-backend/
COPY peach_dsl/ ./peach_dsl/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable && uv run --no-sync pyright --version

FROM dependencies AS compiled
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
COPY . ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv run --no-sync --with nuitka==4.4.2 python scripts/build_compiled.py --output /compiled
# These distributions were installed to resolve dependencies. Their implementations
# are now supplied by /compiled, not by Python source in site-packages.
RUN rm -rf .venv/lib/python*/site-packages/chat_backend \
    .venv/lib/python*/site-packages/peach_dsl

FROM base AS runtime
WORKDIR /app
# Validator scripts also invoke uv; use the environment installed at build time.
ENV UV_NO_SYNC=1
COPY --from=compiled /compiled/ ./
COPY --from=compiled /app/.venv/ ./.venv/
COPY --from=peach-install /build/peach/ ./peach/
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin fuzz-agent \
    && chmod -R a+rX /app/peach \
    && mkdir -p /app/.cache /app/logs /app/llm \
    && chown -R fuzz-agent:fuzz-agent /app/.cache /app/logs /app/llm
USER fuzz-agent
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["uv", "run", "--no-sync", "python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/models', timeout=3).close()"]
ENTRYPOINT ["uv", "run", "--no-sync"]
CMD ["uvicorn", "chat_backend.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--timeout-graceful-shutdown", "10"]
