# Single-image build: frontend built, served by the FastAPI backend.
FROM node:22-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-noto fonts-noto-nastaliq-urdu libnss3 libatk1.0-0 libatk-bridge2.0-0 \
    libcups2 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 \
    libxrandr2 libgbm1 libasound2 libpango-1.0-0 libcairo2 \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install -r /app/backend/requirements.txt \
    && python -m playwright install chromium
COPY backend/ /app/backend/
COPY templates/ /app/templates/
COPY --from=frontend /build/frontend/dist /app/frontend/dist
ENV BROCHURE_FRONTEND_DIST=/app/frontend/dist \
    BROCHURE_TEMPLATES_DIR=/app/templates \
    BROCHURE_DATA_DIR=/data
EXPOSE 8000
RUN useradd -m appuser && mkdir -p /data && chown -R appuser /app /data
USER appuser
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" || exit 1
CMD ["python","-m","uvicorn","app.main:app","--app-dir","/app/backend","--host","0.0.0.0","--port","8000"]
