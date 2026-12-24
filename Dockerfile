FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /usr/local/bin/uv

WORKDIR /app
# Dependencies first, so rebuilding after a code change reuses this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY main.py ./
COPY src ./src

ENV PATH="/app/.venv/bin:$PATH" \
    DB_PATH=/data/openbankflow.db

# The database lives in the /data volume. The user is chosen in compose.yaml so that the
# files in ./data belong to the host user.
CMD ["python", "main.py"]
