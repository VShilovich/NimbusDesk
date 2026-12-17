FROM python:3.12.12-slim-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.11.2 /uv /usr/local/bin/uv
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock* ./
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ -f uv.lock ]; then uv lock --check; else uv lock; fi

FROM base AS runtime
ARG GROUP
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --only-group "${GROUP}" --no-install-project
RUN useradd --create-home --uid 10001 nimbus
USER nimbus
ENV HF_HOME=/home/nimbus/.cache/huggingface
COPY nimbus/load_model.py ./nimbus/
RUN if [ "${GROUP}" = "agent" ]; then python -m nimbus.load_model; fi
COPY nimbus/edge_model.py ./nimbus/
RUN if [ "${GROUP}" = "agent" ]; then python -m nimbus.edge_model; fi
ENV HF_HUB_OFFLINE=1

COPY nimbus/*.py nimbus/*.sql nimbus/*.yaml ./nimbus/
