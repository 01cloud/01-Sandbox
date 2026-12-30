#!/bin/sh
# Creates the /demo-request route, which forwards the Book a Demo form to Google
# Chat. The webhook URL stays in this container and never reaches the browser.
#
# Set GOOGLE_CHAT_WEBHOOK_URL without the VITE_ prefix: VITE_ values are public.
set -eu
umask 077

CONF=/tmp/demo-request.conf
URL=$(printenv GOOGLE_CHAT_WEBHOOK_URL || true)

if [ -n "$(printenv VITE_GOOGLE_CHAT_WEBHOOK_URL || true)" ]; then
  echo "50-demo-request.sh: WARNING: remove VITE_GOOGLE_CHAT_WEBHOOK_URL, use GOOGLE_CHAT_WEBHOOK_URL" >&2
fi

disable() {
  echo "50-demo-request.sh: WARNING: $1, Book a Demo is disabled" >&2
  echo 'location = /demo-request { return 503; }' > "$CONF"
  exit 0
}

[ -n "$URL" ] || disable "GOOGLE_CHAT_WEBHOOK_URL is not set"

# The URL goes into the nginx config, so allow only the characters it needs
[ "$(printf '%s\n' "$URL" | wc -l)" -eq 1 ] &&
  printf '%s\n' "$URL" | grep -qE '^https://chat\.googleapis\.com/v1/spaces/[A-Za-z0-9_-]+/messages\?[A-Za-z0-9_=&%.-]+$' ||
  disable "GOOGLE_CHAT_WEBHOOK_URL is not a Google Chat webhook URL"

# Look the address up per request, so a DNS problem can't stop the site starting
RESOLVERS=$(awk '$1 == "nameserver" { print ($2 ~ /:/) ? "[" $2 "]" : $2 }' /etc/resolv.conf | tr '\n' ' ')
[ -n "$RESOLVERS" ] || disable "no DNS server found"

cat > "$CONF" <<CONF_END
location = /demo-request {
  if (\$request_method != POST) { return 405; }
  if (\$content_type !~* "^application/json") { return 415; }

  limit_req zone=demo_visitor burst=3 nodelay;
  limit_req zone=demo_total burst=10 nodelay;
  limit_req_status 429;
  client_max_body_size 16k;

  # nginx error messages include the full webhook URL, so don't log them here
  error_log /dev/null;

  resolver $RESOLVERS ipv6=off;
  set \$chat_webhook "$URL";
  proxy_pass \$chat_webhook;
  proxy_ssl_server_name on;
  proxy_ssl_verify on;
  proxy_ssl_verify_depth 4;
  proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;
  proxy_connect_timeout 5s;
  proxy_read_timeout 15s;

  # Don't send the visitor's cookies and other headers to Google
  proxy_pass_request_headers off;
  proxy_set_header Content-Type "application/json; charset=utf-8";

  # Don't show Google's error details to the visitor
  proxy_intercept_errors on;
  error_page 400 401 403 404 500 502 503 504 =502 @demo_failed;
  error_page 429 @demo_limited;
}
location @demo_failed { return 502; }
location @demo_limited { return 429; }
CONF_END
echo "50-demo-request.sh: Book a Demo is enabled"
