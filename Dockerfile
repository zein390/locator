FROM node:22-bookworm-slim AS web
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
# Both the Mini App and /api are served on this deployment's HTTPS origin.
RUN VITE_API_URL=. npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock && useradd --create-home locator && chown locator:locator /app
RUN python -c "import pyarrow.parquet, pyarrow.compute"
COPY backend/*.py ./
COPY backend/CDLA-Permissive-2.0.txt ./
COPY --from=web /build/dist ./web
USER locator
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn railway_app:create_app --factory --host 0.0.0.0 --port \"${PORT:-8080}\" --workers 1"]
