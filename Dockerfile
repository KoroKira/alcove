# Frontend build stage. Base images are pinned by digest (issue #112);
# bump tag+digest together, dependabot watches this file monthly.
FROM node:22.24.0-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS frontend-builder
WORKDIR /app/frontend

# Copy package files first to leverage layer caching
COPY src/frontend/package.json src/frontend/yarn.lock ./
# --ignore-scripts: no dependency lifecycle script runs at build time
# (issue #112). The build below proves none is needed.
RUN yarn install --frozen-lockfile --ignore-scripts --network-timeout 600000

# Copy all frontend files
COPY src/frontend/ ./

# Build the frontend. NODE_OPTIONS bumps V8's old-space cap from ~1.6 GB to 2 GB
# so Vite can bundle on low-RAM hosts (server deployments). It'll spill to swap
# if physical RAM is tight, which is slow but finishes.
ENV NODE_OPTIONS=--max-old-space-size=2048
ARG ALCOVE_BUILD_ID=local
ENV ALCOVE_BUILD_ID=$ALCOVE_BUILD_ID
RUN yarn build

# Backend stage
FROM python:3.11.18-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
WORKDIR /app

# Copy requirements first to leverage layer caching. requirements.lock
# pins every transitive dependency with hashes (issue #112); regenerate
# it with scripts/regen-requirements-lock.sh after editing
# requirements.txt, never by hand.
COPY src/backend/requirements.txt src/backend/requirements.lock ./
# Upgrade the installer toolchain first (the slim base ships old
# pip/setuptools with known CVEs), install with hash verification, then
# remove pip/setuptools/wheel from the runtime image entirely: nothing
# at runtime may install packages (issue #112). Boot smoke in CI guards
# the imports.
RUN pip install --no-cache-dir --upgrade pip==26.3.1 setuptools==84.2.1 wheel==0.48.0 && \
    pip install --no-cache-dir --require-hashes -r requirements.lock && \
    pip uninstall -y pip setuptools wheel

# Install curl for healthcheck, and upgrade the Debian base packages
# first (issue #112): the pinned python:3.11.18-slim digest ships
# libc/openssl/zstd/passwd builds with HIGH CVEs that Debian has
# already fixed in trixie-security, and no newer 3.11-slim digest
# exists to bump to (checked 2026-12-16: 3.11-slim == this digest).
# apt-get upgrade pulls exactly those security fixes at build time;
# the CI image-scan job blocks on any fixable HIGH/CRITICAL left.
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get upgrade -y && \
    apt-get install -y --no-install-recommends curl && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy backend files
COPY src/backend .

# Copy built frontend from the frontend-builder stage
COPY --from=frontend-builder /app/frontend/dist /app/frontend/dist

# Add healthcheck
HEALTHCHECK --interval=30s --timeout=30s --start-period=5s --retries=3 \
  CMD curl -f http://localhost:8000/ || exit 1

# Non-root runtime (issue #112): prod/demo composes already force
# 10001:10001, make it the image default so every compose inherits it.
# Bind-mounted data dirs must be writable by uid 10001 (chown on host).
RUN groupadd -g 10001 alcove && \
    useradd -u 10001 -g 10001 -m -d /home/alcove alcove && \
    mkdir -p /data/pads && chown alcove:alcove /data/pads

# Issue #271: the runtime image knows its build id, so
# GET /api/ops/health reports the exact build instead of "unknown".
ARG ALCOVE_BUILD_ID=local
ENV ALCOVE_BUILD_ID=$ALCOVE_BUILD_ID

# Set environment variables
ENV PYTHONUNBUFFERED=1 HOME=/home/alcove

# Document the port number the container will expose
EXPOSE 8000

# Copy startup script
COPY scripts/startup.sh /app/
COPY scripts/seed_demo.py /app/scripts/seed_demo.py
RUN chmod +x /app/startup.sh

USER 10001:10001

# Run the startup script
CMD ["/app/startup.sh"]
