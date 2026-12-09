# CoTaste team server: website + API in one container. Data lives in /data (mount a volume).
FROM node:22-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN node node_modules/vite/bin/vite.js build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.lock backend/requirements.lock
RUN pip install --no-cache-dir -r backend/requirements.lock
COPY backend/app backend/app
COPY clients clients
COPY --from=web /app/frontend/dist frontend/dist
ENV COTASTE_MODE=hosted \
    DATABASE_PATH=/data/cotaste.db \
    COTASTE_STATIC_DIR=/app/frontend/dist \
    PORT=8000
VOLUME /data
EXPOSE 8000
WORKDIR /app/backend
CMD ["sh", "-c", "exec uvicorn app.server:site --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*' --no-access-log"]
