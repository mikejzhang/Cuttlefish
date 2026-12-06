# The sandbox image for a target app's dependencies (ARCHITECTURE.md 6, ADR-0006,
# ADR-0008).
#
# Built by cuttlefish.sandbox.image from the files `install` reads (manifests, lockfiles,
# package manager settings), taken from a target app commit, with this file added. The
# build is the only time the network is used: `install` runs here, so every command works
# offline in the sandbox (target app contract, section 2).
#
# At run time the ticket's working copy is mounted over /app; node_modules comes from
# this image through a fresh volume per container. Containers run as the host user, so
# HOME is /tmp and node_modules is writable by any user (for tool caches).

ARG NODE_VERSION
FROM node:${NODE_VERSION}-bookworm

ARG PACKAGE_MANAGER
ARG INSTALL_COMMAND
ARG PLAYWRIGHT_BROWSERS=chromium

ENV CI=1 \
    NEXT_TELEMETRY_DISABLED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    npm_config_update_notifier=false

WORKDIR /app
COPY . .

# The package manager at the version package.json names, installed globally so nothing
# has to be downloaded later (corepack would fetch it on first use).
RUN set -eu; \
    pinned="$(node -p "require('./package.json').packageManager || ''")"; \
    if [ -n "$pinned" ]; then npm install --global --no-fund --no-audit "${pinned%%+*}"; \
    elif [ "$PACKAGE_MANAGER" != "npm" ]; then npm install --global --no-fund --no-audit "$PACKAGE_MANAGER"; \
    fi

RUN sh -c "$INSTALL_COMMAND"

# Playwright's browsers and the system libraries they need.
RUN set -eu; \
    if [ -x node_modules/.bin/playwright ]; then \
      node_modules/.bin/playwright install --with-deps $PLAYWRIGHT_BROWSERS; \
      rm -rf /var/lib/apt/lists/*; \
    fi; \
    mkdir -p "$PLAYWRIGHT_BROWSERS_PATH"; \
    chmod -R a+rX "$PLAYWRIGHT_BROWSERS_PATH"; \
    chmod -R a+rwX node_modules

ENV HOME=/tmp
