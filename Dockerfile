# us-screener: one image, two roles (web = uvicorn, worker = deploy/worker.py).
# Built for linux/arm64 (Oracle Ampere) but nothing here is arch-specific.
#
#   docker compose -f deploy/docker-compose.yml build

# ---- builder: resolve and install wheels into a venv -----------------------
FROM python:3.13-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /venv
ENV PATH="/venv/bin:$PATH"
COPY requirements.lock /tmp/req/
# binary wheels only: if one is missing for aarch64 the build fails loudly
# instead of silently compiling for twenty minutes.
# Exact versions from requirements.lock (no resolver surprises on the server).
RUN pip install --only-binary=:all: --no-deps -r /tmp/req/requirements.lock

# ---- runtime ---------------------------------------------------------------
FROM python:3.13-slim
ENV PATH="/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    XDG_CACHE_HOME=/tmp/.cache
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
COPY --from=builder /venv /venv
WORKDIR /app
COPY screener/ screener/
COPY web/ web/
COPY migrations/ migrations/
COPY schema.sql ./
COPY deploy/worker.py deploy/worker.py
USER 10001:10001
EXPOSE 8000
# Overridden per service in deploy/docker-compose.yml.
CMD ["uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
