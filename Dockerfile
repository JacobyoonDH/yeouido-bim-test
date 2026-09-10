FROM node:24-bookworm-slim AS frontend
WORKDIR /build
RUN npm install -g pnpm@11.19.0
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY src ./src
COPY scripts/prepare-assets.mjs ./scripts/prepare-assets.mjs
COPY index.html tsconfig.json vite.config.ts ./
RUN pnpm prepare-assets && pnpm build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BIM_DEPLOYMENT_MODE=test BIM_DB_PATH=/tmp/bim-test.sqlite3
WORKDIR /app
COPY requirements-web.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt
COPY backend/app.py ./backend/app.py
COPY backend/analysis_examples.py ./backend/analysis_examples.py
COPY backend/learning_assessment.py ./backend/learning_assessment.py
COPY backend/mep.py ./backend/mep.py
COPY backend/inspections.py ./backend/inspections.py
COPY backend/backups.py ./backend/backups.py
COPY backend/response_imports.py ./backend/response_imports.py
COPY data/derived/yeouido_display_20260809.geojson ./data/derived/yeouido_display_20260809.geojson
COPY data/samples/ ./data/samples/
COPY data/portal/ ./data/portal/
COPY data/mep/ ./data/mep/
COPY --from=frontend /build/dist ./dist
USER 10001:10001
EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn backend.app:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1"]
