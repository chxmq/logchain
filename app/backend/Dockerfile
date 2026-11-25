# syntax=docker/dockerfile:1.7

# ---------- builder ----------
# Installs the exact, hash-verified dependency set into a virtualenv.
# requirements.txt is generated from the lockfile (see README, "Dependencies");
# pip refuses any file whose hash does not match.
FROM python:3.12-slim-bookworm AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --require-hashes --no-deps --only-binary=:all: -r requirements.txt


# ---------- runtime ----------
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PORT=8010

# A system account with no shell and no home.  The service keeps no state on
# disk: analyses, documents and embeddings all live in the database, so the
# root filesystem can be mounted read-only (uploads spool to /tmp).
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY main.py ./
COPY app ./app

USER 10001
EXPOSE 8010

# Liveness only: is the process answering.  Whether its dependencies are up
# is what /readyz reports.
HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8010') + '/healthz', timeout=3)"]

# One worker: analyses run as in-process background jobs.  Scale by running
# more containers behind a load balancer, not more workers in this one.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"$PORT\" --no-server-header --timeout-keep-alive 15 --timeout-graceful-shutdown 25 --limit-concurrency 200"]
