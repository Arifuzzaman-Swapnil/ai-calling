# Frontend immutable artifact (Phase 2, 2M): build the SPA, serve it from nginx.
# Source maps are generated hidden (vite.config.ts) and STRIPPED from the served image —
# upload them to Sentry in CI before this stage if release symbolication is wanted.

FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG GIT_SHA=""
ARG VITE_SENTRY_DSN=""
ARG VITE_ENVIRONMENT="production"
ENV VITE_GIT_SHA=${GIT_SHA} \
    VITE_SENTRY_DSN=${VITE_SENTRY_DSN} \
    VITE_ENVIRONMENT=${VITE_ENVIRONMENT}
RUN npm run build && find dist -name "*.map" -delete

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
# SPA fallback: every non-file route serves index.html.
RUN printf 'server {\n  listen 80;\n  root /usr/share/nginx/html;\n  location / { try_files $uri $uri/ /index.html; }\n}\n' \
    > /etc/nginx/conf.d/default.conf
ARG GIT_SHA=""
ENV GIT_SHA=${GIT_SHA}
EXPOSE 80
