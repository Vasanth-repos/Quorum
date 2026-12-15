# Multi-stage, multi-arch, non-root NGINX unprivileged frontend image
FROM node:22-alpine AS build

WORKDIR /app
COPY packages/contracts ./packages/contracts
COPY apps/web ./apps/web

WORKDIR /app/apps/web
RUN npm ci && npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine AS runtime

COPY --chown=101:101 infrastructure/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --chown=101:101 --from=build /app/apps/web/dist /usr/share/nginx/html

USER 101
EXPOSE 8080
STOPSIGNAL SIGTERM

CMD ["nginx", "-g", "daemon off;"]
