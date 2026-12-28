FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml alembic.ini ./
COPY alembic ./alembic
COPY app ./app

# Supply the actual checkout SHA at build time; unknown when unavailable.
ARG BUILD_REVISION=unknown
LABEL org.opencontainers.image.revision=$BUILD_REVISION
RUN printf '%s\n' "$BUILD_REVISION" > app/_build_revision

RUN pip install --no-cache-dir . \
    && adduser --disabled-password --gecos "" appuser \
    && mkdir -p /var/lib/harness/uploads \
    && chown -R appuser:appuser /app /var/lib/harness/uploads

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
