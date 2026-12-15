# One image for both processes: the API and the worker share the code, the
# renderer and the ffmpeg toolchain. Start them with different commands.
#
#   docker build -f docker/Dockerfile -t football-story-studio .
#   docker run ... football-story-studio uvicorn app.main:app --host 0.0.0.0 --port 8000
#   docker run ... football-story-studio python -m app.worker

# ---- renderer dependencies -------------------------------------------------
FROM node:20-bookworm-slim AS renderer
WORKDIR /opt/studio/remotion
COPY remotion/package.json remotion/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY remotion/ ./
# Download Chrome Headless Shell once, at build time, so a render never depends
# on a network fetch at run time.
ENV HOME=/opt/studio
RUN npx remotion browser ensure

# ---- runtime ---------------------------------------------------------------
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/opt/studio \
    REMOTION_DIR=/opt/studio/remotion \
    DATABASE_PATH=/data/studio.db \
    STORAGE_DIR=/data/storage \
    APP_ENV=production

RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        espeak-ng \
        ca-certificates \
        fonts-dejavu-core \
        libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
        libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
        libgbm1 libpango-1.0-0 libcairo2 libasound2 \
    && rm -rf /var/lib/apt/lists/*

# Node runtime and the prepared renderer project.
COPY --from=renderer /usr/local/bin/node /usr/local/bin/node
COPY --from=renderer /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
COPY --from=renderer /opt/studio/remotion /opt/studio/remotion

WORKDIR /opt/studio/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./

RUN useradd --create-home --uid 10001 studio \
    && mkdir -p /data/storage \
    && chown -R studio:studio /data /opt/studio
USER studio

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status==200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
