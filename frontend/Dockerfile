# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim AS build
WORKDIR /app
COPY package*.json ./
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca; fi; \
    npm ci
COPY . .
ENV VITE_API_BASE_URL=http://localhost:8000
RUN npm run build
FROM nginx:alpine@sha256:15306c4d74667b1bc983f3683fd35331b2eceb1325c860df6905b568b3a0ebbb AS runtime
# Keep the signed Alpine packages at or above the tested patch levels.
RUN apk add --no-cache --upgrade \
    'busybox>=1.37.0-r32' 'busybox-binsh>=1.37.0-r32' \
    'ssl_client>=1.37.0-r32' 'zlib>=1.4-r0'

COPY --chmod=0644 nginx-runtime.conf /etc/nginx/nginx.conf
COPY --chmod=0644 nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

USER nginx:nginx
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -Y off -q -O /dev/null http://127.0.0.1:8080/ || exit 1
ENTRYPOINT ["nginx", "-g", "daemon off;"]
