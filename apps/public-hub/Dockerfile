# Domain A image: build the static public hub, then serve it with unprivileged nginx.
# No proxy, no backend: the browser talks to the external subscription API directly.
#
#   docker build --build-arg VITE_SUBSCRIPTION_API_URL=https://billing.example.com \
#                --build-arg SUBSCRIPTION_API_ORIGIN=https://billing.example.com \
#                -t lca-public-hub apps/public-hub
FROM node:24.11.1-alpine3.22 AS build
WORKDIR /srv/web

ENV npm_config_fund=false \
    npm_config_audit=false

COPY package.json package-lock.json ./
RUN npm ci

ARG VITE_SUBSCRIPTION_API_URL=""
ARG VITE_CORE_APP_URL="https://core.lcacode.com"
ARG VITE_CORE_API_URL="https://core.lcacode.com"
ARG VITE_RELEASE_REPO="Ragam111/9nammon"
ENV VITE_SUBSCRIPTION_API_URL=${VITE_SUBSCRIPTION_API_URL} \
    VITE_CORE_APP_URL=${VITE_CORE_APP_URL} \
    VITE_CORE_API_URL=${VITE_CORE_API_URL} \
    VITE_RELEASE_REPO=${VITE_RELEASE_REPO}

COPY index.html vite.config.ts tsconfig.json tsconfig.app.json tsconfig.node.json biome.json ./
COPY src ./src
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.29.3-alpine3.22 AS run
# Origin the CSP lets the page call. Empty means the page may only call itself ('self').
ARG SUBSCRIPTION_API_ORIGIN=""
ARG CORE_API_ORIGIN="https://core.lcacode.com"
COPY --chown=nginx:nginx nginx.conf /etc/nginx/conf.d/default.conf
USER root
RUN sed -i -e "s#__SUBSCRIPTION_API_ORIGIN__#${SUBSCRIPTION_API_ORIGIN}#" \
           -e "s#__CORE_API_ORIGIN__#${CORE_API_ORIGIN}#" /etc/nginx/conf.d/default.conf
USER nginx
COPY --from=build --chown=nginx:nginx /srv/web/dist /usr/share/nginx/html

EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1:8080/ >/dev/null || exit 1
