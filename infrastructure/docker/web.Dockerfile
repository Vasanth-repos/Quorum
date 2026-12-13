FROM node:22-alpine AS build

WORKDIR /app
COPY packages/contracts ./packages/contracts
COPY apps/web ./apps/web

WORKDIR /app/apps/web
RUN npm ci && npm run build

FROM nginx:1.27-alpine

COPY infrastructure/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/apps/web/dist /usr/share/nginx/html

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
