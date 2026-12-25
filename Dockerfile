# The whole project, one Dockerfile, one build stage per app. docker-compose.yml picks a stage per service:
#   api        Agent Gateway (8100) and Orchestrator (8200): same Python image, two containers
#   web        the Next.js website (3000), production build
#   db-viewer  the database viewer (4000)
# Postgres is the stock image (compose service `db`). The voice service is left out: it needs whisper.cpp and model
# files that are not in git (voice_service/README.md); chat and teach-back work by typing without it.
#
# Rules from CLAUDE.md section 2: base images are pinned; packages are fetched at build time only, never at start;
# no key is copied into an image (.env is read at run time through compose `env_file`, and .dockerignore drops it).

# ---------------------------------------------------------------------------------------------------------------
# Python: gateway + orchestrator (+ one-shot jobs such as migrations)
# 3.12: every wheel in requirements.txt (ortools, onnxruntime, pgserver, pymupdf) exists for it on Linux.
FROM python:3.12.8-slim-bookworm AS api
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Kolkata
WORKDIR /app
# Dependencies first so a code change does not reinstall them. flashcards is a local package in requirements.txt.
COPY requirements.txt ./
COPY flashcards ./flashcards
RUN pip install -r requirements.txt
COPY . .
RUN useradd --create-home --uid 10001 buddy \
 && mkdir -p data/runtime orchestrator/data assessment_agent/data out \
 && chown -R buddy /app/data/runtime /app/orchestrator/data /app/assessment_agent/data /app/out
USER buddy
EXPOSE 8100 8200
# compose overrides this per service; --no-reload: the image is not watched for code changes
CMD ["python", "-m", "agent_gateway", "--host", "0.0.0.0", "--port", "8100", "--no-reload"]

# ---------------------------------------------------------------------------------------------------------------
# Website
FROM node:22.12.0-bookworm-slim AS web-build
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web ./
# settings.ts reads ../config/thresholds.yaml at run time; the build itself does not need it
RUN npm run build && npm prune --omit=dev --no-audit --no-fund

FROM node:22.12.0-bookworm-slim AS web
# NEXT_TELEMETRY_DISABLED: no outbound calls except the model provider (CLAUDE.md section 2)
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000 \
    BUDDY_THRESHOLDS_PATH=/app/config/thresholds.yaml TZ=Asia/Kolkata
WORKDIR /app/web
COPY --from=web-build /app/web/package.json /app/web/next.config.ts /app/web/test-accounts.json ./
COPY --from=web-build /app/web/node_modules ./node_modules
COPY --from=web-build /app/web/.next ./.next
COPY --from=web-build /app/web/public ./public
COPY config /app/config
# .data holds the demo accounts (accounts.json); compose mounts web/.data over it so accounts survive a rebuild
RUN mkdir .data && chown node .data
USER node
EXPOSE 3000
CMD ["node_modules/.bin/next", "start", "-H", "0.0.0.0", "-p", "3000"]

# ---------------------------------------------------------------------------------------------------------------
# Database viewer (the only Docker build of it; db-viewer/ has no Dockerfile of its own)
FROM node:22.12.0-alpine3.21 AS db-viewer
WORKDIR /app
COPY db-viewer/package.json db-viewer/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
COPY db-viewer/*.mjs ./
COPY db-viewer/pages ./pages
RUN rm -f ./*.test.mjs && mkdir .data && chown node .data
ENV HOST=0.0.0.0 PORT=4000 NODE_ENV=production TZ=Asia/Kolkata
USER node
EXPOSE 4000
CMD ["node", "server.mjs"]
