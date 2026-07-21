# Versioned reverse-proxy artifact (Phase 2, 2M): the prod overlay runs this image with the
# config BAKED IN, so proxy behavior is part of the release (and rolls back with it). The
# dev compose keeps bind-mounting nginx.conf for fast iteration.
FROM nginx:alpine
COPY nginx.conf /etc/nginx/nginx.conf
ARG GIT_SHA=""
ENV GIT_SHA=${GIT_SHA}
