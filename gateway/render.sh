#!/bin/sh
# The Arcwell gateway: writes the nginx configuration from the environment variables at container start.
# The nginx image runs this file from /docker-entrypoint.d before nginx starts. If it fails, the container stops.
#
# Variables:
#   TEST_DATA_KEY                    the key that /arcwell/qe/test-data asks for in the X-Test-Data-Key header
#   ARCWELL_PORTAL_API_MODE          services (default) | virtual
#   ARCWELL_PORTAL_API_VIRTUAL_URL   with "virtual": the HTTPS URL of the virtual service arcwell-portal-api
#   RATE_LIMIT_PER_MINUTE            requests per minute for each client IP (default 1200, 0 = no limit)
#   MAX_BODY_SIZE                    the largest request body (default 64m)
set -eu

OUT=/etc/nginx/conf.d/default.conf
MODE="${ARCWELL_PORTAL_API_MODE:-services}"
KEY="${TEST_DATA_KEY:-}"
RATE="${RATE_LIMIT_PER_MINUTE:-1200}"
BODY="${MAX_BODY_SIZE:-64m}"

fail() { echo "arcwell-gateway: $*" >&2; exit 1; }

# Each value goes into the configuration as text, so only safe characters are accepted.
case "$KEY" in *[!A-Za-z0-9._~+/=-]*) fail "TEST_DATA_KEY has a character that is not allowed." ;; esac
case "$RATE" in ''|*[!0-9]*) fail "RATE_LIMIT_PER_MINUTE must be a number." ;; esac
case "$BODY" in ''|*[!0-9kKmMgG]*) fail "MAX_BODY_SIZE must be a size, for example 64m." ;; esac
[ -n "$KEY" ] || echo "arcwell-gateway: TEST_DATA_KEY is empty, so /arcwell/qe/test-data refuses every request." >&2

KEYLINE=""
[ -z "$KEY" ] || KEYLINE="\"$KEY\" ok;"

problem() { # status type title code detail -> a JSON problem body (RFC 9457), in the shape of the Arcwell services
  printf "'{\"type\":\"https://arcwell.test/problems/%s\",\"title\":\"%s\",\"status\":%s,\"code\":\"%s\",\"detail\":\"%s\",\"correlationId\":\"\$cid\"}'" \
    "$2" "$3" "$1" "$4" "$5"
}

# --- the portal API seam ----------------------------------------------------------------------
VIRTUAL=""
case "$MODE" in
  services) ;;
  virtual)
    URL="${ARCWELL_PORTAL_API_VIRTUAL_URL:-}"
    [ -n "$URL" ] || fail "ARCWELL_PORTAL_API_MODE is virtual, but ARCWELL_PORTAL_API_VIRTUAL_URL is empty."
    case "$URL" in https://*) ;; *) fail "ARCWELL_PORTAL_API_VIRTUAL_URL must start with https://." ;; esac
    case "$URL" in *[!A-Za-z0-9.:/_~%-]*) fail "ARCWELL_PORTAL_API_VIRTUAL_URL has a character that is not allowed." ;; esac
    REST="${URL#https://}"
    VS_HOSTPORT="${REST%%/*}"
    VS_HOST="${VS_HOSTPORT%%:*}"
    VS_PATH=""
    case "$REST" in */*) VS_PATH="/${REST#*/}" ;; esac
    VS_PATH="${VS_PATH%/}"
    [ -n "$VS_HOST" ] || fail "ARCWELL_PORTAL_API_VIRTUAL_URL has no host."
    VIRTUAL=1
    ;;
  *) fail "ARCWELL_PORTAL_API_MODE must be services or virtual, not '$MODE'." ;;
esac

# The proxy settings of every route. A location that sets its own proxy_set_header loses the ones of the server
# block, so each route includes this file.
cat > /etc/nginx/arcwell-proxy.conf <<'EOF'
proxy_http_version 1.1;
proxy_set_header Connection "";
proxy_set_header X-Correlation-Id $cid;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $fwd_proto;
proxy_set_header X-Forwarded-Host $fwd_host;
proxy_set_header X-Forwarded-Port $fwd_port;
proxy_set_header X-Real-IP $remote_addr;
proxy_hide_header X-Correlation-Id;
EOF

