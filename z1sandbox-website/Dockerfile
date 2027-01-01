# Stage 1: build the site. Node, npm and the source code stay in this stage.
FROM node:26.15.1-alpine3.25 AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build && chmod -R a+rX dist nginx.conf && chmod 755 docker/40-env-config.sh

# Stage 2: serve only the built files. No Node, no Vite, no source code.
FROM nginx:1.30.9-alpine3.24-slim
COPY --from=build /app/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
# Writes environment variables into env-config.js at every start
COPY --from=build /app/docker/40-env-config.sh /docker-entrypoint.d/
USER nginx
EXPOSE 8080
# 127.0.0.1, not localhost: nginx listens on IPv4 only
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/ || exit 1
CMD ["nginx", "-g", "daemon off;"]
