# Stage 1: Build React + Vite frontend
FROM node:20-slim AS frontend-builder
WORKDIR /frontend
COPY next_frontend/package*.json ./
RUN npm ci
COPY next_frontend/ ./
RUN npm run build

# Stage 2: Python FastAPI + AI Recognition Backend
FROM python:3.10-slim
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir "setuptools<81" \
    && pip install --no-cache-dir -r requirements.txt

COPY . .
COPY --from=frontend-builder /frontend/dist ./static

RUN mkdir -p database database/backups faces exports

EXPOSE 8000

CMD ["sh", "-c", "uvicorn fastapi_app:app --host 0.0.0.0 --port ${PORT:-8000}"]
