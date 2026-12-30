FROM python:3.14-slim AS builder

WORKDIR /app/

# Install uv
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#installing-uv
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/

# Compile bytecode
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#compiling-bytecode
ENV UV_COMPILE_BYTECODE=1

# uv Cache
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#caching
ENV UV_LINK_MODE=copy

COPY ./pyproject.toml ./uv.lock /app/

RUN uv sync --frozen --no-dev --no-install-project --no-cache


# Has to be the same image as above, the environment links to its Python
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1

WORKDIR /app/

# Place executables in the environment at the front of the path
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#using-the-environment
ENV PATH="/app/.venv/bin:$PATH"

ENV PYTHONPATH=/app

COPY --from=builder /app/.venv /app/.venv
COPY ./alembic.ini /app/
COPY ./app /app/app

ENV ENVIRONMENT=production

EXPOSE 8000

# The first start may have to wait for the database and migrate it
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"]

CMD ["fastapi", "run", "--workers", "4", "app/main.py"]
