# --- build the web UI ---------------------------------------------------------
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- Node.js for MCP servers started with npx (glibc build, matches the runtime) ---------
FROM node:22-slim AS node

# --- runtime ----------------------------------------------------------------------
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AGENT_STUDIO_DATA_DIR=/data \
    AGENT_STUDIO_PLUGINS_DIR=/app/plugins \
    AGENT_STUDIO_FRONTEND_DIST=/app/frontend/dist \
    NPM_CONFIG_CACHE=/data/cache/npm \
    UV_CACHE_DIR=/data/cache/uv \
    UV_TOOL_DIR=/data/cache/uv-tools
# git: needed by the git MCP server; ca-certificates: HTTPS for npx/uvx downloads;
# tesseract (Czech + English) and poppler-utils: OCR of scanned PDFs and photos (read_document tool).
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
       tesseract-ocr tesseract-ocr-ces tesseract-ocr-eng poppler-utils \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
# uv provides uvx for Python-based MCP servers.
RUN pip install -r backend/requirements.txt uv
# Headless Chromium for the browser_* agent tools (build with --build-arg WITH_BROWSER=0 to skip, ~300 MB).
ARG WITH_BROWSER=1
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers
RUN if [ "$WITH_BROWSER" = "1" ]; then python -m playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*; fi
COPY backend/ backend/
COPY plugins/ plugins/
COPY --from=web /web/dist frontend/dist
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN useradd -u 1000 --create-home studio && mkdir -p /data
WORKDIR /app/backend
EXPOSE 8000
VOLUME ["/data"]
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