{
cat <<EOF
# Written by /docker-entrypoint.d/40-arcwell-gateway.sh at container start. Do not edit: the next start replaces it.
# Portal API mode: $MODE.

# The correlation id: the one of the client, else a new one. It goes to the service and back to the client.
# A random test data key has 64 characters: the map needs bigger hash buckets than the default (64).
map_hash_bucket_size 256;
map \$http_x_correlation_id \$cid { "" \$request_id; default \$http_x_correlation_id; }
map \$http_x_forwarded_proto \$fwd_proto { "" \$scheme; default \$http_x_forwarded_proto; }
map \$http_x_forwarded_host \$fwd_host { "" \$http_host; default \$http_x_forwarded_host; }
map \$http_x_forwarded_port \$fwd_port { "" \$server_port; default \$http_x_forwarded_port; }
# The test data key: missing, ok or bad.
map \$http_x_test_data_key \$test_data_key { "" missing; $KEYLINE default bad; }

log_format arcwell '\$remote_addr "\$request" \$status \$body_bytes_sent \$request_time '
                   'route=\$gw_route cid=\$cid upstream=\$upstream_addr upstream_time=\$upstream_response_time';
EOF
[ "$RATE" = 0 ] || echo "limit_req_zone \$binary_remote_addr zone=per_ip:10m rate=${RATE}r/m;"
cat <<EOF

server {
    listen 8000;
    server_name _;
    access_log /dev/stdout arcwell;

    # Docker DNS, read again every 5 s: a service that restarts gets a new address.
    resolver 127.0.0.11 valid=5s ipv6=off;
    resolver_timeout 5s;

    client_max_body_size $BODY;
    proxy_connect_timeout 60s;
    proxy_send_timeout 60s;
    proxy_read_timeout 60s;

    set \$gw_route "";
    set \$up_portal arcwell-portal:8080;
    set \$up_member arcwell-member:8080;
    set \$up_claims arcwell-claims:8080;

    default_type application/problem+json;
    add_header X-Correlation-Id \$cid always;
    add_header X-Gateway-Route \$gw_route always;
EOF
[ "$RATE" = 0 ] || cat <<EOF
    # For each client IP. A burst of one minute is allowed, then the extra requests get 429.
    limit_req zone=per_ip burst=$RATE nodelay;
    limit_req_status 429;
EOF
cat <<EOF

    # Errors that the gateway makes itself. Errors of the services pass through unchanged.
    error_page 413 /_problem/413;
    error_page 429 /_problem/429;
    error_page 502 /_problem/502;
    error_page 503 /_problem/503;
    error_page 504 /_problem/504;
    location = /_problem/413 { internal; return 413 $(problem 413 payload-too-large "Payload too large" INVALID_REQUEST "The request body is larger than $BODY."); }
    location = /_problem/429 { internal; return 429 $(problem 429 rate-limited "Too many requests" RATE_LIMITED "Wait before the next request."); }
    location = /_problem/502 { internal; return 502 $(problem 502 bad-gateway "Bad gateway" INTERNAL "The service does not answer."); }
    location = /_problem/503 { internal; return 503 $(problem 503 service-unavailable "Service unavailable" INTERNAL "The service is not available."); }
    location = /_problem/504 { internal; return 504 $(problem 504 gateway-timeout "Gateway timeout" INTERNAL "The service did not answer in time."); }

    # The gateway answers this itself (the container health check).
    location = /gateway/health {
        set \$gw_route health;
        default_type application/json;
        return 200 '{"status":"UP","service":"arcwell-gateway"}';
    }

    # No route.
    location / {
        return 404 $(problem 404 not-found "Not found" NOT_FOUND "No route matches this path.");
    }

    # The portal: the web app and its API (portal-bff).
    location /arcwell {
        set \$gw_route arcwell-portal;
        include /etc/nginx/arcwell-proxy.conf;
        proxy_pass http://\$up_portal;
    }
EOF
if [ -n "$VIRTUAL" ]; then cat <<EOF

    # Portal API seam = virtual: /arcwell/api goes to arcwell-portal-api. The longer prefix wins over /arcwell,
    # so the web app files stay on arcwell-portal. The Host header and SNI are the ones of the virtual service.
    location /arcwell/api {
        set \$gw_route arcwell-portal-api-virtual;
        set \$vs_host $VS_HOST;
        set \$vs_hostport $VS_HOSTPORT;
        include /etc/nginx/arcwell-proxy.conf;
        proxy_set_header Host \$vs_hostport;
        proxy_ssl_server_name on;
        proxy_ssl_name \$vs_host;
        proxy_connect_timeout 10s;
        proxy_send_timeout 30s;
        proxy_read_timeout 30s;
        proxy_pass https://\$vs_hostport$VS_PATH\$request_uri;
    }
EOF
fi
cat <<EOF

    # EDI: the trading partners call the owner services, not the BFF. Only POST; other methods go to the portal.
    location /arcwell/edi/837 {
        set \$gw_route arcwell-edi-claims;
        set \$up \$up_claims;
        if (\$request_method != POST) { set \$gw_route arcwell-portal; set \$up \$up_portal; }
        include /etc/nginx/arcwell-proxy.conf;
        proxy_read_timeout 120s;
        proxy_pass http://\$up;
    }
    location /arcwell/edi/270 {
        set \$gw_route arcwell-edi-eligibility;
        set \$up \$up_member;
        if (\$request_method != POST) { set \$gw_route arcwell-portal; set \$up \$up_portal; }
        include /etc/nginx/arcwell-proxy.conf;
        proxy_pass http://\$up;
    }
    location /arcwell/edi/834 {
        set \$gw_route arcwell-edi-eligibility;
        set \$up \$up_member;
        if (\$request_method != POST) { set \$gw_route arcwell-portal; set \$up \$up_portal; }
        include /etc/nginx/arcwell-proxy.conf;
        proxy_pass http://\$up;
    }

    # Test data: only with the test data key. The key does not go to member-service.
    location /arcwell/qe/test-data {
        set \$gw_route arcwell-test-data;
        if (\$test_data_key = missing) {
            return 401 $(problem 401 test-data-key "Test data key required" INVALID_CREDENTIALS "The request has no X-Test-Data-Key header.");
        }
        if (\$test_data_key = bad) {
            return 401 $(problem 401 test-data-key "Test data key required" INVALID_CREDENTIALS "The X-Test-Data-Key is not valid.");
        }
        include /etc/nginx/arcwell-proxy.conf;
        proxy_set_header X-Test-Data-Key "";
        proxy_pass http://\$up_member;
    }
}
EOF
} > "$OUT"

echo "arcwell-gateway: routes written (portal API: $MODE, rate limit: ${RATE}/min per IP)." >&2
