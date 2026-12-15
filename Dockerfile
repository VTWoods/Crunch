# Stage 1: Build TypeScript React PWA
FROM node:20-alpine AS frontend-builder
WORKDIR /build/frontend

COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# Stage 2: Python FastAPI runtime serving API + PWA bundle
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CRUNCH_DATA_DIR=/data \
    FRONTEND_DIST_DIR=/app/frontend/dist \
    GEMINI_MODEL=gemini-3.5-flash-lite \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN mkdir -p /app /data/uploads \
    && python -m venv /app/.venv

COPY backend/requirements.txt ./backend/requirements.txt
RUN /app/.venv/bin/pip install --no-cache-dir -r backend/requirements.txt

COPY backend/app ./backend/app
COPY --from=frontend-builder /build/frontend/dist ./frontend/dist

RUN chmod -R a+rX /app && chmod -R a+rwX /data

# Runs cleanly under rootless Podman (container UID 0 maps to unprivileged host user
# and keeps bind-mounted /data volumes directly writable) as well as Docker.
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

WORKDIR /app/backend
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
