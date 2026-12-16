FROM python:3.12.16-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.16 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first so code changes don't invalidate this layer.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev

# The code stays owned by root; Kit can write only to /app/data (memory, if you turn it on).
RUN useradd --create-home --uid 10001 kit && mkdir /app/data && chown kit /app/data
USER kit

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8080
CMD ["kitbot"]
