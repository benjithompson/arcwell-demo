# The Arcwell gateway: nginx with routes that render.sh writes at container start from the environment variables.
# Owner: the Arcwell Platform team. Port 8000. Routes and variables: see render.sh and README.md.
FROM nginx:1.27-alpine

COPY render.sh /docker-entrypoint.d/40-arcwell-gateway.sh
RUN chmod 0755 /docker-entrypoint.d/40-arcwell-gateway.sh

EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=12 \
  CMD wget -q -O /dev/null http://127.0.0.1:8000/gateway/health || exit 1
