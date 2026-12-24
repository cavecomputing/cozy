FROM python:3.14-slim AS source

WORKDIR /source

COPY . .

# Capture only the commit and branch exposed by .dockerignore, then discard the
# Git metadata so neither it nor the repository history reaches the runtime image.
RUN python nanook/build_info.py > .nanook-commit \
 && rm -rf .git


FROM python:3.14-slim

ARG UID=1000
ARG GID=1000

RUN apt-get update && apt-get install -y --no-install-recommends \
    gosu \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd -g "${GID}" nanook \
 && useradd -m -u "${UID}" -g nanook nanook

WORKDIR /app

# A numbered uv, so the same commit builds the same image next month: `latest`
# moved to whatever uv shipped that day. Bump it along with the other
# dependencies.
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /uvx /bin/

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY --from=source /source .

RUN mkdir -p /data/characters /data/personas /data/themes /data/thumbs \
 && chown -R nanook:nanook /app /data

ENV NANOOK_DATA_DIR=/data
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 5000

ENTRYPOINT ["/app/docker/entrypoint.sh"]
# --timeout 0 disables the worker timeout so long-running SSE streams from slow
# local backends aren't killed mid-response (gthread's default is 30s). See #6.
# A reply being followed holds one thread until it ends, and each open page or
# device following one is another, so four were all taken by four followers
# and every other request, Stop among them, waited for a reply to finish.
# docker/gunicorn.conf.py prints Nanook's banner once gunicorn is listening.
CMD ["gunicorn", "--config", "docker/gunicorn.conf.py", "--bind", "0.0.0.0:5000", "--worker-class", "gthread", "--threads", "16", "--timeout", "0", "app:app"]
